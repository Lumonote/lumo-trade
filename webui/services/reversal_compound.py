"""滚动权益和选股决策的只读归档。逐日复核仅返回所选日的模拟信号。"""
from __future__ import annotations

from datetime import date
from functools import lru_cache
import gzip
import json
import math
from pathlib import Path
import zlib


_ARCHIVE = Path(__file__).resolve().parents[2] / 'results/reversal_compound_20270101/result.json.gz'
_ROTATION = Path(__file__).resolve().parents[2] / 'results/rotation_review_20270101/review.json.gz'
_REGIME = Path(__file__).resolve().parents[2] / 'results/regime_rotation_20270101/review.json.gz'
_LEADER = Path(__file__).resolve().parents[2] / 'results/leader_trend_20270101/review.json.gz'
_WEAK = Path(__file__).resolve().parents[2] / 'results/weak_review_20270101/review.json.gz'
_REBOUND = Path(__file__).resolve().parents[2] / 'results/rebound_review_20270101/review.json.gz'
_PAYOFF = Path(__file__).resolve().parents[2] / 'results/payoff_review_20270101/review.json.gz'
_LEADER_VERSIONS = {
    'default': ('', 'scripts.leader_review all'),
    'profit10': ('高盈利延持探索', 'scripts.leader_review all --strict'),
    'rank_only': ('仅排序探索', 'scripts.leader_review rank'),
}
_GENERATE = '在项目根目录运行 python -B -m scripts.reversal_compound 生成归档后重新读取。'
_PLANS = ('base', 'opt')
_YEARS = ('2023', '2024', '2025', '2026')
_READ_ERRORS = (OSError, EOFError, zlib.error, KeyError, ValueError, TypeError, OverflowError, RuntimeError)


def _number(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError('指标无效')
    return value


def _settings(plan):
    period, window = plan['period'], plan['window']
    weights = [_number(v) for v in plan['weights']]
    if (type(period) is not int or period <= 0 or type(window) is not int or window <= 0
            or len(weights) != 5 or min(weights) < 0 or not math.isclose(sum(weights), 100)):
        raise ValueError('方案参数不完整')
    return dict(period=period, window=window, weights=weights)


def _metrics(row):
    n = row['n']
    if type(n) is not int or n < 0:
        raise ValueError('平仓笔数无效')
    rate = _number(row['win_rate']) if n else None
    if n and not 0 <= rate <= 1:
        raise ValueError('胜率无效')
    return dict(n=n, win_rate=rate, account_return=_number(row['account_return']),
                max_dd=_number(row['max_dd']), end_value=_number(row['end_value']))


def _report(report, years):
    rows = {str(row['year']): row for row in report['annual']}
    if len(report['annual']) != len(years) or set(rows) != set(years):
        raise ValueError('年度分解不完整')
    annual = [dict(year=y, start_value=_number(rows[y]['start_value']), **_metrics(rows[y])) for y in years]
    for before, after in zip(annual, annual[1:]):
        if not math.isclose(before['end_value'], after['start_value'], abs_tol=.01):
            raise ValueError('跨年权益不衔接')
    if len(years) == 1 and not math.isclose(annual[0]['start_value'], 100000, abs_tol=.01):
        raise ValueError('独立留出账户期初资金不符')
    # 权益沿用回测账户原值，全期胜率和最大回撤均直接取全期汇总。
    summary = dict(start_value=annual[0]['start_value'], **_metrics(report['summary']))
    return dict(summary=summary, annual=annual)


@lru_cache(maxsize=1)
def _read(path, inode, mtime_ns, size):
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        data = json.load(stream)
    result = dict(available=True, **{key: _settings(data[key]) for key in _PLANS})
    for mode in ('continuous', 'test', 'carry'):
        if mode == 'carry' and mode not in data:
            continue
        years = _YEARS[-1:] if mode == 'test' else _YEARS
        result[mode] = {key: _report(data[mode][key], years) for key in _PLANS}
    return result


@lru_cache(maxsize=1)
def _read_rotation(path, inode, mtime_ns, size):
    """全市场滚动选股独立复核，只取本次研究的四个账户汇总。"""
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        data = json.load(stream)
    selected = data['selected']
    if not isinstance(selected, str) or not selected.strip() or len(selected) > 200:
        raise ValueError('选定配置无效')
    result = dict(selected=selected.strip())
    for mode, years in (('carry', _YEARS), ('test', _YEARS[-1:])):
        result[mode] = {key: _report(data[mode][key], years)['summary'] for key in _PLANS}
    return result


@lru_cache(maxsize=1)
def _read_market_check(path, inode, mtime_ns, size):
    """额外试验与原选股结果分开缓存，忽略逐笔记录及其他试验。"""
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        case = json.load(stream)['cases']['大盘过滤']
    return dict(carry=_report(case['carry'], _YEARS)['summary'],
                test=_report(case['test'], _YEARS[-1:])['summary'])


def _load(path, reader):
    if path.resolve() != path:
        raise OSError('归档位置无效')
    stat = path.stat()
    return reader(path, stat.st_ino, stat.st_mtime_ns, stat.st_size)


def review():
    try:
        result = _load(_ARCHIVE, _read)
    except FileNotFoundError:
        result = dict(available=False, message='尚无反转重排滚动复利结果。' + _GENERATE)
    except _READ_ERRORS:
        result = dict(available=False, message='滚动复利归档损坏或记录不全。' + _GENERATE)
    try:
        rotation = _load(_ROTATION, _read_rotation)
    except _READ_ERRORS:
        return result
    try:
        market = _load(_ROTATION.with_name('market_check.json.gz'), _read_market_check)
    except _READ_ERRORS:
        return dict(result, rotation=rotation)
    return dict(result, rotation=dict(rotation, market=market))


def _is_day(day):
    try:
        return isinstance(day, str) and date.fromisoformat(day).isoformat() == day
    except ValueError:
        return False


def _label(text):
    if not isinstance(text, str) or len(text) > 500:
        raise ValueError('归档文本无效')
    return text


def _independent_days(days, account):
    """独立账户仅复用同日锁参信号，仓位、预算、持仓决策均按独立账户取值。"""
    fields = ('curve', 'daily_orders', 'daily_events', 'budgets')
    if 'budgets' not in account:
        return []
    dates = sorted(day for day in days if day.startswith('2026-'))
    if any(not isinstance(account[key], list) or len(account[key]) != len(dates) for key in fields):
        raise ValueError('独立账户记录不完整')
    bought = decided = None
    for i, day in enumerate(dates):
        point, orders, events, budget = (account[key][i] for key in fields)
        if point['day'] != day or not isinstance(orders, list):
            raise ValueError('独立账户日期错位')
        amounts = {_code(item['code']): _number(item['amount']) for item in orders}
        if (len(amounts) != len(orders) or any(v <= 0 for v in amounts.values())
                or not amounts.keys() <= {item['code'] for item in days[day]['candidates']}):
            raise ValueError('独立账户拟买记录无效')
        days[day]['independent'] = dict(exposure=point['exposure'], events=events, budget=budget,
                                        amounts=amounts, previous_buy=bought, previous_event=decided)
        if amounts:
            bought = day
        if events:
            decided = day
    return dates[::-1]


@lru_cache(maxsize=7)
def _read_daily(path, inode, mtime_ns, size):
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        data = json.load(stream)
    if path == _PAYOFF and data['payoff'] is not True:
        raise ValueError('盈亏比与动态预算归档标识无效')
    days = {row['day']: row for row in data['days']}
    if not days or len(days) != len(data['days']) or not all(map(_is_day, days)):
        raise ValueError('选股归档日期异常')
    reports = dict(selected=_label(data['selected']), dates=sorted(days, reverse=True))
    for mode, years in (('carry', _YEARS), ('test', _YEARS[-1:])):
        reports[mode] = {key: _report(data[mode][key], years) for key in _PLANS}
    if path in (_WEAK, _REBOUND, _PAYOFF) and 'weak' in data:
        reports['weak'] = {mode: {k: _number(data['weak'][mode][k]) for k in _PLANS}
                           for mode in ('carry', 'test')}
    if path == _PAYOFF:
        for row in days.values():
            row.pop('independent', None)
        reports['independent_dates'] = _independent_days(days, data['test']['opt'])
    if path != _REGIME:
        bought = decided = None
        for day in reversed(reports['dates']):
            row = days[day]
            row['previous_buy'], row['previous_event'] = bought, decided
            if any(_number(item['amount']) > 0 for item in row['candidates']):
                bought = day
            if row['events']:
                decided = day
    return reports, days


def _code(value):
    if not isinstance(value, str) or len(value) != 6 or not value.isascii() or not value.isdigit():
        raise ValueError('股票代码无效')
    return value


def _daily_plan(row):
    """只投影当天已有的排序和预算，零预算的候选仍保留原排名。"""
    period, paused = row['period'], row.get('paused', False)
    if (type(period) is not int or period < 0 or type(paused) is not bool
            or not isinstance(row['candidates'], list)):
        raise ValueError('策略参数无效')
    candidates, seen = [], set()
    for item in row['candidates']:
        code, amount = _code(item['code']), _number(item['amount'])
        if code in seen or amount < 0 or (paused and amount > 0):
            raise ValueError('候选代码或拟买预算无效')
        seen.add(code)
        candidates.append(dict(code=code, industry=_label(item['industry']), amount=amount))
    metrics = {k: _number(row[k]) if row[k] is not None else None for k in ('exposure', 'index', 'ma60')}
    return dict(day=row['day'], policy=_label(row.get('policy', '')), paused=paused,
                period=period, candidates=candidates, **metrics)


def _regime_day(row):
    fields = ('breadth', 'limit_up', 'limit_down', 'turnover', 'flow', 'concentration')
    metrics = {key: _number(row[key]) if row[key] is not None else None for key in fields}
    target = row['target']
    if type(target) is not int or not 0 <= target <= 90 or not isinstance(row['leaders'], list):
        raise ValueError('策略参数无效')
    return dict(**_daily_plan(row), state=_label(row['state']), style=_label(row['style']),
                target=target, leaders=list(map(_label, row['leaders'])), **metrics)


def _leader_day(row):
    plan = _daily_plan(row)
    if not isinstance(row['events'], list) or 'paused' not in row or len(plan['candidates']) > 12:
        raise ValueError('当日决策缺失')
    ranks = set()
    for stock, item in zip(plan['candidates'], row['candidates']):
        original, streak = item['original'], item['streak']
        leader, persistence = _number(item['leader']), _number(item['persistence'])
        if (type(original) is not int or not 1 <= original <= 12 or original in ranks
                or type(streak) is not int or not 0 <= streak <= 20
                or not 0 <= leader <= 1 or not 0 <= persistence <= 1):
            raise ValueError('候选排名或评分无效')
        ranks.add(original)
        stock.update(original=original, leader=leader, persistence=persistence, streak=streak)
    events = []
    for item in row['events']:
        if item['action'] not in ('延持', '卖出'):
            raise ValueError('历史持仓决策无效')
        events.append(dict(code=_code(item['code']), action=item['action'], reason=_label(item['reason'])))
    return dict(plan, events=events, previous_buy=row['previous_buy'], previous_event=row['previous_event'])


def _weak_day(row, reasons=('到期', '亏损退出', '主动降仓')):
    plan = _leader_day(row)
    state, target, stop = row['state'], row['target'], _number(row['stop'])
    prior = row.get('prior_state')
    if (state not in ('弱势', '预警', '常态') or type(target) is not int
            or prior not in (None, '期初', '弱势', '预警', '常态')
            or not 0 <= target <= 90 or not 0 <= stop <= 1):
        raise ValueError('弱市防守参数无效')
    for stock, item in zip(plan['candidates'], row['candidates']):
        stock.update(excess5=_number(item['excess5']), excess20=_number(item['excess20']))
    for event in plan['events']:
        if event['action'] != '卖出' or event['reason'] not in reasons:
            raise ValueError('弱市防守决策无效')
    return dict(plan, state=state, prior_state=prior, target=target, stop=stop)


def _phase_day(row, reasons):
    plan = _weak_day(row, reasons=reasons)
    phase, count = row['phase'], row['rebound']
    if (phase not in ('上涨', '震荡', '下跌', '反弹') or type(count) is not int or not 0 <= count <= 4
            or (phase == '反弹' and (plan['state'] != '弱势' or count < 3))):
        raise ValueError('市场阶段无效')
    return dict(plan, phase=phase, rebound=count)


def _rebound_day(row):
    plan = _phase_day(row, ('到期', '个股独立风险'))
    ready, limit = row['model_ready'], _number(row['risk_limit'])
    if type(ready) is not bool or not 0 <= limit <= 1:
        raise ValueError('模型状态无效')
    for stock, item in zip(plan['candidates'], row['candidates']):
        model, risk = _number(item['model']), _number(item['risk'])
        if not 0 <= model <= 1 or not 0 <= risk <= 1:
            raise ValueError('模型分位或个股风险分无效')
        stock.update(model=model, risk=risk)
    return dict(plan, model_ready=ready, risk_limit=limit)


def _payoff_plan(row):
    plan = _phase_day(row, ('到期',))
    recovery = row['recovery']
    prob, diffusion = _number(recovery['prob']), _number(recovery['diffusion'])
    ready, confirm = recovery['ready'], recovery['confirm']
    if (type(ready) is not bool or type(confirm) is not bool
            or not 0 <= prob <= 1 or not 0 <= diffusion <= 1):
        raise ValueError('修复信号无效')
    budget = {key: _number(row['budget'][key]) for key in ('target', 'stock', 'risk', 'dd')}
    cut, volatility = row['budget']['cut'], _number(row['volatility'])
    if (type(cut) is not bool or not -1 <= budget['dd'] <= 0 or volatility < 0 or plan['stop'] != 0
            or budget['target'] != plan['target'] or not 0 <= budget['stock'] <= 100
            or not 0 <= budget['risk'] <= 100):
        raise ValueError('动态预算无效')
    for stock, item in zip(plan['candidates'], row['candidates']):
        payoff, eligible = item['payoff'], item['eligible']
        values = {key: _number(payoff[key]) for key in ('win', 'gain', 'loss', 'ratio', 'edge', 'mae')}
        if (type(eligible) is not bool or type(payoff['ready']) is not bool
                or not 0 <= values['win'] <= 1 or min(values[k] for k in ('gain', 'loss', 'ratio', 'mae')) < 0
                or (stock['amount'] and not eligible)):
            raise ValueError('候选盈亏比或拟买资格无效')
        stock.update(payoff=dict(values, ready=payoff['ready']), eligible=eligible)
    return dict(plan, recovery=dict(prob=prob, ready=ready, diffusion=diffusion, confirm=confirm),
                budget=dict(budget, cut=cut), volatility=volatility)


def _payoff_day(row):
    plan = _payoff_plan(row)
    if row['day'].startswith('2026-') and 'independent' in row:
        account = row['independent']
        amounts = account['amounts']
        candidates = [dict(item, amount=amounts.get(item['code'], 0)) for item in row['candidates']]
        independent = _payoff_plan(dict(row, **account, candidates=candidates, target=account['budget']['target']))
        plan['independent'] = {key: independent[key] for key in
                               ('exposure', 'events', 'target', 'budget', 'previous_buy', 'previous_event')}
        plan['independent']['amounts'] = amounts
    return plan


def _daily_review(day, path, project, title, script):
    if day and not _is_day(day):
        raise ValueError('请选择 YYYY-MM-DD 格式的归档日')
    try:
        reports, days = _load(path, _read_daily)
        day = day or reports['dates'][0]
        if day in days:
            return dict(available=True, **reports, **project(days[day]))
    except FileNotFoundError:
        return dict(available=False, message=f'尚无{title}模拟归档。可在项目根目录运行 python -B -m {script} 生成。')
    except _READ_ERRORS:
        return dict(available=False, message=f'{title}归档损坏或记录不完整，请重新生成后读取。')
    raise ValueError('所选日期没有模拟记录，请重新读取最新归档')


def regime_review(day=''):
    return _daily_review(day, _REGIME, _regime_day, '市场环境选股', 'scripts.regime_review all')


def leader_review(day='', version='default'):
    if version == 'payoff':
        result = _daily_review(day, _PAYOFF, _payoff_day, '盈亏比与动态预算', 'scripts.payoff_review all')
        return dict(result, version=version)
    if version == 'rebound':
        result = _daily_review(day, _REBOUND, _rebound_day, '弱势反弹与分市场模型', 'scripts.rebound_review all')
        return dict(result, version=version)
    if version == 'weak':
        return dict(_daily_review(day, _WEAK, _weak_day, '弱市防守', 'scripts.weak_review all'), version=version)
    if not isinstance(version, str) or version not in _LEADER_VERSIONS:
        raise ValueError('未知的龙头与趋势研究版本')
    folder, script = _LEADER_VERSIONS[version]
    path = _LEADER.parent / folder / 'review.json.gz' if folder else _LEADER
    result = _daily_review(day, path, _leader_day, '龙头与趋势', script)
    if version == 'rank_only' and not result['available']:
        result['message'] += ' 仅排序探索需先生成高盈利延持探索归档。'
    return dict(result, version=version)
