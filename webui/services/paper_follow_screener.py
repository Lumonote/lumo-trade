"""模拟盘按当日收盘快照选股。复用组合研究的计算口径，不创建或替换交互研究任务。"""
from __future__ import annotations

from analysis.portfolio_execution import buy_lot, shadow_step
from analysis.portfolio_policy import allocate, normalize
from data_store.connection import get_conn
from webui.services import daily_history, screener_replay, screener_research_service, stock_screener_service


def _has_filter(conditions, *, standalone):
    # 空参数组、关闭的开关、独立选股页的排除项都不能单独启动全市场跟单。
    if conditions.get('sector') or conditions.get('preset', {}).get('labels'):
        return True
    for group, fields in conditions.items():
        if group in ('sector', 'preset'):
            continue
        for key, value in fields.items():
            if key == 'window' or (standalone and key in ('exclude_st', 'exclude_limit_up')):
                continue
            if value is not False:  # 数值阈值 0 仍然有效
                return True
    return False


def _selection(source, cfg):
    sort = cfg.get('screen_sort', 'main_net_wan')
    plan = {}
    if source == 'portfolio':
        plans = screener_research_service.dispatch({'action': 'init'})
        choices = plans['builtins'] + plans.get('templates', []) + plans['plans']
        plan = next((p for p in choices if p['id'] == cfg.get('portfolio_id')), None)
        if not plan:
            raise ValueError('跟单组合不存在，请重新选择投资组合')
        label, legs = plan['name'], plan['legs']
        if plan.get('execution') != 'legacy':
            sort = plan.get('sort') or sort
            normalize(plan.get('policy'))
    elif source == 'screener':
        label = '条件选股'
        # 单策略仅用于选股，实际持有期和金额由模拟盘设置决定。
        legs = [dict(name=label, period=5, weight=100, conditions=cfg.get('conditions'))]
    else:
        raise ValueError('未知的跟单选股来源')
    if not isinstance(sort, str) or sort not in stock_screener_service.SORT_KEYS:
        raise ValueError('跟单排序字段无效')
    screener_replay.validate(legs)
    if not all(leg.get('style') in ('leader', 'low_vol') or
               _has_filter(leg['conditions'], standalone=source == 'screener') for leg in legs):
        raise ValueError('请至少设置一项有效的选股条件，仅排除 ST 或涨停股不足以跟单')
    return label, legs, sort, plan


def validate_screen_config(cfg):
    for source in ('portfolio', 'screener'):
        if cfg.get(source + '_enabled'):
            _selection(source, cfg)


def screen_candidates(source, cfg, date):
    """逐来源检查最新配置，在同一只读快照中核对日期和计算信号。"""
    daily_history.parse_day(date)
    label, legs, sort, plan = _selection(source, cfg)
    spec = dict(mode='screen', start=date, end=date, legs=legs, sort=sort)
    managed = source == 'portfolio' and plan.get('execution') != 'legacy'
    if managed:
        spec.update(follow=True, policy=normalize(plan.get('policy')), execution='realistic')
    db = get_conn()
    db.execute('BEGIN')
    with db:
        # 研究页可以回退到最近可用日期；自动委托必须等到当天数据齐备才计算。
        latest = screener_replay.latest_day(db, date)
        if latest != date:
            raise ValueError(f'等待 {date} 的收盘数据，最近可用资金日为 {latest}')
        result = screener_replay.replay(db, spec, lambda *_: None, lambda: None)
    if result['updated_at'] != date:
        raise ValueError('选股信号日期与跟单日期不符')
    # 编辑组合时 ID 保持不变。耗时筛选期间若组合发生变化，丢弃本次结果。
    if source == 'portfolio' and _selection(source, cfg) != (label, legs, sort, plan):
        raise ValueError('投资组合已更新，请重新检查跟单')

    stocks = []
    for row in result['stocks']:
        # 缺排序值时研究页面按股票代码兜底展示，自动委托不采用该顺序。
        if stock_screener_service._num(row.get(sort), None) is None:
            continue
        hits = row['hits'] or [f"收盘 {row['price']:g} 元，涨跌幅 {row['change_pct']:g}%"]
        names = [legs[i]['name'] for i in row['legs']] if source == 'portfolio' else []
        reason = ' · '.join(names + hits)
        stocks.append(dict(code=row['code'], name=row['name'], reason=reason, opp_score=row.get('opp_score')))
    if result['stocks'] and not stocks:
        raise ValueError('命中股票均缺少所选排序字段，请检查数据或调整排序')
    # 研究结果总有一条样本计数说明。没有命中且还有覆盖提示时，展示首个缺口。
    notes = result.get('notes') or []
    message = notes[0] if not stocks and len(notes) > 1 else ''
    scan = dict(label=label, stocks=stocks, updated_at=date, message=message)
    if managed:
        scan.update(frame=result['frame'], legs=legs, policy=spec['policy'], sort=sort, cost=plan.get('cost', .2),
                    version=plan.get('version'), portfolio_id=plan['id'])
    return scan


def update_shadow(scan, paper, state):
    """仅使用当日收盘快照推进。暂停新增仓位时仍跟踪各策略，以便恢复。"""
    if not scan['policy']['health_gate']:
        state.pop('shadow', None)
        return
    identity = {k: scan.get(k) for k in ('portfolio_id', 'version', 'sort', 'policy', 'legs', 'cost')}
    current = state.get('shadow', {})
    snapshot = current.get('snapshot') if current.get('plan') == identity else None
    frame = scan['frame']
    if snapshot and paper.trading_days(snapshot['day'], frame['day']) > 1:
        snapshot = None  # 不把缺失期间的挂单追溯到今日
    health, next_state = shadow_step(frame, scan['legs'], scan['policy'],
                                     paper.ensure_account()['initial_cash'], scan['cost'], snapshot)
    state['shadow'] = dict(plan=identity, health=health, snapshot=next_state)


def portfolio_buys(scan, cfg, paper, state, remaining):
    """先扣除所有来源的持仓和在途买单，再用收盘信号分配下一交易日预算。"""
    entries = state['entries']
    frame, legs = scan['frame'], scan['legs']
    plan_id, quotes = scan['portfolio_id'], frame['quotes']
    policy, cost = scan['policy'], scan['cost']
    used = sum(e.get('source') == 'portfolio' and e['report_date'] == frame['day']
               for e in entries.values())
    allowance = min(remaining, policy['daily_limit'] - used)
    if allowance <= 0:
        return [], '已达组合每日开仓上限'
    equity, cash, balances = paper.follow_book(quotes)
    owners = {e['code']: e['execution'] for e in entries.values()
              if e.get('execution') and e.get('status') in ('open', 'closing')}
    held = []
    for code, value in balances.items():
        owner = owners.get(code, {})
        leg = owner.get('leg', -1) if owner.get('portfolio_id') == plan_id else -1
        if not 0 <= leg < len(legs) or legs[leg]['name'] != owner.get('leg_name'):
            leg = -1
        q = quotes.get(code)
        held.append(dict(code=code, value=value, leg=leg,
                         industry=getattr(q, 'industry', '') or owner.get('industry', ''),
                         theme=getattr(q, 'theme', '') or owner.get('theme', '')))
    by_code = {row['code']: row for row in scan['stocks']}
    signals = [{code: reason for code, reason in items.items() if code in by_code
                and f"{frame['day']}:{code}" not in entries} if ready else {}
               for items, ready in zip(frame['signals'], frame['available'])]
    if not any(signals):
        return [], '当日候选重复或缺少可用数据'
    cfg_policy = dict(policy, daily_limit=allowance,
                      stock_cap=min(policy['stock_cap'], cfg['per_stock_amount'] / max(equity, .01) * 100))
    health = frame.get('health')
    if policy['health_gate']:
        health = state.get('shadow', {}).get('health', health)
    choices = allocate(legs, cfg_policy, signals, quotes, held, equity=equity, cash=cash,
                       regime=frame['regime'], health=health)
    buys = []
    for choice in choices:
        code, leg = choice['code'], choice['leg']
        q = quotes[code]
        amount = min(cfg['per_stock_amount'], choice['amount'])
        if not buy_lot(amount, q.close, policy, cost)[0]:
            continue
        execution = dict(portfolio_id=plan_id, version=scan.get('version'), label=scan['label'],
                         leg=leg, leg_name=legs[leg]['name'], period=legs[leg]['period'],
                         policy=policy, cost=cost, regime=frame['regime'], reason=choice['reason'],
                         industry=q.industry, theme=q.theme, signal_price=q.close, atr=q.atr or 0.)
        buys.append(dict(by_code[code], execution=execution, amount=amount))
    message = '风险收缩，暂停新增仓位' if frame['regime'] == 'halt' else '按组合风控、持仓及可用预算筛选'
    return buys, message
