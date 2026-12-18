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

from data_store import kv_repo, screener_history
from data_store.connection import close_conn, db_path, get_conn
from webui.services import daily_history, screener_replay
from webui.services.market_health_service import now

_NAMESPACE = 'screener_research_v1'
# 报告结构版本：字段口径变化时递增，恢复旧版本记录会明确拒绝而不是按新口径误读。
_REPORT_SCHEMA = 2
_lock = threading.RLock()
_jobs = OrderedDict()
# 固定一个工作线程，保证 SQLite 的 data_version 来自同一连接，限制全市场回放内存。
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='screener-replay')
_cache = {}


def _plans():
    return [p for _, p in kv_repo.range_items(_NAMESPACE, 'plan:', 'plan:~')]


def _save(data):
    name = data.get('name')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40:
        raise ValueError('组合名称需为 1 至 40 字')
    plans, key = _plans(), data.get('id')
    if key and key not in {p['id'] for p in plans}:
        raise ValueError('内置组合只可另存为新组合')
    if name.strip() == '自定义' or any(p['name'] == name.strip() and p['id'] != key for p in plans+screener_replay.builtins()):
        raise ValueError('该组合名称已存在')
    legs = data.get('legs')
    screener_replay.validate(legs)
    plan = dict(id=key or uuid.uuid4().hex, name=name.strip(), legs=legs)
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
    cost, capital = data.get('cost',.2), data.get('capital',100000)
    if not all(type(n) in (int,float) and math.isfinite(n) for n in (cost,capital)) or not (0 <= cost <= 10 and 0 < capital <= 1e12):
        raise ValueError('请输入有效的本金和 0 至 10% 的往返成本')
    sort = data.get('sort', 'main_net_wan')
    if sort not in screener_replay.sc.SORT_KEYS:
        raise ValueError('排序字段无效')
    plan_id = data.get('planId', '')
    if not isinstance(plan_id, str) or len(plan_id) > 40:
        raise ValueError('组合标识无效')
    return dict(mode=mode, legs=legs, planId=plan_id, start=start.isoformat(), end=end.isoformat(), capital=capital,
                cost=cost, sort=sort)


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
            return dict(builtins=screener_replay.builtins(), plans=_plans(), today=daily_history.last_closed_day().isoformat(),
                        last=previous[0] if previous else None)
        if action == 'save':
            return _save(data)
        if action == 'delete':
            key = data.get('id')
            if key not in {p['id'] for p in _plans()}:
                raise ValueError('只能删除自定义组合')
            kv_repo.delete(_NAMESPACE,'plan:'+key)
            return dict(plans=_plans())
        if action == 'restore':
            saved = kv_repo.get(_NAMESPACE,'last_report')
            if not saved:
                raise ValueError('尚未保存回测记录')
            try:
                decoded = json.loads(zlib.decompress(base64.b64decode(saved[0], validate=True)))
                if isinstance(decoded, dict) and 'schema' in decoded and 'report' in decoded:
                    if decoded['schema'] != _REPORT_SCHEMA:
                        raise ValueError('unsupported report schema')
                    report = decoded['report']
                else:
                    report = decoded  # 兼容升级前保存的未包装报告
                screener_replay.validate(report['settings']['legs'])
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
