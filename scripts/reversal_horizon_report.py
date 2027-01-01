"""汇总持有期研究。主排名按累计账户收益，回撤记为负值。"""
from statistics import median

from scripts.backfill_reversal import load, store
from scripts.reversal_horizon_chart import render
from scripts.reversal_horizon_stats import analyze
from scripts.validate_reversal import _csv, _pct


def ranked(rows, metric='account_return'):
    return sorted(rows, key=lambda r: r[metric], reverse=True)


def rank(rows, row):
    return 1 + sum(r['account_return'] > row['account_return'] for r in rows)


def same(rows, name):
    return {r['period']: r for r in rows if r['name'] == name}


def compare(rows, name, window=60):
    """连续账户的分季表现和滚动胜出次数，包含第一天的零收益。"""
    group = same(rows, name)
    n = len(group[6]['dates'])
    if not 1 <= window <= n:
        raise ValueError('滚动窗口超出样本')
    curves = {k: [1.] + r['nav'] for k, r in group.items()}
    rolling = [{k: v[i]/v[i-window]-1 for k, v in curves.items()} for i in range(window, n+1)]
    quarters = [{k: r['quarterly'][i]['account_return'] for k, r in group.items()}
                for i in range(len(group[6]['quarterly']))]
    def beats(seq, *others):
        return sum(q[6] > max(q[j] for j in others) for q in seq)
    return dict(name=name, quarters=len(quarters), positive=sum(q[6] > 0 for q in quarters),
                first=beats(quarters, *[k for k in group if k != 6]), windows=len(rolling),
                both=beats(quarters, 5, 7), rolling_both=beats(rolling, 5, 7),
                pairs={k: (beats(quarters, k), beats(rolling, k)) for k in group if k != 6})


def write_csv(root, cases, details, stats):
    rows = cases[0]['rows']
    data = []
    header = '情景 收益排名 持有交易日 买卖时点 平仓数 盈利数 盈利胜率 累计收益率 最大回撤 平均仓位 峰值持仓数 费用元 期末持有数 期末权益元'
    for case in cases:
        for r in ranked(case['rows']):
            data.append([case['label'], rank(case['rows'], r), r['period'], r['name'], r['n'], r['wins'],
                         r['win_rate'], r['account_return'], r['max_dd'], r['capital_utilization'],
                         r['max_positions'], r['fees'], r['pending'], r['end_value']])
    _csv(root/'主回测36组.csv', header, data[:len(rows)])
    _csv(root/'全部情景.csv', header, data)
    segments, daily, trades = [], [], []
    for r, d in zip(rows, details, strict=True):
        key = [r['period'], r['name']]
        report = d['report']
        if (key != [d['period'], d['name']] or not d['checked']['passed']
                or r['nav'] != [p['nav'] for p in report['curve']]
                or r['dates'] != [p['day'] for p in report['curve']]):
            raise ValueError('主回测与情景数据不一致')
        for s in r['annual']+r['quarterly']:
            segments.append([*key, s.get('year') or s['quarter'], s['start'], s['end'], s['days'],
                             s['n'], s['wins'], s['win_rate'], s['account_return'], s['max_dd'],
                             s['start_value'], s['end_value']])
        due = dict(zip(r['dates'], r['dates'][r['period']:]))
        for p in report['curve']:
            daily.append([*key, p['day'], p['nav'], p['dd'], p['cash'], p['positions'], p['exposure']])
        for t in reversed(report['trades']):
            trades.append([*key, t['code'], t['name'], t['signal'], t['buy'], due[t['buy']], t['sell'],
                           t['delayed'], t['entry'], t['exit'], t['qty'], t['fees'], t['pnl'], t['net']])
    cols = '持有交易日 买卖时点 '
    _csv(root/'年度与季度.csv', cols+'区间 起始日 结束日 交易日数 平仓数 盈利数 盈利胜率 区间收益率 最大回撤 初始权益元 期末权益元', segments)
    _csv(root/'每日净值.csv', cols+'日期 净值 回撤 现金元 持仓数 仓位', daily)
    _csv(root/'逐笔平仓.csv', cols+'代码 名称 信号日 买入日 到期日 卖出日 延期天数 买价 卖价 股数 费用元 净盈亏元 净收益率', trades)
    pairs = []
    for item in stats['comparisons']:
        for size, ci in item['blocks'].items():
            pairs.append([item['name'], item['period'], size, item['mean']*1e4,
                          *(ci[k]*1e4 for k in ('low', 'high', 'sim_low', 'sim_high'))])
    _csv(root/'六日配对检验.csv', '买卖时点 对比天数 区块长度 6日减对照日均基点差 逐对95%下限 逐对95%上限 同时95%下限 同时95%上限', pairs)


def window_summary(root, windows, names):
    data, summaries = [], []
    for window in windows:
        rows = window['rows']
        for r in ranked(rows):
            data.append([r['dates'][0], r['dates'][-1], rank(rows, r), r['period'], r['name'],
                         r['wins'], r['n'], r['win_rate'], r['account_return'], r['max_dd']])
    _csv(root/'滚动一年.csv', '起始日 结束日 收益排名 持有交易日 买卖时点 盈利数 平仓数 盈利胜率 累计收益率 最大回撤', data)
    for name in names:
        groups = [same(w['rows'], name) for w in windows]
        ret = [g[6]['account_return'] for g in groups]
        ranks = [rank(w['rows'], g[6]) for w, g in zip(windows, groups, strict=True)]
        beats = [sum(v > g[n]['account_return'] for v, g in zip(ret, groups, strict=True)) for n in (5, 7, 10)]
        summaries.append(f"| {name} | {sum(v > 0 for v in ret)} | {_pct(min(ret), True)} | "
                         f"{_pct(median(ret), True)} | {_pct(max(ret), True)} | {beats[0]} / {beats[1]} / {beats[2]} | "
                         f"{ranks.count(1)} | {min(ranks)}–{max(ranks)} |")
    return summaries


def metrics(row):
    return ' / '.join([_pct(row['win_rate']), _pct(row['account_return'], True), _pct(row['max_dd'])])


def title(row):
    return f"{row['period']} 日{row['name']}"


def summary(cases, windows, window_table, stats):
    rows = cases[0]['rows']
    top, second = ranked(rows)[:2]
    safest, win = ranked(rows, 'max_dd')[0], ranked(rows, 'win_rate')[0]
    names = [r['name'] for r in rows[:4]]
    focus = same(rows, '开盘买·收盘卖')
    six = focus[6]
    ranks = [rank(w['rows'], same(w['rows'], six['name'])[6]) for w in windows]
    lines = [
        '# 强势反转 · 持有 2–10 日，最多 5 只', '',
        '2025-01-02 至 2026-12-31，485 个交易日。主对照固定 5 日波动风险预算，按扣费后累计收益排序。', '',
        f"- **累计收益最高**的组合为 {title(top)}，收益 {_pct(top['account_return'], True)}。"
        f"领先第二名 {title(second)} {(top['account_return']-second['account_return'])*100:.2f} 个百分点。",
        f"- **胜率最高**的组合为 {title(win)}，{win['wins']} 笔盈利，平仓 {win['n']} 笔，胜率 {_pct(win['win_rate'])}。",
        f"- **最大回撤最小**的组合为 {title(safest)}，回撤 {_pct(safest['max_dd'])}，收益 {_pct(safest['account_return'], True)}。",
        f"- **6 日开盘买、收盘卖**在 {len(windows)} 个滚动年度中有 {ranks.count(1)} 次收益第一，最差排名第 {max(ranks)}。"
        "起始月份、风险预算和行业划分都会影响排名。", '',
        '[交互图表](持有期对比.html) · [主回测 36 组](主回测36组.csv) · [全部情景](全部情景.csv) · [滚动一年](滚动一年.csv)', '',
        '## 全部 36 组', '',
        '每格依次为盈利胜率、累计收益率和最大回撤。末列是同一持有期四种时点的累计收益率中位数。', '',
        '| 持有期 | '+' | '.join(names)+' | 收益中位数 |', '|---:|---:|---:|---:|---:|---:|']
    for n in range(2, 11):
        group = [r for r in rows if r['period'] == n]
        lines.append(f"| {n} 日 | " + ' | '.join(map(metrics, group)) +
                     f" | {_pct(median(r['account_return'] for r in group), True)} |")
    lines += ['', '## 6 日在不同年份的表现', '',
              '每格为胜率、收益率和最大回撤。连续账户跨年保留持仓和待成交单，分年回撤从上年末净值重新计算。空仓账户从当年首个交易日收盘开始接收信号，每年重新投入 10 万元。两种方法的交易序列不同。', '',
              '| 6 日时点 | 2025 年 | 2026 年延续持仓 | 2026 年空仓起步 | 两年收益排名 |',
              '|---|---:|---:|---:|---:|']
    for name in names:
        r = same(rows, name)[6]
        reset = same(cases[2]['rows'], name)[6]
        lines.append(f"| {name} | {metrics(r['annual'][0])} | {metrics(r['annual'][1])} | "
                     f"{metrics(reset)} | {rank(rows, r)} / 36 |")
    first = ranked(cases[1]['rows'])[0]
    later = same(cases[2]['rows'], first['name'])[first['period']]
    lines += ['', f"只看 2025 年选择收益第一的 {title(first)}（{_pct(first['account_return'], True)}），"
              f"固定后在 2026 年从空仓重跑，收益 {_pct(later['account_return'], True)}，排名 {rank(cases[2]['rows'], later)} / 36。"
              '两年都曾用于策略比较，这项检查不能视为全新的样本外测试。', '',
              '## 按月换起点的 13 次年度回测', '',
              '从 2025 年 1 月至 2026 年 1 月，每月首个交易日空仓起步，连续运行 12 个自然月。每次均跑全部 36 组。次数列的分母为 13，窗口相互重叠。', '',
              '| 6 日时点 | 正收益次数 | 最低收益 | 中位收益 | 最高收益 | 胜过同一时点 5 / 7 / 10 日的次数 | 36 组第一次数 | 排名范围 |',
              '|---|---:|---:|---:|---:|---:|---:|---:|', *window_table, '',
              '## 6 日相对其他持有期的表现', '',
              '以下均固定买卖时点，使用连续账户。季度按自然季度计算，60 个交易日的滚动窗口逐日移动，共 426 个，彼此重叠。两列同时胜过均要求收益严格高于 5 日及 7 日。', '',
              '| 6 日时点 | 正收益季度 | 同时胜过的季度 | 9 个周期中第一的季度 | 同时胜过的滚动窗口 | 胜过 10 日的窗口 |',
              '|---|---:|---:|---:|---:|---:|']
    for name in names:
        s = compare(rows, name)
        lines.append(f"| {name} | {s['positive']} / 8 | {s['both']} / 8 | {s['first']} / 8 | "
                     f"{s['rolling_both']} / {s['windows']} | {s['pairs'][10][1]} / {s['windows']} |")
    lines += ['', '### 开盘买、收盘卖的季度收益', '',
              '| 季度 | 5 日 | 6 日 | 7 日 | 10 日 |', '|---|---:|---:|---:|---:|']
    for i, q in enumerate(six['quarterly']):
        returns = [_pct(focus[n]['quarterly'][i]['account_return'], True) for n in (5, 6, 7, 10)]
        lines.append(f"| {q['quarter']} | " + ' | '.join(returns) + ' |')
    lines += ['', '### 配对重采样', '',
              '按相同交易日计算 6 日减其他周期的日均对数收益差，单位为基点。两种块长各循环分块重采样 5,000 次，所有组合共用日期，保留空仓日。'
              '同时区间用 32 对比较中最大的标准化绝对误差校正。区间包含零表示样本不足以确认差异。', '',
              '| 开盘买、收盘卖 | 日均差 | 10 日块逐对 95% 区间 | 10 日块同时 95% 区间 | 20 日块同时 95% 区间 |',
              '|---|---:|---:|---:|---:|']
    for p in stats['comparisons']:
        if p['name'] != six['name']:
            continue
        intervals = []
        for block, prefix in [('10', ''), ('10', 'sim_'), ('20', 'sim_')]:
            b = p['blocks'][block]
            intervals.append(f"[{b[prefix+'low']*1e4:+.2f}, {b[prefix+'high']*1e4:+.2f}]")
        lines.append(f"| 6 日减 {p['period']} 日 | {p['mean']*1e4:+.2f} | " + ' | '.join(intervals) + ' |')
    lines += ['', '同时区间只校正本轮同买卖时点的 32 对比较，未覆盖此前选参或不同买卖时点之间的差异。', '',
              '## 保持 6 日开盘买、收盘卖，改变回测条件', '',
              '| 情景 | 6 日胜率 | 6 日收益 | 6 日回撤 | 排名 | 当期收益第一 | 第一名收益 |',
              '|---|---:|---:|---:|---:|---|---:|']
    for c in cases:
        best = ranked(c['rows'])[0]
        r = same(c['rows'], six['name'])[6]
        lines.append(f"| {c['label']} | {_pct(r['win_rate'])} | {_pct(r['account_return'], True)} | "
                     f"{_pct(r['max_dd'])} | {rank(c['rows'], r)} / 36 | {title(best)} | {_pct(best['account_return'], True)} |")
    lines += ['', '## 交易与数据说明', '',
              '- 强势反转信号在收盘确认。下一交易日为买入日 D，按所选开盘或收盘价成交，D+N 卖出，买入当天算第 0 日。按交易日历计数，各时点持有的盘中时长不同。',
              '- 每组初始 10 万元，按主力资金净流入降序排单。每日最多新开 5 只，同时最多持有 5 只。单股、行业和题材上限为 10%、25%、30%，保留现金 10%。按信号日收盘权益冻结单笔预算，保留市场风控，关闭主动止盈止损。实际仓位、换仓机会和交易名单可随周期变化。',
              '- 主对照沿用前次 5 日和 6 日研究的仓位算法，按 5 日波动估算每笔风险，预算为权益的 1%。另将估算天数改成实际持有期，检验项目默认仓位算法下的排名。未改动实盘或模拟账户。',
              '- 往返费率 0.20% 含卖出印花税 0.05%，单边最低佣金 5 元，另计单边滑点 0.05%。按 100 股整手模拟。涨停不买，跌停、停牌或缺价时顺延到可成交日同一时点卖出。开收盘价均为模拟成交价，未模拟排队及部分成交。',
              '- 胜率为扣费后盈利笔数除以已平仓笔数，按卖出日归属。累计收益含现金和期末持仓市值，末日不强平。回撤按每日收盘净值相对前期高点计算，未覆盖盘中低点。',
              '- 485 日中有 367 日使用历史申万二级成分重建行业，207 日因缺原板块成分用同日其他概念补位。严格价格核对后有 99 日有效股票不足 4,000 只。低覆盖情景仅暂停当日新信号。涨跌额复核情景按另一种行情与资金匹配口径重建候选池。',
              '- 已核对信号日、成交价、延期、持仓上限、逐日现金和净值，主对照 5 日及 6 日共 8 组与前次逐笔、逐日及汇总结果一致。历史排名存在选参偏差，无法保证未来收益。', '',
              '[年度与季度](年度与季度.csv) · [配对区间](六日配对检验.csv) · [逐笔平仓](逐笔平仓.csv) · [每日净值](每日净值.csv) · [数据覆盖](../每日数据覆盖.csv)', '',
              'CSV 收益、胜率、回撤与仓位使用小数。复现命令为 `python -B -m scripts.reversal_horizon`，只重建报告可加 `--report-only`。']
    return '\n'.join(lines)+'\n'


def export(root):
    cases = load(root/'cases.json.gz')
    details = load(root/'main.json.gz')['details']
    windows = load(root/'windows.json.gz')
    if len(windows) != 13 or windows[0] != cases[1] or windows[-1] != cases[2]:
        raise ValueError('滚动年度与分年结果不一致')
    rows = cases[0]['rows']
    stats = analyze(rows)
    store(root/'stats.json.gz', stats)
    write_csv(root, cases, details, stats)
    window_table = window_summary(root, windows, [r['name'] for r in rows[:4]])
    render(root, cases+windows[1:-1])
    (root/'强势反转持有期复核.md').write_text(summary(cases, windows, window_table, stats), encoding='utf8')
