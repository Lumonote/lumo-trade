"""输出连续账户、分年重开和滚动起点的双方案对照。"""
from statistics import median, stdev

import numpy as np

from scripts.backfill_reversal import load
from scripts.reversal_horizon_stats import _bootstrap
from scripts.reversal_oos_chart import render
from scripts.validate_reversal import CAPITAL, LEG, RULES, _csv, _pct


def stability(case):
    """先比较亏损年份、最差年度和最大回撤，再比较按月平移起点后的表现。"""
    stats = []
    for i, row in enumerate(case['rows']):
        annual = row['checked']['annual']
        years = [y['account_return'] for y in annual]
        resets = [pair[i]['checked']['total']['account_return'] for pair in case['years'].values()]
        windows = [window['rows'][i] for window in case['windows']]
        returns = [w['account_return'] for w in windows]
        stats.append(dict(name=row['name'], positive=sum(x > 0 for x in years), worst=min(years),
                          worst_year=annual[years.index(min(years))]['year'], year_std=stdev(years),
                          annual_median=median(years), reset_positive=sum(x > 0 for x in resets),
                          reset_worst=min(resets), rolling_positive=sum(x > 0 for x in returns),
                          rolling_worst=min(returns), rolling_median=median(returns),
                          rolling_dd=median(w['max_dd'] for w in windows),
                          rolling_first=sum(w['rows'][i]['account_return'] > w['rows'][1-i]['account_return']
                                            for w in case['windows'])))
    return stats


def paired(rows):
    """冻结的两策略用同一组连续交易日区块，计入空仓日。单位为基点/日。"""
    left, right = (r['report']['curve'] for r in rows)
    if [p['day'] for p in left] != [p['day'] for p in right]:
        raise ValueError('配对净值日期不一致')
    log_ratio = np.log([a['nav']/b['nav'] for a, b in zip(left, right, strict=True)])
    delta = np.diff(log_ratio, prepend=0.)[:, None]*10000
    mean = float(delta.mean())
    out = []
    rng = np.random.default_rng(42)
    for length in (10, 20, 60):
        _, lo, hi, _ = _bootstrap(delta, length, 5000, rng)
        out.append([length, mean, mean+float(lo[0]), mean+float(hi[0])])
    return out


def metrics(s):
    return [s[k] for k in ('wins', 'n', 'win_rate', 'account_return', 'max_dd')]


def fmt(s):
    return f"{_pct(s['win_rate'])} / {_pct(s['account_return'], True)} / {_pct(s['max_dd'])}"


def annual_table(rows):
    text = ['| 年度 | 6 日盈利 / 平仓 | 6 日胜率 / 收益 / 最大回撤 | 10 日盈利 / 平仓 | 10 日胜率 / 收益 / 最大回撤 |',
            '|---|---:|---:|---:|---:|']
    for a, b in zip(*(r['checked']['annual'] for r in rows), strict=True):
        text.append(f"| {a['start']} 至 {a['end']} | {a['wins']} / {a['n']} | {fmt(a)} | "
                    f"{b['wins']} / {b['n']} | {fmt(b)} |")
    return text


def write_tables(root, cases):
    annual, totals, trades, daily = [], [], [], []
    for case in cases:
        for r in case['rows']:
            key = [case['label'], r['name']]
            chk = r['checked']
            total = chk['total']
            totals.append([*key, chk['start'], chk['end'], chk['days'], *metrics(total),
                           total['capital_utilization'], total['fees'], total['pending'], total['end_value']])
            for y in chk['annual']:
                annual.append([*key,'连续', y['start'],y['end'], *metrics(y), y['start_value'],y['end_value']])
            curve = r['report']['curve']
            due = {p['day']: q['day'] for p, q in zip(curve, curve[r['period']:])}
            daily.extend([*key, p['day'], p['nav'], p['dd'], p['cash'], p['positions'], p['exposure']]
                         for p in curve)
            for t in reversed(r['report']['trades']):
                trades.append([*key, t['code'], t['name'], t['signal'], t['buy'], due[t['buy']], t['sell'],
                               t['delayed'], t['qty'], t['entry'], t['exit'], t['fees'], t['pnl'], t['net']])
        for pair in case['years'].values():
            for r in pair:
                chk = r['checked']
                s = chk['total']
                annual.append([case['label'], r['name'], '年初空仓', chk['start'], chk['end'],
                               *metrics(s), s['start_value'], s['end_value']])
    fields = '盈利笔数 平仓笔数 盈利胜率 账户收益率 最大回撤'
    _csv(root/'年度对比.csv', f'情景 方案 账户 起始日 截止日 {fields} 初始权益元 期末权益元', annual)
    _csv(root/'区间及敏感性.csv', f'情景 方案 起始日 截止日 交易日数 {fields} 平均仓位 费用元 未平仓数 期末权益元', totals)
    _csv(root/'每日净值.csv', '情景 方案 日期 收盘净值 收盘回撤 现金元 持仓数 仓位', daily)
    _csv(root/'逐笔平仓.csv', '情景 方案 代码 名称 信号 买入 计划到期 卖出 延期天数 股数 买价 卖价 费用元 净盈亏元 净收益率', trades)
    _csv(root/'滚动一年.csv', f'起始日 截止日 方案 {fields}',
         [[w['start'],w['end'],r['name'],*metrics(r)] for w in cases[0]['windows'] for r in w['rows']])
    cover = []
    for source in ('moneyflow', 'moneyflow_dc'):
        for d in load(root/source/'manifest.json.gz')['days']:
            cover.append([source, *(d[k] for k in ('day','market','funds','matched','equal_close','st',
                                                   'limits','valid','sw','signals'))])
    _csv(root/'数据覆盖.csv', '资金来源 日期 日线个数 资金个数 同日交集 价格一致 ST名单数 有涨跌停价 连续有效数 同行排名数 信号数', cover)


def overlap(root):
    """固定日期与题材口径，只比较同一只股票在同一天是否入选。"""
    summary = []
    for day in load(root/'moneyflow_dc/manifest.json.gz')['days']:
        name = day['day'].replace('-', '')+'.json.gz'
        if not day['used']:
            continue
        proxy, dc = (load(root/key/'frames'/name)['signals'][0] for key in ('moneyflow','moneyflow_dc'))
        union = proxy.keys() | dc.keys()
        both = proxy.keys() & dc.keys()
        summary.append([day['day'], len(proxy), len(dc), len(both), len(union)])
    _csv(root/'同日信号对照.csv', '日期 资金分项信号数 东财信号数 交集数 并集数', summary)
    return len(summary), sum(r[3] for r in summary), sum(r[4] for r in summary)


def markdown(cases, stats, intervals, match):
    main, dc = cases[0], cases[4]
    lines = ['# 强势反转双方案历史留出检验', '',
             '两组均在信号次日收盘买入。买入日为 D，分别在 D+6 开盘或 D+10 收盘卖出。最多同时持有 5 只。'
             '2025–2026 年已经用于选择这两组参数，单列为基准。2020–2024 年是向历史回看的留出期，未参与上轮选参。', '',
             '**数据限制**　五年长段和东财短段的资金来源不同。东财资金覆盖期内只有 8 天有足够的同日热点成分，'
             '没有完全复刻上轮数据条件的完整留出年。下列结果用于检验参数对不同历史阶段和数据处理方式的敏感性。', '',
             '[双方案交互图](双方案年度对比.html) · [年度明细](年度对比.csv) · [滚动一年](滚动一年.csv) · [各情景汇总](区间及敏感性.csv)', '',
             '## 五年统一资金口径', '', main['note'], '',
             '| 方案 | 盈利 / 平仓 | 胜率 | 五年累计收益 | 最大回撤 | 平均仓位 | 总费用 | 期末权益 |',
             '|---|---:|---:|---:|---:|---:|---:|---:|']
    for r in main['rows']:
        s = r['checked']['total']
        lines.append(f"| {r['name']} | {s['wins']} / {s['n']} | {_pct(s['win_rate'])} | "
                     f"{_pct(s['account_return'],True)} | {_pct(s['max_dd'])} | {_pct(s['capital_utilization'])} | "
                     f"{s['fees']:,.2f} | {s['end_value']:,.2f} |")
    lines += ['', '### 连续账户逐年比较', '', '跨年保留仓位与在途订单，年初从上年末权益开始计算收益和回撤。'
              '平仓盈亏按卖出日归属。五年回撤使用整个区间的高点，可能大于任何一个年度的回撤。', '',
              *annual_table(main['rows']), '', '### 每年空仓重开', '',
              '年初以 10 万元空仓起步，年末持仓按收盘市值计入权益，次年不沿用持仓。此表不能直接连乘为连续账户收益。', '',
              '| 年份 | 6 日胜率 / 收益 / 最大回撤 | 10 日胜率 / 收益 / 最大回撤 |','|---|---:|---:|']
    for year, pair in main['years'].items():
        lines.append(f"| {year} | " + ' | '.join(fmt(r['checked']['total']) for r in pair)+' |')
    lines += ['', '### 收益稳定性', '',
              '按月移动起点，各投入 10 万元并运行完整 12 个月，共 49 个窗口。窗口相互重叠，不能当作 49 次独立试验。'
              '年度标准差按五个自然年的连续账户收益计算。', '',
              '| 方案 | 正收益年 | 最差年份 | 年收益标准差 | 滚动盈利次数 | 滚动领先次数 | 滚动最差收益 | 滚动中位收益 | 滚动回撤中位数 |',
              '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for s in stats:
        lines.append(f"| {s['name']} | {s['positive']}/5 | {s['worst_year']} 年 {_pct(s['worst'],True)} | "
                     f"{_pct(s['year_std'])} | {s['rolling_positive']}/49 | {s['rolling_first']}/49 | "
                     f"{_pct(s['rolling_worst'],True)} | {_pct(s['rolling_median'],True)} | {_pct(s['rolling_dd'])} |")
    lines += ['', '### 两组收益差有多大', '',
              '按相同交易日计算 6 日减 10 日的日均对数收益差，单位为基点。配对循环分块重采样 5,000 次，保留空仓日。'
              '95% 区间跨零时，该样本不足以确认收益差异。此检验不覆盖数据源偏差或此前的参数筛选。', '',
              '| 区块交易日数 | 日均差 | 95% 区间 |','|---:|---:|---:|']
    for block, avg, lo, hi in intervals:
        lines.append(f'| {block} | {avg:+.2f} | [{lo:+.2f}, {hi:+.2f}] |')
    days, both, union = match
    lines += ['', '## 东财原资金短段', '', dc['note'], '', *annual_table(dc['rows']), '',
              f"在有两套资金数据的 {days} 个交易日，按信号日和股票去重后共有 {union:,} 个候选，"
              f"其中 {both:,} 个同时入选，占 {_pct(both/union)}。"
              "资金流同时影响同行净流入和候选顺序。同一套策略在两个数据源下的成交标的可能不同。"
              "[查看每日交集](同日信号对照.csv)", '',
              '## 各情景独立账户', '', '每行两个账户使用相同日历与信号，彼此独立。不同区间的收益不能直接相加。', '',
              '| 情景 | 6 日胜率 / 收益 / 最大回撤 | 10 日胜率 / 收益 / 最大回撤 |','|---|---:|---:|']
    for c in cases:
        lines.append(f"| {c['label']} | " + ' | '.join(fmt(r['checked']['total']) for r in c['rows'])+' |')
    lines += ['', '## 复核说明', '',
              '- 冻结上轮强势反转条件、最多 5 只、5 日波动预算、1% 单笔风险预算。行业上限 25%，题材上限 30%，单股上限 10%，保留 10% 现金。'
              '同题材或未分类持仓共用限额。取消题材限额的对照将该项提高至 100%。',
              '- 按 100 股整手交易，默认往返费率 0.20% 含卖出印花税 0.05%，单边最低佣金 5 元，另计单边 0.05% 滑点。'
              '所有年份采用同一费用假设，未还原历年实际费率。涨停跳过买入，缺价、停牌或跌停顺延卖出，未模拟排队或部分成交。',
              '- 盈利胜率为扣费后盈利笔数除以已平仓笔数。累计收益含未卖出持仓按最后可用收盘价估值。回撤基于收盘净值，不覆盖盘中跌幅。',
              '- 沪深 300 日历同交易所开市日核对，另取 43 日行情预热。使用当日涨跌停价，缺失时沿用引擎估算。'
              '代理资金按大单和特大单买卖差计算，使用同期风险警示与生效名称记录。同行排名使用申万历史二级成分，冲突标签排除。'
              '历史成分可能存在事后订正，不等同当时实时归档。',
              '- 强势反转的选股条件使用同行排名，热点名单用于题材仓位分配。未使用当前板块成员回填早期记录。东财短段仅在末尾 8 日按原有补位规则使用同日热点。',
              '- 前次两份账户的逐笔成交、净值和汇总已校验。各研究账户复核买入信号、成交价格、延期、现金、持仓数、分年与全程权益。',
              '- [东财个股资金](https://tushare.pro/document/2?doc_id=349)自 2023-09-11 起提供。更早时段使用[个股资金分项](https://tushare.pro/document/2?doc_id=170)，两种数据的成交分类和覆盖范围可能不同。', '',
              '[数据覆盖](数据覆盖.csv) · [每日净值](每日净值.csv) · [逐笔平仓](逐笔平仓.csv) · [配对区间](配对区间.csv)', '',
              'CSV 中百分比为小数，金额为元。历史模拟无法证明未来表现。']
    return '\n'.join(lines)+'\n'


def export(root):
    cases = []
    for key in ('proxy','eastmoney','baseline'):
        run = load(root/(key+'.json.gz'))
        if (run['leg'] != LEG or run['rules'] != dict(RULES,max_positions=5) or run['capital'] != CAPITAL
                or run['risk_period'] != 5 or run['fee'] != .2):
            raise ValueError('研究参数不一致')
        cases.extend(run['cases'])
    stats = stability(cases[0])
    intervals = paired(cases[0]['rows'])
    write_tables(root, cases)
    _csv(root/'配对区间.csv', '分块交易日 6日减10日日均基点差 95%下限 95%上限', intervals)
    render(root, cases)
    (root/'双方案历史留出复核.md').write_text(markdown(cases, stats, intervals, overlap(root)), encoding='utf8')
