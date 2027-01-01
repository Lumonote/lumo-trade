"""逐日滚动收益、期内资金承接与锁参审计。"""
from collections import defaultdict
from math import fsum, isclose, prod
from statistics import median, quantiles

from analysis.reversal_compound import FACTORS, neighbors, quarter, quarter_returns, rolling, trace
from scripts.cycle_report import pct, table
from scripts.reversal_compound import parse
from scripts.reversal_compound_chart import render
from scripts.validate_reversal import CAPITAL, _csv


ACCOUNTS = {'carry':'2023起逐季滚动', 'continuous':'2023起固定参数', 'forward':'2024起逐季验证', 'test':'2026独立验证'}
LABELS = {'base':'原方案','opt':'优化方案'}
LENGTHS = (20,60,120,242)


def series(ledger):
    """日终净值包含持仓市值和现金。每个观察日只向过去取值。"""
    curve = ledger['curve']
    windows = [rolling(curve,n) for n in LENGTHS]
    previous = peak = 1.
    daily = []
    for i,d in enumerate(curve):
        nav = d['nav']
        peak = max(peak,nav)
        if not isclose(d['dd'],nav/peak-1,abs_tol=1e-10):
            raise ValueError('净值高点未连续承接')
        daily.append([d['day'],previous*CAPITAL,nav*CAPITAL,d['cash'],d['positions'],d['exposure'],
                      nav/previous-1,nav,nav-1,d['dd'],*[v[i] for v in windows]])
        previous = nav
    if not isclose(prod(1+r['account_return'] for r in ledger['annual']),previous,abs_tol=1e-10):
        raise ValueError('年度复合与账户最终净值不一致')
    return daily


def concentration(report):
    trades = report['trades']
    best = sorted((t['pnl'] for t in trades if t['pnl']>0),reverse=True)
    total = fsum(best)
    return fsum(best[:5])/total if total else None, report['summary']['end_value']-CAPITAL-fsum(best[:5])


def window_stats(report, n):
    values = [v for v in rolling(report['curve'],n) if v is not None]
    if not values:
        return 0,None,None,None,None
    return len(values),sum(r>0 for r in values)/len(values),median(values),min(values),max(values)


def monthly(ledger):
    values = {}
    for point in ledger['curve']:
        values[point['day'][:7]] = point['nav']
    start = 1.
    for month,end in values.items():
        yield month,start*CAPITAL,end*CAPITAL,end/start-1,end-1
        start = end


def write_files(root,data,lock):
    days,months,annual,sales,windows = [],[],[],[],[]
    for section,label in ACCOUNTS.items():
        for k,name in LABELS.items():
            prefix = [label,name]
            r = data[section][k]
            days.extend(prefix+row for row in series(r))
            months.extend(prefix+list(row) for row in monthly(r))
            for a in r['annual']:
                annual.append(prefix+[a[key] for key in ('year','start_value','end_value','n','wins','win_rate',
                                'account_return','max_dd','capital_utilization','realized_pnl','unrealized_change')])
            for n in LENGTHS:
                windows.append(prefix+[n,*window_stats(r,n)])
            for t in sorted(r['trades'],key=lambda t:t['sell']):
                sales.append(prefix+[t[key] for key in ('signal','code','buy','entry','qty','sell','exit',
                              'delayed','basis','fees','pnl','net','industry','evidence')])
    _csv(root/'每日滚动收益.csv','账户 版本 日期 上日权益元 当日权益元 现金元 持股数 仓位 当日收益 净值 累计收益 回撤 近20日 近60日 近120日 近242日',days)
    _csv(root/'逐月复利.csv','账户 版本 月份 期初权益元 期末权益元 月收益率 累计收益率',months)
    _csv(root/'年度资金承接.csv','账户 版本 年度 期初权益元 期末权益元 平仓数 盈利数 胜率 年度收益率 年内最大回撤 平均仓位 已实现净损益元 浮盈变动元',annual)
    _csv(root/'滚动窗口.csv','账户 版本 交易日窗口 样本个数 正收益占比 中位数 最弱 最强',windows)
    _csv(root/'随机排序对照.csv','随机种子 平仓数 胜率 复合收益率 最大回撤 平均仓位 期末权益元',
         ([s[k] for k in ('seed','n','win_rate','account_return','max_dd','capital_utilization','end_value')]
          for s in data['controls']['random']))
    _csv(root/'逐笔成交.csv','账户 版本 信号日 代码 买入日 买价 股数 卖出日 卖价 延期天数 含费成本元 费用元 净损益元 单笔收益率 行业 信号依据',sales)
    _csv(root/'行情覆盖.csv','交易日 日线股票数 匹配资金数 有效截面数 风险标记数 反转信号数',
         ([f[k] for k in ('day','market','matched','universe','st','signals')] for f in data['coverage']))
    cols = '持有期 观察期 '+' '.join(FACTORS)
    trials = sorted(lock['trials'],key=lambda t:-t['stats']['score'])
    _csv(root/'开发期参数对照.csv',cols+' 选中 通过门槛 平仓数 平均仓位 开发期收益 最大回撤 正收益季度 跑赢季度 最差季度 近邻数 近邻收益中位数 原分 稳定分',
         ([c.period,c.window,*c.weights,c==parse(data['opt'])]+[t['stats'][k] for k in
           ('eligible','n','exposure','ret','dd','positive','beats','worst','neighbors','neighbor_return','raw','score')]
          for t in trials for c in [parse(t['config'])]))
    _csv(root/'滚动选参.csv','训练截至 生效期 '+cols+' 合格数 训练净收益 最大回撤 稳定分',
         ([s['train_end'],s['effective'] if s['quarters']<12 else '2026全年',
           c.period,c.window,*c.weights,s['eligible'],s['metrics']['ret'],s['metrics']['dd'],s['metrics']['score']]
          for s in lock['schedule'] for c in [parse(s['config'])]))


def index_stats(data):
    series = data['continuous']['base']['curve']
    previous = data['index_start']
    by_year, matched = {},dict.fromkeys(LABELS,1.)
    exposures = {k:{d['day']:d['exposure'] for d in data['test'][k]['curve']} for k in LABELS}
    prior_day = None
    for d in series:
        year = d['day'][:4]
        start = by_year.setdefault(year,[previous,None])
        price = d['index_close']
        start[1] = price
        if year=='2026':
            for key in LABELS:
                weight = exposures[key].get(prior_day,0.)
                matched[key] *= 1+weight*(price/previous-1)
        previous = price
        prior_day = d['day']
    return {year:end/start-1 for year,(start,end) in by_year.items()}, {k:v-1 for k,v in matched.items()}


def account_row(name,r):
    s = r['summary']
    return [name,s['n'],pct(s['win_rate']),pct(s['account_return'],True),pct(s['max_dd']),
            pct(s['capital_utilization']),f"{s['end_value']-CAPITAL:+,.2f}",f"{s['end_value']:,.2f}"]


def main_report(root,data,lock):
    base,opt = parse(data['base']),parse(data['opt'])
    index,matched = index_stats(data)
    last = lock['schedule'][-1]
    tests,full = data['test'],data['continuous']
    before,after = [tests[k]['summary'] for k in LABELS]
    prior,rolling_plan = [data['carry'][k]['summary'] for k in LABELS]
    lines = ['# 反转重排 · 账户滚动复利','',
             '原策略和优化策略各用 100,000 元。收益按逐日现金加持仓市值计算。平仓回款可以继续投入，跨年不清仓，'
             '不向账户补钱。每日日终收益连乘与最后权益除以初始本金一致。','',
             f"**四年滚动结果**　原方案期末 {prior['end_value']:,.2f} 元，"
             f"逐季换参后 {rolling_plan['end_value']:,.2f} 元，差额 {rolling_plan['end_value']-prior['end_value']:+,.2f} 元。"
             f"累计收益从 {pct(prior['account_return'],True)} 变为 {pct(rolling_plan['account_return'],True)}。",'',
             f"**2026 年独立检验**　优化账户期末 {after['end_value']:,.2f} 元，"
             f"相对原方案差额 {after['end_value']-before['end_value']:+,.2f} 元。"
             f"原方案收益 {pct(before['account_return'],True)}，优化后 {pct(after['account_return'],True)}。",'',
             '[交互复利曲线](滚动复利对比.html) · [每日滚动收益](每日滚动收益.csv) · [逐月复利](逐月复利.csv) · [年度资金承接](年度资金承接.csv)','',
             '## 年末锁定配置','',
             '2022 年仅用于预热。2023–2025 年滚动选取因子权重、实际持有期和观察周期。'
             '选参脚本只读取截至 2025 年的年度输入。无合格改进时保留原方案。'
             '2026 年沿用年末选择，不按测试结果更新。此前项目已研究过 2026 年行情，这属于时间隔离的历史复演，仍缺新的前瞻样本。']
    if (after['account_return']<before['account_return'] and after['max_dd']<before['max_dd']
            and rolling_plan['account_return']<prior['account_return']):
        lines[6:6] = ['**结论**　滚动选参未跑赢原方案，独立检验中收益下降且回撤扩大。'
                      '没有足够依据替换原方案。下文的单项对照用于解释差异，不据此重选。','']
    table(lines,'方案 持有交易日 观察交易日 '+' '.join(FACTORS),
          ([name,c.period,c.window,*[str(v)+'%' for v in c.weights]]
           for name,c in [('原方案',base),('锁定方案',opt)]))
    lines.extend([f"共比较 {len(lock['trials'])} 组，开发期有 {last['eligible']} 组满足样本、收益与季度表现门槛。"
                  +('没有候选在稳健评分上通过比较，保留原方案。' if opt==base else '锁定候选中稳定分最高且超过原方案的一组。'),'',
                  '## 2026 年独立账户','',
                  '年初分别用相同本金空仓起步，观察账户延续此前历史，实际账户不带入开发期的头寸和挂单。'
                  '日终估值含未平仓损益。胜率按扣费后盈利的平仓笔数占比计算，— 表示没有平仓。'])
    heading = '方案 平仓数 胜率 复合收益率 最大回撤 平均仓位 净损益(元) 期末权益(元)'
    table(lines,heading,(account_row(name,tests[k]) for k,name in LABELS.items()))
    lines.extend([f"当年沪深 300 价格指数变动 {pct(index['2026'],True)}。按账户前一天实际收盘仓位同步持有指数、其余现金零收益，"
                  f"原方案与优化方案对应的参考收益分别为 {pct(matched['base'],True)} 和 {pct(matched['opt'],True)}。"
                  '指数参照不计费用及股息，不能完全匹配持股风格。','',
                  '## 逐季滚动选参的连续账户','',
                  '2023 年以原方案起步，2024 和 2025 年每季用此前数据更新，2026 年全年使用 2025 年末选出的参数。'
                  '账户沿用上个交易日的现金、持仓和在途买单，已买入的股票沿用买入时确定的到期日。'])
    table(lines,heading,(account_row(name,data['carry'][k]) for k,name in LABELS.items()))
    by_year(lines,data['carry'],index)
    carry_windows(lines,data)
    lines.extend(['## 年末固定参数的历史回放','',
                  '以下是同一组锁定参数从 2023 年初开始的连续回放。2023–2025 年参与了最终参数筛选，'
                  '这三年的回放含事后选择。2026 年沿用 2025 年末权益、存量持仓和未成交订单，'
                  '因此与独立验证的期初本金、成交路径和收益可能不同。'])
    table(lines,heading,(account_row(name,full[k]) for k,name in LABELS.items()))
    by_year(lines,full,index)
    lines.extend(['## 开发期内的逐季验证','',
                  '从 2024 年首季起，用截至前一季度的净值、回撤和已平仓记录选下一季。'
                  '前一季已经下达的买单及已有持仓保持原期限，现金和权益不断开。'
                  '该路径展示当时可按规则做出的决策，与事后用最终参数回放整个开发期分列。'])
    table(lines,heading,(account_row(name,data['forward'][k]) for k,name in LABELS.items()))
    table(lines,'训练截至 应用区间 持有期/观察期/因子权重 合格数',
          ([s['train_end'],s['effective'] if s['quarters']<12 else '2026全年',parse(s['config']).label(),
            s['eligible']] for s in lock['schedule']))
    quarterly(lines,data,lock)
    attribution(lines,data)
    detail(lines,data,lock,opt)
    (root/'反转重排滚动复核.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def by_year(lines,pair,index):
    table(lines,'年 方案 年初权益(元) 年末权益(元) 平仓数 胜率 年度复合收益 年内回撤 沪深300',
          ([a['year'],name,f"{a['start_value']:,.2f}",f"{a['end_value']:,.2f}",a['n'],pct(a['win_rate']),
            pct(a['account_return'],True),pct(a['max_dd']),pct(index[a['year']],True)]
           for i in range(4) for k,name in LABELS.items() for a in [pair[k]['annual'][i]]))


def carry_windows(lines,data):
    levels = [d['index_close'] for d in data['continuous']['base']['curve']]
    lines.extend([f"本地沪深 300 价格序列四年累计 {pct(levels[-1]/data['index_start']-1,True)}。"
                  '仓位同步参照按上一交易日收盘仓位持有指数，未使用的资金按现金计。'
                  '指数参照未计费。各窗口按每个交易日向前滚动，盈利占比的分母含零收益窗口。'])
    rows = []
    for k,name in LABELS.items():
        ledger = data['carry'][k]
        curve = ledger['curve']
        ref = prod(1+d['exposure']*(b/a-1) for d,a,b in zip(curve[:-1],levels[:-1],levels[1:],strict=True))
        rows.append([name,len(curve),sum(d['positions']==0 for d in curve),pct(ref-1,True),
                     *[pct(window_stats(ledger,n)[1]) for n in LENGTHS]])
    table(lines,'方案 交易日 收盘空仓日 仓位同步参照 20日盈利占比 60日盈利占比 120日盈利占比 242日盈利占比',rows)


def quarterly(lines,data,lock):
    carry = data['carry']['opt']
    history = trace(carry)
    returns = [quarter_returns(trace(r)) for r in
               (data['carry']['base'],carry,data['continuous']['opt'])]
    final = lock['schedule'][-1]['metrics']
    lines.extend(['## 选参前后各季度的实际差异','',
                  f"截至 2025 年底，滚动选参账户累计 {pct(history[11]['nav']-1,True)}。"
                  f"用年末参数覆盖过去三年得到 {pct(final['ret'],True)}，其 {final['neighbors']} 个近邻的"
                  f"累计收益中位数为 {pct(final['neighbor_return'],True)}。"
                  '后两列收益差异包括选参时点、账户规模和跨季持仓带来的影响。'])
    table(lines,'季度 逐季账户平仓 逐季平均仓位 逐季期末权益元 原方案季度收益 逐季季度收益 固定参数季度收益',
          ([quarter(row['end']),row['n'],pct(row['exposure']/row['days']),f"{row['nav']*CAPITAL:,.2f}",
            *[pct(values[i],True) for values in returns]] for i,row in enumerate(history)))


def attribution(lines,data):
    controls = data['controls']
    locked = data['test']['opt']['summary']
    values = [row['account_return'] for row in controls['random']]
    thresholds = quantiles(values,n=20,method='inclusive')
    beats = sum(v<locked['account_return'] for v in values)
    lines.extend(['## 2026 年重排、持有期和观察期各有什么作用','',
                  '从锁定方案出发，每次只改一项。持有期变化时，观察账户也使用相同的新持有期。'
                  '取消观察仍保留交易和组合风控。以下对照都从 10 万元独立起步，均不参与选参。'])
    rows = [('锁定方案',locked),('恢复等权',controls['equal']),('恢复10日持有',controls['original_period']),
            ('恢复120日观察',controls['original_window']),('取消观察',controls['no_window'])]
    table(lines,'对照 平仓数 胜率 复合收益 最大回撤 平均仓位 期末权益元',
          ([name,r['n'],pct(r['win_rate']),pct(r['account_return'],True),pct(r['max_dd']),
            pct(r['capital_utilization']),f"{r['end_value']:,.2f}"] for name,r in rows))
    lines.extend([f"保留锁定方案每日的候选集合、持有期、观察开关、仓位约束和成本，只随机打乱候选顺序。"
                  f"[{len(values)} 次随机排序](随机排序对照.csv)的收益中位数为 {pct(median(values),True)}，"
                  f"第 5 和第 95 百分位为 {pct(thresholds[0],True)} 和 {pct(thresholds[-1],True)}。"
                  f"锁定收益严格超过 {beats} 次，占 {pct(beats/len(values))}。"
                  '这些账户共用一段行情，只检验排序在该年度的作用。',''])


def detail(lines,data,lock,opt):
    lines.extend(['## 滚动窗口与成本检验','',
                  '以下取 2026 年独立账户。以每天收盘权益除以 N 个交易日前的收盘权益再减一。'
                  '首个窗口以初始资金为起点，空仓日照常计入。相邻窗口共用部分交易日。'])
    table(lines,'方案 交易日窗口 窗口数 盈利窗口占比 中位数 最低 最高',
          ([name,n,values[0],pct(values[1]),*[pct(v,True) for v in values[2:]]]
           for n in LENGTHS for k,name in LABELS.items() for values in [window_stats(data['test'][k],n)]))
    lines.extend(['压力情景把双边费率假设从 0.20% 提至 0.50%，观察与实际账户全部重跑，保留已选因子和周期。'
                  '观察门槛和可买数量会随成本变化，交易路径也会变化。下表剔除最大五笔盈利是事后损益拆解，保持其余交易不变。'])
    table(lines,'2026方案 费用元 已实现净损益元 期末浮动元 前五占全部盈利 扣除前五后损益元 高成本收益 高成本回撤',
          ([name,f"{s['fees']:,.2f}",f"{s['realized_pnl']:+,.2f}",f"{s['unrealized_pnl']:+,.2f}",
            pct(top),f'{stripped:+,.2f}',pct(stress['account_return'],True),pct(stress['max_dd'])]
           for k,name in LABELS.items() for s in [data['test'][k]['summary']]
           for top,stripped in [concentration(data['test'][k])] for stress in [data['stress'][k]['test']]))
    lines.extend(['对优化减原方案的同日对数收益差做 20 交易日循环分块重采样，重复 5,000 次。'
                  '单位为基点/日。区间跨零时，难以确认增益为正。未校正历史反复试验及不同市场时期的变化。'])
    table(lines,'验证 日均差 95%下限 95%上限',
          ([ACCOUNTS[k],*[f"{r[v]:+.3f}" for v in ('mean','low','high')]] for k,r in data['paired'].items()))
    lines.extend(['## 选参依据与可复现性','',
                  '实际持有期取 2 至 10 个交易日。观察窗取 60、90、120、150、180 日。权重包括五项等权、'
                  '某一因子 40% 其余各 15%、两个因子各 35% 其余各 10%，共 16 组。'
                  '每组均使用原强势反转候选。低波动、风险调整趋势、资金净流入占成交额、同行强度与流动性都按当日有效股票池计算分位，'
                  '趋势因子超过第 90 分位不再加分，同分沿用原始资金排名。','',
                  '每个持有期的观察账户按未重排的原榜持续模拟，收盘净值高于观察窗前且原风险限制允许时，才给次日提交新买单。'
                  '观察关闭不改变存量退出日。因子只改变入场优先顺序。','',
                  '在每个决策时点，只使用已结束季度的数据。训练期每季平均至少平仓 5 笔，平均仓位至少 5%，'
                  '累计收益高于零并超过原方案，至少三分之一季度跑赢，近邻收益中位数为正。'
                  '原始分为年化对数超额收益减最大回撤绝对值，再加 0.08 ×（盈利季度比例 + 跑赢季度比例 − 1）。'
                  '最终分取原始分与相邻组合原始分中位数各一半。近邻为相邻持有期、相邻观察期或权重绝对差之和最小的组合。'
                  '仅在最终分高于原方案时替换，同分按持有期、观察期和权重生成次序择先。','',
                  '下表是锁定组合及其近邻在 2023–2025 年的连续收益，不使用 2026 年表现重选。'])
    trial = {parse(t['config']):t['stats'] for t in lock['trials']}
    table(lines,'持有期/观察期/因子权重 复合收益 最大回撤 正收益季 跑赢季 平仓笔数',
          ([c.label(),pct(s['ret'],True),pct(s['dd']),s['positive'],s['beats'],s['n']]
           for c in [opt,*neighbors(opt)] for s in [trial[c]]))
    lines.extend(['## 数据与成交假设','',
                  '2023–2026 统一使用同日大单和特大单买入减卖出、实际生效的申万二级成分、日线、风险警示与涨跌停表。'
                  '剔除风险警示股和连续行情不足的股票。为避免跨年使用不同热点覆盖，四年不引入题材标签，'
                  '未分类股票合计沿用 30% 题材上限。与上次混合来源、每年空仓重启的数字不可直接比较。'])
    annual = defaultdict(list)
    for day in data['coverage']:
        annual[day['day'][:4]].append(day)
    table(lines,'年份 交易日 最低资金匹配率 最少有效股票数 原榜信号总数',
          ([y,len(rows),pct(min(d['matched']/d['market'] for d in rows)),min(d['universe'] for d in rows),
            sum(d['signals'] for d in rows)] for y,rows in annual.items()))
    lines.extend(['最多同时持有 5 只，单股上限 10%，行业 25%，预留现金 10%。采用原 1% 单笔风险预算，'
                  '5 日波动仅用于确定买入金额，持有期限按各配置 D+N 逐笔计算。'
                  '信号收盘冻结预算，次日收盘按 100 股向下取整。回款从卖出日收盘以后可再分配。'
                  '涨停或停牌不买，跌停或停牌延后退出。单边滑点 0.05%，最低佣金每笔 5 元，'
                  '往返费率含卖出税费假设 0.05%。为保证前后可比，未分段处理[历史印花税调整](https://www.mof.gov.cn/jrttts/202308/t20230828_3904235.htm)。'
                  '复权参考价用于延续持仓市值。未模拟集合竞价排队、真实分红到账和闲置现金利息。','',
                  '[选参明细](滚动选参.csv) · [全部参数](开发期参数对照.csv) · [覆盖统计](行情覆盖.csv) · [窗口收益](滚动窗口.csv) · [逐笔平仓](逐笔成交.csv)','',
                  '表内百分数已格式化。CSV 的收益、仓位和回撤均为小数，因子权重以百分数数值存储。'])


def export(root,data,lock):
    write_files(root,data,lock)
    main_report(root,data,lock)
    render(root,data)
    print(root/'反转重排滚动复核.md')
