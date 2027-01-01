"""条件选股研究模式。最新收盘筛选和历史回测共用同一条逐日计算路径。"""
from __future__ import annotations

import bisect
import datetime as dt
from collections import Counter, defaultdict, deque

from analysis import accumulation_detector, bull_stock_factors as bull
from analysis.portfolio_signals import STYLES, match_style, regime, style_leg
from analysis.screener_portfolio import PERIODS, Portfolio
from data_store import screener_history as source
from webui.services import stock_screener_service as sc


def _leg(name, period, labels, sector='', **flow):
    conditions = dict(market={'exclude_st': True}, preset={'labels': labels, 'mode': 'all', 'shrink_ratio': .5})
    if flow:
        conditions['flow'] = flow
    if sector:
        conditions['sector'] = sector
    return dict(name=name, period=period, weight=100, conditions=conditions)


def builtins():
    rules = [
        _leg('资金持续流入', 3, ['vol_shrink'], 'hot', streak_days=2),
        style_leg('reversal', 5),
        _leg('高胜率', 5, ['ma_golden','vol_shrink','pair_bottom']),
        _leg('主力进攻', 3, ['vol_shrink'], 'hot', main_net_min=3000),
        style_leg('trend', 3),
    ]
    return [dict(id='mix', name='综合策略', legs=[dict(r, weight=50) for r in rules[:2]])] + [
        dict(id=key, name=r['name'], legs=[r])
        for key, r in zip(('flow','reversal','golden','inflow','trend'), rules)]


_FIELDS = {
    'market': 'exclude_st exclude_limit_up pct_min pct_max price_min price_max boards turnover_min',
    'flow': 'main_net_min net_rate_min streak_days', 'radar': 'activity_min changes_min direction',
    'accum': 'window qualified_only score_min', 'dragon': 'days net_min_wan quant_seat',
    'opportunity': 'score_min', 'bull': 'strategies', 'quant': 'buy_min sell_max',
    'tech': 'above_ma20 ma_bull new_high_20 macd_golden kdj_golden rsi_min rsi_max vol_ratio_min',
    'preset': 'labels mode ' + ' '.join(sc.PRESET_DEFAULTS),
}
_CHOICES = {'direction': ('拉抬','砸盘','排除砸盘'), 'mode': ('all','any'),
            'window': (20,40,60), 'days': (1,3,5,10), 'streak_days': range(1,11)}
_LISTS = {'boards': sc.BOARD_PREFIX, 'labels': sc.PRESET_KEYS, 'strategies': bull.STRATEGIES}
_FLAGS = {'exclude_st','exclude_limit_up','qualified_only','quant_seat','above_ma20','ma_bull',
          'new_high_20','macd_golden','kdj_golden'}


def validate(legs):
    if not isinstance(legs, list) or not 1 <= len(legs) <= 6:
        raise ValueError('请选择一至六个子策略')
    for leg in legs:
        if not isinstance(leg, dict) or not isinstance(leg.get('name'), str) or not 1 <= len(leg['name'].strip()) <= 40:
            raise ValueError('策略名称需为 1 至 40 字')
        if (type(leg.get('period')) is not int or leg['period'] not in PERIODS
                or type(leg.get('weight')) is not int or not 1 <= leg['weight'] <= 100):
            raise ValueError('持有周期或权重无效')
        cond = leg.get('conditions')
        error = sc._conditions_error(cond)
        if error:
            raise ValueError(error)
        if leg.keys() - {'name', 'conditions', 'period', 'weight', 'style'}:
            raise ValueError('存在不支持的子策略设置')
        if 'style' in leg and leg['style'] not in STYLES:
            raise ValueError('策略风格无效')
        if cond.get('sector', '') not in ('','hot','hot_net','peers'):
            raise ValueError('板块条件无效')
        for group, values in cond.items():
            if group == 'sector':
                continue
            if group not in _FIELDS or not isinstance(values, dict) or values.keys() - set(_FIELDS[group].split()):
                raise ValueError('存在不支持的历史条件，请检查组合')
            for key, val in values.items():
                if key in _LISTS:
                    ok = (isinstance(val, list) and 0 < len(val) <= len(_LISTS[key])
                          and all(isinstance(k,str) and k in _LISTS[key] for k in val) and len(set(val)) == len(val))
                elif key in _CHOICES:
                    ok = type(val) in (int, str) and val in _CHOICES[key]
                elif key in _FLAGS:
                    ok = isinstance(val, bool)
                else:
                    ok = type(val) in (float, int) and sc._num(val, None) is not None
                    if ok and key in ('score_min', 'activity_min', 'rsi_min', 'rsi_max'):
                        ok = 0 <= val <= 100
                    if ok and key in ('buy_min', 'sell_max'):
                        ok = type(val) is int and 0 <= val <= 30
                    if ok and key == 'changes_min':
                        ok = type(val) is int and val >= 1
                    if ok and key in ('turnover_min', 'vol_ratio_min', 'price_min', 'price_max'):
                        ok = val >= 0
                if not ok:
                    raise ValueError('条件取值无效 ' + key)
    if sum(x['weight'] for x in legs) != 100:
        raise ValueError('子策略权重合计应为 100%')


def peers(quotes, industry):
    # 每股至少十个同行；行业涨幅和净流入都剔除本股，对并列名次从严。
    groups = defaultdict(list)
    for code in quotes.keys() & industry.keys():
        q = quotes[code]
        if 'ST' not in q.name.upper():
            groups[industry[code][1]].append(code)
    aggregates = {name: (sum(quotes[c].pct for c in codes), sum(quotes[c].net for c in codes))
                  for name, codes in groups.items() if len(codes) >= 11}
    if len(aggregates) < 10:
        return {}
    means = {name: round(v[0]/len(groups[name]), 10) for name, v in aggregates.items()}
    ranks = sorted(means.values())
    result = {}
    for name, (pct, net) in aggregates.items():
        for code in groups[name]:
            mean = round((pct-quotes[code].pct)/(len(groups[name])-1), 10)
            beaten = bisect.bisect_left(ranks, mean) - int(means[name] < mean)
            result[code] = (name, mean, round(net-quotes[code].net, 2), beaten/(len(ranks)-1))
    return result


def _context(db, days, i, cutoff, conditions, quotes, history, slices, screen):
    day = days[i]
    ctx = {}
    if any(c.get('sector','').startswith('hot') for c in conditions):
        ctx['snapshot'], ctx['hot'] = source.sectors(db, day, cutoff)
    if any(c.get('sector') == 'peers' for c in conditions):
        ctx['peers'] = peers(quotes, history.industry)
    if any(c.get('bull') for c in conditions):
        ctx['bull'] = bull.evaluate(bull.assemble_panel(list(slices)))['stocks']
    if screen or any(c.get('radar') or 'turnover_min' in c.get('market', {}) for c in conditions):
        ctx['radar'] = {r[0]: dict(r) for r in db.execute('''SELECT code,activity,changes_total,direction,turnover,price
            FROM quant_radar_stock_daily WHERE trade_date=? AND updated_at>=? AND updated_at<?''',
            (day, day+'T15:00', cutoff)) if r[0] in quotes and quotes[r[0]].close == r[5]}
        for code, row in ctx['radar'].items():
            quotes[code].turnover = row['turnover']
        for key, turn, close in db.execute('SELECT ts_code,turnover_rate,close FROM daily_basic WHERE trade_date=?', (day.replace('-', ''),)):
            if (key[:6] in quotes and source.a_share(key) and turn is not None
                    and close == quotes[key[:6]].close):
                quotes[key[:6]].turnover = turn
    if any(c.get('opportunity') for c in conditions):
        ctx['scores'] = dict(db.execute('''SELECT code,total_score FROM opportunity_item WHERE run_id=(
            SELECT id FROM opportunity_run WHERE run_date=? AND run_at>=? AND run_at<?
            ORDER BY run_at DESC,id DESC LIMIT 1) AND degraded=0''', (day,day+'T15:00',cutoff)))
    for window in {c['dragon'].get('days', 5) for c in conditions if c.get('dragon')}:
        first = days[max(0, i-window+1)]
        count = db.execute('''SELECT COUNT(DISTINCT trade_date) FROM dragon_tiger_list
                              WHERE trade_date BETWEEN ? AND ?''', (first,day)).fetchone()[0]
        if count < window:
            ctx[window] = {}
            continue
        rows = db.execute('''SELECT ts_code, SUM(net_amount) FROM dragon_tiger_list
                             WHERE trade_date BETWEEN ? AND ? GROUP BY ts_code''', (first,day))
        ctx[window] = {key[:6]: round(net/10000,2) for key,net in rows if net is not None}
        ctx['seat',window] = {r[0][:6] for r in db.execute('''SELECT ts_code FROM dragon_tiger_inst
                               WHERE is_quant=1 AND trade_date BETWEEN ? AND ?''', (first,day))}
    return ctx


def _min(value, group, key):
    return key not in group or (value is not None and value >= group[key])


def _filters(code, q, c, ctx, flow_history):
    """None 代表字段不足，False 代表明确不满足，其余为命中说明。"""
    m, f, sector = c.get('market', {}), c.get('flow', {}), c.get('sector')
    hits = []
    if ((m.get('exclude_st') and 'ST' in q.name.upper()) or (m.get('exclude_limit_up') and q.close >= q.upper)
            or (m.get('boards') and sc._board_of(code) not in m['boards'])
            or not _min(q.pct,m,'pct_min') or q.pct > m.get('pct_max', q.pct)
            or not _min(q.close,m,'price_min') or q.close > m.get('price_max', q.close)):
        return False
    if 'turnover_min' in m and q.turnover is None:
        return None
    if not _min(q.turnover,m,'turnover_min'):
        return False
    if 'net_rate_min' in f and q.rate is None:
        return None
    if not (_min(q.net, f, 'main_net_min') and _min(q.rate,f,'net_rate_min') and _min(q.streak,f,'streak_days')):
        return False
    if f:
        hits.append(f'主力 {q.net:.0f} 万' + (f' · 连续 {q.streak} 日' if 'streak_days' in f else ''))
    if sector == 'peers':
        group = ctx['peers'].get(code)
        if not group:
            return None
        name, mean, amount, rank = group
        if rank < .8 or mean <= 0 or amount <= 0:
            return False
        hits.append(f'{name} · 同行 +{mean:.2f}% · 净流入')
    elif sector:
        if not ctx['snapshot']:
            return None
        hot = next((r for r in ctx['hot'].get(code, []) if sector == 'hot' or (r[2] or 0) > 0), None)
        if not hot:
            return False
        hits.append(f'{hot[0]} · 热点第 {hot[1]}')
    if c.get('bull'):
        info = ctx['bull'].get(code)
        if not info:
            return None
        if not set(info['tags']).intersection(c['bull']['strategies']):
            return False
        hits.extend(info['hits'])
    if (radar := c.get('radar')):
        row = ctx['radar'].get(code)
        if not row:
            return None
        direction = radar.get('direction')
        if (('activity_min' in radar and row['activity'] is None)
                or ('changes_min' in radar and row['changes_total'] is None) or (direction and not row['direction'])):
            return None
        if (not _min(row['activity'],radar,'activity_min') or not _min(row['changes_total'],radar,'changes_min')
                or (direction == '排除砸盘' and row['direction'] == '砸盘')
                or (direction and direction != '排除砸盘' and row['direction'] != direction)):
            return False
        hits.append('盘口异动')
    if (dragon := c.get('dragon')):
        window = dragon.get('days',5)
        if not ctx[window]:
            return None
        if code not in ctx[window] or not _min(ctx[window][code],dragon,'net_min_wan'):
            return False
        if dragon.get('quant_seat') and code not in ctx['seat',window]:
            return False
        hits.append('龙虎榜')
    if (opp := c.get('opportunity')):
        if ctx['scores'].get(code) is None:
            return None
        if not _min(ctx['scores'][code],opp,'score_min'):
            return False
        hits.append('机会分达标')
    if (accum := c.get('accum')):
        data = accumulation_detector.detect(list(flow_history[code]), window=accum.get('window',40))
        if not data:
            return None
        if (accum.get('qualified_only') and not data['qualified']) or not _min(data['score'],accum,'score_min'):
            return False
        ctx.setdefault('accum', {})[code] = data['score']
        hits.append(f"吸筹评分 {data['score']}")
    return hits


def _available(bars, params):
    labels = params.get('labels', [])
    if not labels:
        return True
    def ready(label):
        size = {'new_high_n':params.get('high_n',20), 'new_low_n':params.get('low_n',20),
                'recent_20cm':params.get('surge_days',10)+1,'first_above_ma20':25,
                'halve_double':60,'ma_convergence':65,'strong_trend':65,'n_reversal':65,
                'old_duck_head':67,'volume_left_peak':61,'vol_burst':60}.get(label,21)
        if len(bars) < size:
            return False
        vol = {'vol_shrink':20,'vol_burst':60,'vol_spike':6,'break_ma20':6,'vol_dod':2,
               'volume_left_peak':61,'box_breakout':6,'old_duck_head':12}.get(label)
        if vol and not all(b['volume'] for b in bars[-vol:]):
            return False
        if label == 'vol_burst' and params.get('amount_min', 0) > 0 and not all(b.get('amount') for b in bars[-5:]):
            return False
        if label in ('yang_through','ma_support','oversold_rebound') and not bars[-1]['open']:
            return False
        if label == 'pair_bottom' and not all(b['low'] for b in bars[-20:]):
            return False
        if label in ('volume_left_peak','old_duck_head','box_breakout','n_reversal'):
            return all(b['high'] and b['low'] for b in bars[-min(65, size):])
        return True
    return (any if params.get('mode') == 'any' else all)(ready(label) for label in labels)


def _match(c, code, bars, hits, current, cache=None, sort=None):
    preset, tech, quant = c.get('preset', {}), c.get('tech', {}), c.get('quant', {})
    labels = preset.get('labels', [])
    if not _available(bars, preset):
        return None
    # 与 tech_features.ret(20) 保持相同舍入。大量股票无需再计算全量指标。
    if ('oversold_rebound' in labels and (len(labels) == 1 or preset.get('mode') != 'any')
            and round((bars[-1]['close'] / bars[-21]['close'] - 1) * 100, 10) > -15):
        return False
    # 先按原始量做等价过滤，避免对明显不满足缩量的股票逐股计算全部均线。
    if 'vol_shrink' in labels and (len(labels)==1 or preset.get('mode') != 'any'):
        maximum = max(b['volume'] for b in bars[-20:])
        if bars[-1]['volume']/maximum > preset.get('shrink_ratio', .5):
            return False
    oscillator = sort == 'rsi' or bool(tech.keys() & {'rsi_min','rsi_max','macd_golden','kdj_golden'})
    if 'vol_ratio_min' in tech and not all(b['volume'] for b in bars[-6:]):
        return None
    if tech.get('kdj_golden') and not all(b['high'] and b['low'] for b in bars):
        return None
    feat = {}
    if labels or tech or current:
        # 同一交易日、同一股票的多条子策略常要求同一套特征，按口径复用一次计算。
        patterns = bool(sc.PATTERN_NAMES.keys() & set(labels))
        key = (code, oscillator, patterns)
        if cache is not None and key in cache:
            feat = cache[key]
        else:
            feat = sc.tech_features(bars, code, oscillators=oscillator, patterns=patterns)
            if cache is not None:
                cache[key] = feat
        if not feat:
            return None
        for test, params in ((sc.preset_pass,preset), (sc._tech_pass,tech)):
            ok, reasons = test(feat, params)
            if not ok:
                return False
            hits.extend(reasons)
    if quant:
        if not all(b['open'] and b['high'] and b['low'] and b['volume'] for b in bars):
            return None
        values = sc._quant_signals(bars)
        if not values:
            return None
        if not _min(values['buy'], quant, 'buy_min') or values['sell'] > quant.get('sell_max', 30):
            return False
        feat = dict(feat)
        feat.update(quant_buy=values['buy'], quant_sell=values['sell'])
        hits.append(f"量化买入 {values['buy']} 票")
    return feat



def _stock(code, q, feat, ctx, hits):
    b = ctx.get('bull', {}).get(code, {})
    return dict(code=code, name=q.name, price=q.close, change_pct=q.pct, main_net_wan=q.net,
                net_rate=q.rate, streak=q.streak, turnover=q.turnover, legs=[], hits=hits,
                activity=ctx.get('radar', {}).get(code, {}).get('activity'),
                accum_score=ctx.get('accum', {}).get(code),
                dragon_net_wan=next((v[code] for k, v in ctx.items() if type(k) is int and code in v), None),
                opp_score=ctx.get('scores', {}).get(code),
                ambush_score=sc._pct100(b.get('ambush_score')), pos60=sc._pct100(b.get('pos60')),
                dip60=b.get('dip60'), elasticity=b.get('vol60'),
                **{key: feat.get(key) for key in (*sc.FEATURE_KEYS,'rsi','vol_ratio','quant_buy','quant_sell')})


def latest_day(db, end):
    # 缓存键可能已写入，但内容是前一日的数据或截断的榜单。按日期和股票代码复核。
    prefix = 'raw:moneyflow_dc:'
    raw = {key[len(prefix):] for key, in db.execute('''SELECT key FROM kv_cache
        WHERE namespace='market_capital' AND key BETWEEN ? AND ?''', (prefix, prefix + end))}
    last = end
    while last:
        row = db.execute('''SELECT trade_date FROM moneyflow_dc WHERE top_n=0 AND trade_date<=?
                            ORDER BY trade_date DESC LIMIT 1''', (last,)).fetchone()
        day = max(max(raw, default=''), row[0] if row else '')
        if not day:
            break
        raw.discard(day)
        try:
            date = dt.date.fromisoformat(day)
        except ValueError:
            if row and row[0] == day:
                break
            continue
        if date.isoformat() == day and sum(map(source._flow_ready, source.flow_rows(db, day).values())) >= source.MIN_MARKET:
            return day
        last = (date - dt.timedelta(days=1)).isoformat()
    raise ValueError('缺少可核对的全市场资金快照，请补齐历史')


def _available_day(cond, ctx, valid):
    sector = cond.get('sector', '')
    if not valid or (sector.startswith('hot') and not ctx.get('snapshot')):
        return False
    if sector == 'peers' and not ctx.get('peers'):
        return False
    if cond.get('dragon') and not ctx.get(cond['dragon'].get('days', 5)):
        return False
    return all(not cond.get(group) or ctx.get(key) for group, key in (
        ('radar', 'radar'), ('opportunity', 'scores'), ('bull', 'bull')))


def _tracked_quotes(quotes, signals, tracked):
    """保留到最长持有期的最晚退出日。遇停牌、缺价或跌停继续逐日跟踪。"""
    for hits in signals:
        for code in hits:
            tracked[code] = 0
    result = {}
    for code, age in list(tracked.items()):
        tracked[code] = age + 1
        q = quotes.get(code)
        if q is None:
            continue
        result[code] = q
        # 信号次日买入，开盘模式再多留一日。今日估值和卖出仍需要这根日线。
        if (age >= max(PERIODS) + 2 and q.reference and q.reference > 0 and q.volume and q.volume > 0
                and q.open and min(q.open, q.close) > (q.lower or 0) + 1e-6):
            del tracked[code]
    return result


def _frame(day, index, ctx, quotes, history, signals, values, conditions, valid, closes, tracked):
    """按信号日冻结量价和分组。历史持股即使当天不再入选也保留估值。"""
    ranked = []
    for hits in signals:
        codes = (k for k in hits if values.get(k) is not None)
        ranked.append({k: hits[k] for k in sorted(codes, key=lambda k: (-values[k], k))})
    if tracked is not None:
        quotes = _tracked_quotes(quotes, signals, tracked)
    for code, q in quotes.items():
        themes = ctx.get('hot', {}).get(code)
        if themes:
            q.theme = themes[0][0]
        bars = history.history[code]
        if len(bars) < 2:
            continue
        prices = [b['close'] for b in bars[-21:]]
        q.returns = tuple((v / p - 1.) * 100 for p, v in zip(prices, prices[1:]))
        if len(bars) >= 15 and all(b['high'] and b['low'] for b in bars[-14:]):
            q.atr = sum(max(p, b['high']) - min(p, b['low'])
                        for p, b in zip(prices[-15:-1], bars[-14:])) / 14
    moves = [q.pct for q in valid.values() if 'ST' not in q.name.upper()]
    state = regime(sum(v > 0 for v in moves)/len(moves), sum(moves)/len(moves), closes) if moves else 'halt'
    available = [_available_day(c, ctx, valid) and (not hits or bool(rows))
                 for c, hits, rows in zip(conditions, signals, ranked)]
    return dict(day=day, quotes=quotes, signals=ranked, index=index, regime=state, available=available)


def replay(db, spec, progress, check, screen_cache=None, *, frames_out=None):
    """可选 frames_out 留给离线配对复核，不从 HTTP 参数接收或返回行情面板。"""
    start, end, legs = spec['start'], spec['end'], spec['legs']
    screen = spec['mode'] == 'screen'
    realistic = spec.get('execution') == 'realistic'
    collect = realistic or frames_out is not None or spec.get('follow')
    frames = frames_out if frames_out is not None else []
    tracked = None if screen else {}
    sort = spec.get('sort', 'main_net_wan')
    need_features = screen or (collect and sort not in ('main_net_wan', 'change_pct'))
    end = latest_day(db, end)
    if screen:
        start = (dt.date.fromisoformat(end)-dt.timedelta(days=12)).isoformat()
    if end < start:
        raise ValueError('所选区间缺少全市场资金记录，请补齐历史')
    calendar, index = source.calendar(db, start, end)
    visible = [d for d in calendar if start <= d <= end]
    if not visible:
        raise ValueError('区间没有交易日或本机交易日历缺失，请检查日期并补齐历史')
    if visible[-1] != end:
        raise ValueError('资金日期与交易日历不一致，请补齐历史')
    if screen:
        visible = visible[-1:]
    conditions = [leg['conditions'] for leg in legs]
    # 排序字段不必同时勾选为筛选条件。只给数据加载器追加依赖，保留原始入选规则。
    sources = list(conditions)
    if need_features:
        if sort in ('ambush_score', 'pos60', 'dip60', 'elasticity'):
            sources.append({'bull': {'sort': True}})
        elif sort == 'opp_score':
            sources.append({'opportunity': {'sort': True}})
        elif sort == 'dragon_net_wan' and not any(c.get('dragon') for c in conditions):
            sources.append({'dragon': {'days': 5}})
    use_bull = any(c.get('bull') for c in sources)
    use_accum = any(c.get('accum') for c in sources) or (need_features and sort == 'accum_score')
    days = [d for d in calendar if d < visible[0]][-119:] + visible
    after = next((d for d in calendar if d > days[-1]), None)
    book = None if screen else Portfolio(legs, visible, spec['cost']/100, spec['capital'])
    progress(41, '合并正式日线与本机历史快照')
    reuse = not use_bull and not use_accum and screen_cache is not None
    saved = screen_cache.get('latest') if screen and reuse else None
    if not saved and screen_cache is not None:
        screen_cache.pop('latest', None)
    history = saved[0] if saved else source.History(db, days[0], days[-1], check)
    counts, stocks, universe, gaps = Counter(), {}, set(), []
    missing = [0] * len(legs)
    slices = deque(maxlen=bull.LOOKBACK)
    flow_history = defaultdict(lambda: deque(maxlen=60))
    for i, day in enumerate(days):
        if saved and day < visible[0]:
            continue
        progress(45+int(53*i/len(days)), f'逐日核对 {day} · {i+1}/{len(days)}')
        nxt = days[i+1] if i+1 < len(days) else after
        cutoff = nxt+'T09:15' if nxt else day+'T23:59:59'
        if saved:
            quotes, flows = saved[1], {}
        else:
            quotes, flows = history.read(day, cutoff)
        if reuse and not saved and day == visible[-1]:
            history.labels.close()
            history.extras.clear()
            screen_cache['latest'] = history, quotes
        if use_bull:
            slices.append((day,bull.build_day_slice(flows.values())))
        if use_accum:
            for code in list(flow_history):
                if code in quotes and quotes[code].valid:
                    continue
                del flow_history[code]
            for key, f in flows.items():
                if key[:6] in quotes and quotes[key[:6]].valid:
                    flow_history[key[:6]].append(dict(f, trade_date=day))
        if day < visible[0]:
            continue
        full = bool(saved) or sum(map(source._flow_ready, flows.values())) >= source.MIN_MARKET
        valid = {code:q for code,q in quotes.items() if q.valid and len(history.history[code]) >= 21} if full else {}
        eligible = {code:q for code,q in valid.items() if 'ST' not in q.name.upper()}
        counts['base'] += len(quotes)
        counts['eligible'] += len(eligible)
        counts['incomplete'] += len(quotes)-len(valid)
        universe.update(eligible if all(c.get('market',{}).get('exclude_st') for c in conditions) else valid)
        if not valid:
            gaps.append(day)
        ctx = _context(db,days,i,cutoff,sources,valid,history,slices,need_features)
        if collect and 'hot' not in ctx:
            ctx['snapshot'], ctx['hot'] = source.sectors(db, day, cutoff)
        counts['hot'] += int(ctx.get('snapshot',False))
        counts['peers'] += int(bool(ctx.get('peers')))
        counts['index'] += int(day in index)
        for field in ('radar','scores','bull'):
            counts[field] += int(bool(ctx.get(field)))
        counts['dragon'] += int(any(type(k) is int and not v for k,v in ctx.items()))
        signals = [{} for _ in legs]
        values = {}
        feature_cache = {}
        for j, (code, q) in enumerate(valid.items()):
            if j % 128 == 0:
                check()
            bars = history.history[code]
            for k, cond in enumerate(conditions):
                hits = _filters(code, q, cond, ctx, flow_history)
                if hits is False:
                    continue
                style = legs[k].get('style')
                if hits is not None and style and not match_style(style, bars, q):
                    continue
                feat = _match(cond,code,bars,hits,need_features,feature_cache,sort) if hits is not None else None
                if feat is None:
                    counts['missing'] += 1
                    missing[k] += 1
                    continue
                if feat is False:
                    continue
                if need_features and sort == 'accum_score' and not cond.get('accum'):
                    metrics = accumulation_detector.detect(list(flow_history[code]), window=40)
                    if metrics:
                        ctx.setdefault('accum', {})[code] = metrics['score']
                if (need_features and sort == 'quant_buy' and 'quant_buy' not in feat
                        and all(b['open'] and b['high'] and b['low'] and b['volume'] for b in bars)):
                    votes = sc._quant_signals(bars)
                    if votes:
                        feat = dict(feat, quant_buy=votes['buy'], quant_sell=votes['sell'])
                signals[k][code] = ' · '.join(hits) or '行情条件'
                if collect:
                    if sort in ('main_net_wan', 'change_pct'):
                        values[code] = q.net if sort == 'main_net_wan' else q.pct
                    else:
                        value = source._number(_stock(code,q,feat,ctx,[]).get(sort))
                        if value is not None:
                            values[code] = value
                        else:
                            counts['unranked'] += 1
                if screen:
                    if code not in stocks:
                        stocks[code] = _stock(code,q,feat,ctx,[])
                    row = stocks[code]
                    row['legs'].append(k)
                    row['hits'].extend(h for h in hits if h not in row['hits'])
        if book:
            book.advance(quotes, signals, index.get(day))
        if collect:
            closes = [index.get(d) for d in days[max(0, i-20):i+1]]
            frames.append(_frame(day,index.get(day),ctx,quotes,history,signals,values,conditions,valid,closes,tracked))
    notes = []
    if end < spec['end']:
        notes.append(f'最近可用资金日为 {end}，计算已截至该日')
    if not universe:
        raise ValueError(f'{visible[0]} 至 {visible[-1]} 缺少可核对的全市场资金或连续 21 日收盘记录，请补齐历史')
    if gaps:
        notes.append(f'{len(gaps)} 天缺少有效样本，未生成信号。缺口首日 {gaps[0]}')
    if counts['unranked']:
        notes.append(f"{counts['unranked']:,} 次命中缺少排序值，资金账户不对缺排序值的股票排单")
    if not screen and (dt.date.fromisoformat(visible[0])-dt.date.fromisoformat(start)).days > 7:
        notes.append('交易日历未覆盖完整起始区间')
    for key, label, used in [('hot','热点快照',any(c.get('sector','').startswith('hot') for c in conditions)),
                             ('peers','行业排名',any(c.get('sector')=='peers' for c in conditions)),
                             ('radar','盘口异动',any(c.get('radar') for c in conditions)),
                             ('scores','机会评分',any(c.get('opportunity') for c in conditions)),
                             ('bull','牛股挖掘',use_bull),
                             ('index','沪深300',not screen)]:
        if used and counts[key] < len(visible):
            notes.append(f'{label}可用 {counts[key]}/{len(visible)} 日，缺失日不回填')
    if counts['dragon']:
        notes.append(f"龙虎榜有 {counts['dragon']} 日缺少完整的上榜窗口，相关策略跳过该窗口")
    notes.append(f"{counts['incomplete']:,} 个股票日缺少有效历史，另有 {counts['missing']:,} 次条件缺数据")
    for leg, n in zip(legs, missing):
        if n:
            notes.append(f"{leg['name']} 有 {n:,} 次因条件数据不足跳过")
    if screen:
        key = spec.get('sort','main_net_wan')
        if stocks and not any(row.get(key) is not None for row in stocks.values()):
            notes.append('所选排序字段没有有效值，已按股票代码排列')
        def order(row):
            value = source._number(row.get(key))
            return (value is None, -(value or 0), row['code'])
        extra = {}
        if frames:
            frame = frames[-1]
            extra['regime'] = frame['regime']
            if spec.get('follow'):
                extra['frame'] = frame
            for code, row in stocks.items():
                q = frame['quotes'][code]
                row.update(industry=q.industry, theme=q.theme, returns=list(q.returns), atr=q.atr)
        return dict(**extra, stocks=sorted(stocks.values(),key=order), base_count=counts['base'],
                    total_matched=len(stocks), returned=len(stocks), notes=notes, updated_at=visible[-1],
                    applied=['bull'] if use_bull else [], disclaimer='收盘信号 · 组合历史胜率仅描述同条件已平仓交易')
    progress(98,'合并子策略并核算净值')
    if counts['index'] < len(visible) and not book.index[0]:
        notes.append('区间首日缺少沪深300收盘价，未绘制基准')
    notes.append('按交易日匹配主力资金，历史数据的实际发布时间可能无法还原。')
    report = book.report()
    if realistic:
        from webui.services.portfolio_research import evaluate
        report = evaluate(frames, spec, report, notes, progress, check)
    return dict(**report, days=len(visible), universe=len(universe), coverage=dict(counts),
                gaps=gaps, notes=notes, start=visible[0], end=visible[-1])
