"""四年独立验证结果、跨市场对照和交易明细。"""
from collections import defaultdict
from math import fsum

from analysis.cycle_portfolio import REGIMES, layout
from analysis.cycle_ranking import describe_ranking
from analysis.portfolio_policy import weights
from analysis.reversal_statistics import describe_selection
from scripts.cycle_chart import render
from scripts.cycle_inputs import unpack
from scripts.validate_reversal import CAPITAL, RULES, _csv


def pct(n, signed=False):
    if n is None:
        return '—'
    spec = '.5%' if 0<abs(n)<.0001 else '.2%'
    return format(n,('+' if signed else '')+spec)


def metrics(s):
    return ' / '.join((pct(s['win_rate']),pct(s['account_return'],True),pct(s['max_dd'])))


def table(lines, header, rows):
    fields = header.split()
    lines.extend(['','| '+' | '.join(fields)+' |','|'+'---|'*len(fields)])
    for row in rows:
        if len(row)!=len(fields):
            raise ValueError('表格字段不一致')
        lines.append('| '+' | '.join(str(v) for v in row)+' |')
    lines.append('')


def delta(s, b, field):
    return (s[field]-b[field])*100 if s[field] is not None and b[field] is not None else None


def extract(report):
    return [report[k] for k in ('n','wins','win_rate','account_return','max_dd','end_value',
                                'capital_utilization','max_positions','realized_pnl','unrealized_pnl','fees')]


def by_regime(records):
    groups = defaultdict(list)
    for row in records:
        report = row['report']
        regimes = {d['day']:d['regime'] for d in report['curve']}
        for t in report['trades']:
            groups[row['year'],row['plan'],regimes[t['signal']]].append(t)
    for (year,plan,regime), trades in groups.items():
        yield [year,plan,REGIMES[regime],len(trades),sum(x['pnl']>0 for x in trades)/len(trades),
               fsum(x['net'] for x in trades)/len(trades),fsum(x['pnl'] for x in trades)]


def csvs(root, result, extra):
    rows,names = result['rows'],result['names']
    base = {r['year']:r['report']['summary'] for r in rows if r['plan']=='base'}
    annual,stress,branches,trials,curves,trades,picks = [],[],[],[],[],[],[]
    fields = '平仓笔数 盈利笔数 胜率 账户收益率 最大回撤 期末权益元 平均仓位 最高持股数 已实现净损益元 浮动净损益元 交易费用元'
    for row in rows:
        y,p = row['year'],row['plan']
        head = [y,row['source'],names[p],names[row['actual']]]
        report = row['report']
        s = report['summary']
        annual.append(head+[row['train_end'],row['params']]+extract(s)
                      +[delta(s,base[y],k) for k in ('win_rate','account_return','max_dd')]
                      +[row['paired'][k] for k in ('mean','low','high')])
        for scenario,summary in [('主口径',s),('成本0.50%',row['stress']),('不足4000只暂停',row['coverage'])]:
            stress.append(head+[scenario]+extract(summary))
        if y in extra['aligned']:
            alt = extra['aligned'][y]
            key = alt['chosen'] if p=='rolling' else p
            stress.append(head[:3]+[names[key],'同日涨跌额核对']+extract(alt['reports'][p]))
        for b in report['branches']:
            branches.append(head+[b[k] for k in ('name','n','win_rate','realized_pnl','unrealized_pnl','contribution')])
        for d in report['curve']:
            curves.append(head+[d[k] for k in ('day','nav','dd','cash','positions','exposure','regime')])
        for t in sorted(report['trades'],key=lambda x:x['sell']):
            trades.append(head+[report['branches'][t['leg']]['name']]+[t[k] for k in
                ('code','name','signal','buy','entry','qty','sell','exit','delayed','fees','pnl','net','evidence')])
    for f in result['folds']:
        for t in f['trials']:
            trials.append([f['year'],f['source'],f['train_end'],names[t['plan']],t['chosen'],t['score']]+extract(t['summary']))
    for day in unpack(root/'review.json.gz')['days']:
        for p,plan in day['plans'].items():
            for rank,c in enumerate(plan['candidates'],1):
                picks.append([day['day'],day['source'],day['universe'],REGIMES[day['regime']],names[p],plan['params'],
                             rank]+[c[k] for k in ('code','name','industry','style','score','reason')])
    prefix = '测试年 来源 方案 执行方案 '
    _csv(root/'年度对比.csv',prefix+'训练截止 规则 '+fields+' 胜率差百分点 收益差百分点 回撤差百分点 日均差bp 下限bp 上限bp',annual)
    _csv(root/'训练选取.csv','测试年 来源 训练截止 候选 入选 训练分 '+fields,trials)
    _csv(root/'敏感性.csv',prefix+'情景 '+fields,stress)
    _csv(root/'策略贡献.csv',prefix+'子策略 平仓数 胜率 已实现净损益元 浮动净损益元 账户收益贡献',branches)
    _csv(root/'每日净值.csv',prefix+'日期 净值 回撤 现金元 持仓数 仓位 市场状态',curves)
    _csv(root/'逐笔平仓.csv',prefix+'子策略 代码 名称 信号日 买入日 买价 股数 卖出日 卖价 延期天数 费用元 损益元 净收益率 信号依据',trades)
    _csv(root/'机会观察池.csv','信号日 来源 有效股票数 市场环境 方案 规则 排名 代码 名称 行业 子策略 相对评分 依据',picks)
    _csv(root/'市场环境归因.csv','年度 方案 信号日环境 平仓数 胜率 等权单笔净收益率 已平仓损益元',
         ([y,names[p],*values] for y,p,*values in by_regime(rows)))
    _csv(root/'稳定性.csv','截至年度 方案 盈利年数 活跃年数 最弱年度收益率 最差年内回撤 收益中位数 年度收益总体标准差 平仓数 逐笔胜率',
         ([year,names[s['plan']]]+[s[k] for k in ('positive','active','worst','drawdown','median','sigma','trades','win_rate')]
          for year,key in [(2025,'locked'),(2026,'ranking')] for s in result[key]))


def summary(root,result,extra):
    names = result['names']
    rows = result['rows']
    records = {(r['year'],r['plan']):r for r in rows}
    years = sorted({r['year'] for r in rows})
    actual = {k:r['report']['summary'] for k,r in records.items()}
    locked = result['locked'][0]['plan']
    last = actual['2026',locked]
    best = max(names,key=lambda p:actual['2026',p]['account_return'])
    lines = ['# 跨周期组合复核 · 2023–2026','',
             '**以 2025 年末为界的下一年验证**　'
             f"只按 2023–2025 年的稳定性规则选出「{names[locked]}」。用 10 万元独立模拟 2026 年，"
             f"期末权益 {last['end_value']:,.2f} 元，净损益 {last['end_value']-CAPITAL:+,.2f} 元，"
             f"其中已实现 {last['realized_pnl']:+,.2f} 元，未实现 {last['unrealized_pnl']:+,.2f} 元。"
             f"同期原基准期末为 {actual['2026','base']['end_value']:,.2f} 元。", '',
             f"事后看 2026 年收益最高的是「{names[best]}」，收益 {pct(actual['2026',best]['account_return'],True)}。"
             '该结果无法在年初获知。2027 年没有已完成的下一年行情。','',
             '[交互曲线](跨周期组合对比.html) · [年度全表](年度对比.csv) · [稳定性](稳定性.csv) · [敏感性](敏感性.csv) · [机会名单](机会观察池.csv)','',
             '## 分年度交易账户','',
             '每年空仓 10 万元起步，收盘选股，次日收盘买入，买入日为 D，在 D+10 收盘卖出，共用现金、持仓不超过 5 只。'
             '2022 年只训练，不计入测试。2023–2024 年用大单与特大单买入减卖出，2025–2026 年用东财资金。'
             '2025 年以东财口径的 2024 年训练。各年和资金口径独立，不拼接为实际持仓路径。','',
             '下表按 **平仓盈利胜率 / 账户收益率 / 年内最大回撤** 排列。胜率扣除交易成本，空仓无平仓记为 —。'
             '收益含年末浮动损益，日终回撤按当年权益峰值计算，越接近零越好。']
    table(lines,'方案 '+' '.join(years),([name]+[metrics(actual[y,p]) for y in years] for p,name in names.items()))
    lines.extend(['## 下一年检验与年度滚动','',
                  '年度滚动只比较低波、龙头、等权、市场适配四个方案。用前一年选择，下一年全年冻结。'
                  '这和用多个已完成年度评价跨期稳定性是两种不同的检验。'])
    table(lines,'测试年 训练截止 上年选中 执行后收益 期末权益(元) 同年基准(元) 净损益差(元)',
          ([y,r['train_end'],names[r['actual']],pct(s['account_return'],True),f"{s['end_value']:,.2f}",
            f"{b['end_value']:,.2f}",f"{s['end_value']-b['end_value']:+,.2f}"]
           for y in years for r,s,b in [(records[y,'rolling'],actual[y,'rolling'],actual[y,'base'])]))
    lines.extend(['### 2026 年所有方案','',
                  '相对基准的日均对数收益差按共同交易日计算。按 20 日循环分块重采样 5,000 次，区间为 95% 估计，单位为基点/日。'
                  '未校正多重试验，跨零意味着当前样本难以确认改善方向。'])
    table(lines,'方案 平仓数 胜率 收益率 最大回撤 期末权益(元) 平均仓位 日均差及区间',
          ([names[p],s['n'],pct(s['win_rate']),pct(s['account_return'],True),pct(s['max_dd']),
            f"{s['end_value']:,.2f}",pct(s['capital_utilization']),
            ('—' if p=='base' else '{mean:+.2f} [{low:+.2f}, {high:+.2f}]'.format(**records['2026',p]['paired']))]
           for p in names for s in [actual['2026',p]]))
    lines.extend(['## 哪个方案更稳定','',
                  '优先要求每年平仓至少 20 笔且平均仓位不低于 5%。同组比较盈利年数、最差年收益、最差年内回撤、'
                  '收益中位数、年度收益波动，依次决胜。年度收益严格大于零记为盈利，极小正值也计入，因此同时列出高成本下的盈利年数。'])
    table(lines,'方案 活跃年数 盈利年数 高成本盈利年数 最弱年度 最差年内回撤 收益中位数 年度标准差 合计胜率',
          ([names[s['plan']],s['active'],s['positive'],sum(records[y,s['plan']]['stress']['account_return']>0 for y in years),
            pct(s['worst']),pct(s['drawdown']),pct(s['median']),pct(s['sigma']),pct(s['win_rate'])]
           for s in result['ranking']))
    lines.extend(['若允许整年空仓，原基准和反转重排在 2023 年均没有交易，随后三年都为正。'
                  '原基准在 2024、2026 年收益更高，重排在 2025 年收益更高。'
                  '对持续参与市场的方案，低波动的最差年损失最小，但 2026 年几乎持平，不能视为已验证的持续盈利能力。',''])
    diagnostics(lines,result,extra,actual,records)
    (root/'跨周期复核.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def diagnostics(lines,result,extra,actual,records):
    names = result['names']
    lines.extend(['## 对数据覆盖和成本的敏感性','',
                  '主回放严格要求资金表和日线收盘价一致，逐年复现此前 10 日观察账户。'
                  '2025、2026 年另做交叉核对。收盘不同的股票，只有用正式日线涨跌额、资金表价格反推的涨跌幅'
                  '与资金表一致时才纳入复核，重新生成行业排序、策略信号和 120 日观察序列。'
                  '这是另一种口径，不能证明历史价格差异的具体成因。'])
    table(lines,'年度 交易日 主口径最少有效股票数 不足4000只天数 复核后不足4000只天数',
          ([r['year'],r['days'],r['minimum'],r['thin'],extra['aligned'].get(r['year'],{}).get('thin','—')]
           for r in result['folds']))
    table(lines,'方案 2025主口径 2025复核 2026主口径 2026复核',
          ([name]+[pct(s['account_return'],True) for y in ('2025','2026')
                   for s in (actual[y,p],extra['aligned'][y]['reports'][p])] for p,name in names.items()))
    lines.extend(['2025 年基准收益变号，2026 年等权组合收益也变号，说明数据筛选、仓位占用和后续换仓会显著影响结果。'
                  '两种口径下的 120 日观察信号各自独立计算。重排方案两年在复核口径均领先基准，主口径仅 2025 年领先。','',
                  '下表固定原观察信号及训练选择，仅改变实际交易账户的费用，或在有效宽基少于 4,000 只的信号日暂停新买。'
                  '成交股数与后续可用资金可变化，压力情景的收益不一定较低。'])
    table(lines,'方案 2025高成本 2026高成本 2025低覆盖暂停 2026低覆盖暂停',
          ([name]+[pct(records[y,p][k]['account_return'],True) for k in ('stress','coverage')
                   for y in ('2025','2026')] for p,name in names.items()))
    lines.extend(['## 候选股票排序能否提高胜率','',
                  '同一反转股票池、同一 120 日开关、相同信号日，分别取各自前五名，每张信号独立投入含费 1 万元。'
                  '买入失败不补位，持有 10 日到期，仍会延期卖出。排除跨年未结算交易，可重复观察同一股票。'
                  '这里衡量候选质量，实际组合另有仓位占用、行业集中度和整手预算约束。'])
    table(lines,'年度 共同信号日 完结前→后 胜率前→后 单笔净收益均值前→后',
          ([y,c['common_days'],f"{a['n']} → {b['n']}",f"{pct(a['win_rate'])} → {pct(b['win_rate'])}",
            f"{pct(a['mean'],True)} → {pct(b['mean'],True)}"] for y,c in extra['candidates'].items()
           for a,b in [(c['before'],c['after'])]))
    lines.extend(['重排未在三个有交易的年份持续提高候选胜率。2025 年排序后的组合收益提高，'
                  '同日候选的单笔平均收益却略降，组合收益变化不能全部归因于选股准确率。','',
                  '## 市场环境与组合实现','',
                  '市场状态由当日可见的上涨家数占比、平均涨跌幅和沪深 300 趋势确定。'
                  '下表列出动态组合各分支的账户目标占比。组合只在新买时调整预算，不为改变权重提前卖出。'
                  '同一只股票只归属一个策略。各股上限 10%，行业 25%，题材 30%，保留现金 10%。'
                  '最多 5 只且按波动预算及整手取整，实际持仓通常低于目标。'])
    legs,policy = layout('adapt',RULES)
    table(lines,'市场状态 反转目标 低波目标 龙头目标 2023天数 2024天数 2025天数 2026天数',
          ([label]+[pct(w/100) for w in weights(legs,policy,regime)]+
           [f['regimes'].get(regime,0) for f in result['folds']] for regime,label in REGIMES.items()))
    lines.extend(['三策略等权和市场适配均直接使用三个重排后的独立分支。'
                  '120 日开关仅用于原基准和反转重排这组控制实验，避免把新增分支绑在原反转的盈亏上。'
                  '两种组合的差值可用于比较市场适配效果。','',describe_ranking(),'',
                  '低波和龙头各保留当日排名前 12，反转保留全部候选。观察池由同一预算分配器按空仓、10 万元生成，'
                  '手动追加最多 5 只，不替代实际持仓下的决策。按信号日环境汇总已完成交易见 [市场环境归因](市场环境归因.csv)。','',
                  '## 可复核范围','',
                  describe_selection(),'',
                  '原 120 日观察账户从旧归档复核并按来源保持连续。各测试年另设独立交易账户。'
                  '开仓预算在信号日收盘冻结，按 100 股取整，单笔风险预算 1%，沿用基准的 5 日波动估计。'
                  '涨停或停牌不买，跌停或停牌推迟退出。交易按除权参考价接续持仓价值，未模拟排队或实际分红现金到账。'
                  '基准往返费率 0.20% 含固定卖出税费假设 0.05%，单边滑点 0.05%，最低佣金每笔 5 元，压力费率 0.50%。'
                  '统一成本为便于复现，未按历史分段处理[印花税调整](https://www.mof.gov.cn/jrttts/202308/t20230828_3904235.htm)。','',
                  '早期题材缺档时未分类共用 30% 上限，早期行业使用当日有效申万二级，近期优先原行业归档。'
                  '2023–2026 历史在此前研究中已被查看，10 日期限和 120 日规则也在同批历史上提出。'
                  '本次只保证逐年训练时不使用下一年收益，仍缺全新的前瞻样本。短期盈利不能推断下一年实际结果。','',
                  '[逐日净值](每日净值.csv) · [逐笔平仓](逐笔平仓.csv) · [子策略贡献](策略贡献.csv) · [训练选取](训练选取.csv)','',
                  '金额为元，CSV 中未标注百分点的比率为小数，— 表示无适用值。'])


def export(root,result,extra):
    csvs(root,result,extra)
    summary(root,result,extra)
    render(root,result['rows'],result['names'])
    print(root/'跨周期复核.md')
