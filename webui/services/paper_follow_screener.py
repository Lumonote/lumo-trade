"""模拟盘按当日收盘快照选股。复用组合研究的计算口径，不创建或替换交互研究任务。"""
from __future__ import annotations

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
    if not isinstance(sort, str) or sort not in stock_screener_service.SORT_KEYS:
        raise ValueError('跟单排序字段无效')
    if source == 'portfolio':
        plans = screener_research_service.dispatch({'action': 'init'})
        plan = next((p for p in plans['builtins'] + plans['plans'] if p['id'] == cfg.get('portfolio_id')), None)
        if not plan:
            raise ValueError('跟单组合不存在，请重新选择投资组合')
        label, legs = plan['name'], plan['legs']
    elif source == 'screener':
        label = '条件选股'
        # 单策略仅用于选股，实际持有期和金额由模拟盘设置决定。
        legs = [dict(name=label, period=5, weight=100, conditions=cfg.get('conditions'))]
    else:
        raise ValueError('未知的跟单选股来源')
    screener_replay.validate(legs)
    if not all(_has_filter(leg['conditions'], standalone=source == 'screener') for leg in legs):
        raise ValueError('请至少设置一项有效的选股条件，仅排除 ST 或涨停股不足以跟单')
    return label, legs, sort


def validate_screen_config(cfg):
    for source in ('portfolio', 'screener'):
        if cfg.get(source + '_enabled'):
            _selection(source, cfg)


def screen_candidates(source, cfg, date):
    """逐来源检查最新配置，在同一只读快照中核对日期和计算信号。"""
    daily_history.parse_day(date)
    label, legs, sort = _selection(source, cfg)
    spec = dict(mode='screen', start=date, end=date, legs=legs, sort=sort)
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
    if source == 'portfolio' and _selection(source, cfg) != (label, legs, sort):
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
    return dict(label=label, stocks=stocks, updated_at=date, message=message)
