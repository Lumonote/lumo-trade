"""投资组合的本地保存与可取消任务。研究任务不进入公共任务列表。"""
from __future__ import annotations

import base64
import calendar
import datetime as dt
import hashlib
import json
import logging
import math
import threading
import uuid
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, CancelledError

from analysis import portfolio_policy
from analysis.portfolio_signals import extra_plans
from data_store import kv_repo, screener_history
from data_store.connection import close_conn, db_path, get_conn
from webui.services import daily_history, screener_replay
from webui.services.market_health_service import now

_NAMESPACE = 'screener_research_v1'
# 报告结构版本：字段口径变化时递增，恢复旧版本记录会明确拒绝而不是按新口径误读。
_REPORT_SCHEMA = 3
_lock = threading.RLock()
_jobs = OrderedDict()
# 固定一个工作线程，保证 SQLite 的 data_version 来自同一连接，限制全市场回放内存。
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='screener-replay')
_cache = {}


def _plans():
    # 旧版自定义组合没有交易规则标记。读取时保留原模式，避免跟单在升级后静默切换。
    return [dict({'execution': 'legacy'}, **p)
            for _, p in kv_repo.range_items(_NAMESPACE, 'plan:', 'plan:~')]


def _settings(data, default='legacy'):
    cost, capital = data.get('cost', .2), data.get('capital', 100000)
    if (not all(type(n) in (int, float) and math.isfinite(n) for n in (cost, capital))
            or not (0 <= cost <= 10 and 0 < capital <= 1e12)):
        raise ValueError('请输入有效的本金和 0 至 10% 的往返成本')
    sort = data.get('sort', 'main_net_wan')
    if not isinstance(sort, str) or sort not in screener_replay.sc.SORT_KEYS:
        raise ValueError('排序字段无效')
    execution = data.get('execution', default)
    if execution not in ('legacy', 'realistic'):
        raise ValueError('请选择比例回测或资金约束回测')
    return dict(cost=cost, capital=capital, sort=sort, execution=execution,
                policy=portfolio_policy.normalize(data.get('policy')))


def _version_key(plan):
    return f"version:{plan['id']}:{plan.get('version', 1):08d}"


def _versions(key):
    if not isinstance(key, str) or key not in {p['id'] for p in _plans()}:
        raise ValueError('请选择已保存的组合')
    prefix = 'version:' + key + ':'
    rows = [row for _, row in kv_repo.range_items(_NAMESPACE, prefix, prefix+'~')]
    return dict(versions=rows[::-1])


def _save(data):
    name = data.get('name')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40:
        raise ValueError('组合名称需为 1 至 40 字')
    plans, key = _plans(), data.get('id')
    previous = next((p for p in plans if p['id'] == key), None)
    if key and not previous:
        raise ValueError('内置组合只可另存为新组合')
    presets = screener_replay.builtins() + extra_plans()
    if name.strip() == '自定义' or any(p['name'] == name.strip() and p['id'] != key for p in plans+presets):
        raise ValueError('该组合名称已存在')
    legs = data.get('legs')
    screener_replay.validate(legs)
    reason = data.get('reason', '')
    if not isinstance(reason, str) or len(reason) > 240:
        raise ValueError('版本说明不超过 240 字')
    version = previous.get('version', 1) + 1 if previous else 1
    plan = dict(id=key or uuid.uuid4().hex, name=name.strip(), legs=legs, version=version,
                **_settings({**(previous or {}), **data}, 'realistic'))
    db = get_conn()
    with db:
        db.execute('BEGIN IMMEDIATE')
        if previous and 'version' not in previous:
            kv_repo.set_(_NAMESPACE, _version_key(previous), dict(
                version=1, at=None, reason='升级前配置', plan=dict(previous, execution='legacy')))
        kv_repo.set_(_NAMESPACE, _version_key(plan), dict(
            version=version, at=now().isoformat(timespec='seconds'),
            reason=reason.strip() or ('更新组合' if previous else '首次保存'), plan=plan))
        kv_repo.set_(_NAMESPACE, 'plan:'+plan['id'], plan)
    return dict(plan=plan)


def _spec(data):
    mode, legs = data.get('mode'), data.get('legs')
    if mode not in ('screen','backtest'):
        raise ValueError('任务类型无效')
    screener_replay.validate(legs)
    today = daily_history.last_closed_day()
    end = today
    if mode == 'screen':
        start = today-dt.timedelta(days=14)
    elif type(data.get('months')) is int and data['months'] in (1,3,6,12):
        year, month = divmod(end.year*12+end.month-1-int(data['months']),12)
        start = dt.date(year,month+1,min(end.day,calendar.monthrange(year,month+1)[1]))
    elif data.get('months') in (0, None):
        start, end = (daily_history.parse_day(data.get(k)) for k in ('start','end'))
    else:
        raise ValueError('请选择支持的回测区间')
    if start > end or end > today or start.year < 1990 or (end-start).days > 366:
        raise ValueError('请在已收盘的历史中选择最多一年的有效区间')
    settings = _settings(data)
    if data.get('objective'):
        from analysis.portfolio_optimizer import OBJECTIVES
        if mode != 'backtest' or settings['execution'] != 'realistic' or data['objective'] not in OBJECTIVES:
            raise ValueError('优化目标或回测模式无效')
        settings['objective'] = data['objective']
    plan_id = data.get('planId', '')
    if not isinstance(plan_id, str) or len(plan_id) > 40:
        raise ValueError('组合标识无效')
    return dict(mode=mode, legs=legs, planId=plan_id, start=start.isoformat(), end=end.isoformat(), **settings)


def _record_metrics(spec, result):
    """仅在配置完全相同且版本仍存在时，关联其最近一次结果。"""
    key = spec['planId']
    if not key:
        return
    plan = next((p for p in _plans() if p['id'] == key), None)
    if not plan or any(spec[k] != plan.get(k) for k in ('legs','policy','execution','cost','capital','sort')):
        return
    found = kv_repo.get(_NAMESPACE, _version_key(plan))
    if found:
        metrics = {k: result['summary'].get(k) for k in ('win_rate','account_return','max_dd','n')}
        metrics.update(start=result['start'], end=result['end'])
        kv_repo.set_(_NAMESPACE, _version_key(plan), dict(found[0], metrics=metrics))


def _state(job):
    return {k:v for k,v in job.items() if k not in ('stop','trades')}


def _version(db):
    return (db, db.execute('PRAGMA data_version').fetchone()[0], db.total_changes)


def _run(job, spec, refresh, fill):
    def check():
        if job['stop'].is_set():
            raise CancelledError()

    def progress(pct, message):
        check()
        with _lock:
            job.update(progress=pct,message=message)

    try:
        check()
        path = db_path().resolve()
        if _cache.get('path') != path:
            close_conn()
            _cache.clear()
        db = get_conn()
        notes = screener_history.fill_missing(db,spec['start'],spec['end'],spec['legs'],progress) if fill else []
        check()
        key = hashlib.sha256(json.dumps(spec,sort_keys=True).encode()).hexdigest()
        version = _version(db)
        if refresh or fill or _cache.get('version') != version or _cache.get('end') != spec['end']:
            _cache.clear()
            _cache.update(version=version,end=spec['end'],path=path)
        cached = _cache.get('report') == key
        if cached:
            result = _cache['value']
        else:
            # 在同一个只读快照上完成计算，跨表不能混用计算期间刚刷新的行情。
            with db:
                db.execute('BEGIN')
                result = screener_replay.replay(db,spec,progress,check,_cache)
            check()
            result.update(calculated_at=now().isoformat(timespec='seconds'), settings=spec)
            result['notes'] = notes + result['notes']
            if spec['mode'] == 'backtest':
                payload = dict(schema=_REPORT_SCHEMA, report=result)
                raw = zlib.compress(json.dumps(payload,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())
                encoded = base64.b64encode(raw).decode('ascii')
        with _lock:
            check()
            if not cached and spec['mode'] == 'backtest':
                # 仅在任务仍有效时保存。遵循 kv_cache 的 JSON 文本约定。
                kv_repo.set_(_NAMESPACE, 'last_report', encoded)
                _record_metrics(spec, result)
                current = _version(db)
                if current[1] == version[1]:
                    _cache.update(version=current,report=key,value=result)
            job.update(status='done',progress=100,message='计算完成',cached=cached,
                       result={k:v for k,v in result.items() if k!='trades'},trades=result.get('trades',[]))
    except CancelledError:
        with _lock:
            job.update(status='cancelled',message='已取消')
    except Exception as exc:
        logging.getLogger(__name__).exception('Screener research failed')
        with _lock:
            job.update(status='failed',message=str(exc) if isinstance(exc,ValueError) else '计算失败，请检查本机历史数据')


def _new_job(mode):
    job = dict(id=uuid.uuid4().hex, mode=mode, status='running', progress=0,
               message='正在准备交易日历', stop=threading.Event())
    for key in list(_jobs):
        old = _jobs[key]
        if old['mode'] == mode:
            old['stop'].set()
            del _jobs[key]
    _jobs[job['id']] = job
    return job


def dispatch(data):
    action = data.get('action')
    with _lock:
        if action == 'init':
            previous = get_conn().execute('SELECT updated_at FROM kv_cache WHERE namespace=? AND key=?',
                                          (_NAMESPACE,'last_report')).fetchone()
            return dict(builtins=screener_replay.builtins(), templates=extra_plans(), plans=_plans(),
                        policy_defaults=portfolio_policy.normalize(), today=daily_history.last_closed_day().isoformat(),
                        last=previous[0] if previous else None)
        if action == 'versions':
            return _versions(data.get('id'))
        if action == 'save':
            return _save(data)
        if action == 'delete':
            key = data.get('id')
            if key not in {p['id'] for p in _plans()}:
                raise ValueError('只能删除自定义组合')
            db = get_conn()
            with db:
                db.execute('BEGIN IMMEDIATE')
                prefix = 'version:' + key + ':'
                db.execute('DELETE FROM kv_cache WHERE namespace=? AND key BETWEEN ? AND ?',
                           (_NAMESPACE, prefix, prefix+'~'))
                kv_repo.delete(_NAMESPACE,'plan:'+key)
            return dict(plans=_plans())
        if action == 'restore':
            saved = kv_repo.get(_NAMESPACE,'last_report')
            if not saved:
                raise ValueError('尚未保存回测记录')
            try:
                decoded = json.loads(zlib.decompress(base64.b64decode(saved[0], validate=True)))
                if isinstance(decoded, dict) and 'schema' in decoded and 'report' in decoded:
                    if decoded['schema'] not in (2, _REPORT_SCHEMA):
                        raise ValueError('unsupported report schema')
                    report = decoded['report']
                else:
                    report = decoded  # 兼容升级前保存的未包装报告
                screener_replay.validate(report['settings']['legs'])
                report['settings'].setdefault('execution', 'legacy')
                trades = report.pop('trades')
            except (ValueError, KeyError, TypeError, zlib.error) as exc:
                raise ValueError('上次回测记录不可用，请重新计算') from exc
            job = _new_job('backtest')
            job.update(status='done',progress=100,message='已恢复',trades=trades,result=report)
            return _state(job)
        if action == 'start':
            spec = _spec(data)
            job = _new_job(spec['mode'])
            _pool.submit(_run,job,spec,data.get('refresh') is True,data.get('fill') is True)
            return _state(job)
        job = _jobs.get(data.get('id'))
        if not job:
            raise ValueError('任务已结束或被新条件替代')
        if action == 'cancel':
            job['stop'].set()
            return dict(status='cancelled')
        if action == 'status':
            return _state(job)
        if action == 'trades' and job['mode'] == 'backtest' and job['status']=='done':
            offset = max(0, int(data.get('offset',0)))
            trades = job['trades']
            leg = data.get('leg')
            if leg is not None:
                branches = job['result']['branches']
                if type(leg) is not int or not 0 <= leg < len(branches):
                    raise ValueError('子策略不存在')
                if len(branches) > 1:
                    trades = [trade for trade in trades if trade['leg'] == leg]
            return dict(trades=trades[offset:offset+50],total=len(trades))
        raise ValueError('未知的组合操作')
