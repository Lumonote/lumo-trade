"""从已核账的逐日结果导出对照表、账单与离线报告。"""
import csv
from math import prod
from pathlib import Path

from analysis.reversal_market import describe_market
from analysis.reversal_statistics import describe_selection
from scripts.backfill_reversal import load
from scripts.reversal_exit_audit import export as export_exits
from scripts.reversal_walkforward_chart import render
from scripts.validate_reversal import CAPITAL, _csv, _pct, _stats


SIDES = [('before', '原策略'), ('after', '三项全开')]
METRICS = '胜率 收益率 最大回撤 平仓笔数 盈利笔数 平均仓位 最大持股数 交易费用元 期末权益元'


def metrics(s):
    return [s[k] for k in ('win_rate','account_return','max_dd','n','wins','capital_utilization',
                           'max_positions','fees','end_value')]


def interval(pair):
    return [pair[k] for k in ('mean','low','high')]


def combined(plan, key):
    rows = [y['candidates'][key] for y in plan['years']]
    n = sum(r['n'] for r in rows)
    return [n, sum(r['wins'] for r in rows)/n if n else None,
            sum(r['n']*(r['mean'] or 0) for r in rows)/n if n else None]


def flat_days(report):
    return sum(row['positions']==0 for row in report['curve'])


def export_csv(root, plans):
    years, continuous, single, fits, candidates, trades, daily, variants, breakdown = ([] for _ in range(9))

    def ledger(ident, report):
        for point in report['curve']:
            daily.append(ident+[point[k] for k in ('day','nav','dd','cash','positions','exposure','regime')])
        for t in sorted(report['trades'],key=lambda t:t['sell']):
            trades.append(ident+[t.get(k) for k in ('signal','code','name','buy','entry','qty','trigger_day',
                'sell','exit','exit_reason','delayed','basis','fees','pnl','net','industry','theme')])

    for label, p in plans:
        head = [label, p['name']]
        for key, version in SIDES:
            full = p[key]
            ledger(head+['连续', version], full)
            s = full['summary']
            continuous.append(head+[version]+metrics(s)+[flat_days(full), s['end_value']-CAPITAL+s['fees'],
                               s['unrealized_pnl'],p['stressed'][key]['summary']['account_return']]
                              +(interval(p['paired']) if key=='after' else [None]*3))
            for a in full['annual']:
                breakdown.append(head+[version]+[a[k] for k in ('year','n','win_rate','account_return',
                                                                  'max_dd','start_value','end_value')])
        for year in p['years']:
            prefix = head+[year['year']]
            for key, version in SIDES:
                ledger(prefix+[version], year[key])
                years.append(prefix+[version,year['params'] if key=='after' else '原策略']+metrics(year[key]['summary']))
                audit = year['candidates']
                candidates.append(prefix+[version,audit[key+'_days'],audit['common_days']]
                                  +[audit[key][k] for k in ('n','wins','win_rate','mean','blocked','pending')])
            for name, r in year['variants'].items():
                single.append(prefix+[name,year['params']]+metrics(r['summary']))
            for t in year['trials']:
                fits.append(prefix+[year['train_start'],year['train_end'],t['params'],t['eligible'],
                                    t['chosen'],t['score']]+metrics(t['summary']))
        e = p['exploration']
        for name, run in e['runs'].items():
            account = run['account']
            ledger(head+['连续',name],account)
            variants.append(head+[name,'连续']+metrics(account['summary'])+[flat_days(account),
                            run['stress']['account_return']]+interval(run['paired']))
            for y,s in run['annual'].items():
                variants.append(head+[name,y]+metrics(s)+[None]*5)
            for a in account['annual']:
                breakdown.append(head+[name]+[a[k] for k in ('year','n','win_rate','account_return',
                                                              'max_dd','start_value','end_value')])
        for window,s in e['sensitivity'].items():
            variants.append(head+[window+'日邻近窗口','连续']+metrics(s)+[None]*5)

    pair = ' 日均差bp 95%下限bp 95%上限bp'
    _csv(root/'年度对比.csv','来源 方案 独立年度 版本 配置 '+METRICS,years)
    _csv(root/'连续账户.csv','来源 方案 版本 '+METRICS+' 空仓天数 原成交扣费前损益元 浮动净损益元 高费率收益率'+pair,continuous)
    _csv(root/'跨年持仓分解.csv','来源 方案 版本 年份 平仓笔数 胜率 收益率 年内最大回撤 年初权益元 年末权益元',breakdown)
    _csv(root/'单项对照.csv','来源 方案 独立年度 启用项 所取参数来源 '+METRICS,single)
    _csv(root/'训练选参.csv','来源 方案 测试年度 训练开始 训练结束 配置 达标 选中 训练得分 '+METRICS,fits)
    _csv(root/'机会挖掘对照.csv','来源 方案 独立年度 版本 有候选天数 共同日 平仓笔数 盈利笔数 胜率 单笔均值 买入受阻 未完结',candidates)
    _csv(root/'观察账户实验.csv','来源 方案 版本 建账区间 '+METRICS+' 空仓天数 高费率收益率'+pair,variants)
    _csv(root/'逐笔平仓.csv','来源 方案 建账区间 版本 信号日 代码 名称 买入日 买价 股数 触发日 卖出日 卖价 退出原因 顺延天数 含费本金元 总费用元 净损益元 净收益率 行业 题材',trades)
    _csv(root/'每日净值.csv','来源 方案 建账区间 版本 日期 净值 回撤 现金元 持股数 仓位 市场状态',daily)


def export_opportunities(root):
    days = load(root/'opportunities.json.gz')['days']
    def rows():
        for d in days:
            for p in d['plans']:
                rank = 0
                for c in p['candidates']:
                    selected = c['status']=='入选'
                    rank += int(selected)
                    yield [d['source'],d['day'],p['period'],p['train_end'],p['params'],d['regime'],
                           p['market_ok'],c['code'],c['name'],c['industry'],c['original_rank'],
                           c['quality'],c['flow'],c['streak'],c['peer_rank'],c['status'],rank if selected else '',
                           ' · '.join(c['reasons']),p['feedback_return'],p['feedback_ok']]
    _csv(root/'历史机会名单.csv','来源 信号日 持有期 训练截止 配置 市场状态 市场通过 代码 名称 行业 原排名 质量分 净流入万元 连续净流入天数 同行分位 三项全开状态 筛后排名 依据 观察账户120日收益率 观察模式允许开仓',rows())
    return days[-1]


def scaled_return(base, test):
    """将原策略扣费后日收益按两组合的平均仓位之比等比例缩放，仅作事后归因。"""
    ratio = test['summary']['capital_utilization']/base['summary']['capital_utilization']
    nav = [1.]+[r['nav'] for r in base['curve']]
    return prod(1+ratio*(end/start-1) for start,end in zip(nav,nav[1:]))-1


def table(lines, columns, rows):
    lines.extend(['','| '+' | '.join(columns.split())+' |','|'+'---|'*len(columns.split())])
    for row in rows:
        if len(row) != len(columns.split()):
            raise ValueError('报告列数不匹配')
        lines.append('| '+' | '.join(map(str,row))+' |')
    lines.append('')


def duration(p):
    return str(p['period'])+' 日'


def pair_text(r):
    return '{:+.2f} [{:+.2f}, {:+.2f}]'.format(*interval(r))


def report(root, studies, plans, latest, exits):
    lines = ['# 强势反转的滚动样本外复核与机会挖掘','',
             '固定最多 5 只。6 日为次日收盘买、D+6 开盘卖，10 日为次日收盘买、D+10 收盘卖。'
             '下表三项数字按 **盈利胜率 / 账户收益率 / 最大回撤** 排列。收益为区间累计，回撤为负数，越接近零越好。','',
             '**结论**　三项全开没有带来稳定的盈利优势。早期两组减亏同时大幅降仓，'
             '近期两组累计收益都低于原策略。10 日观察账户值得继续前瞻模拟，但仍有亏损阶段和窗口敏感性。'
             '未更改自动跟单和默认评分。','',
             '[交互净值与逐年对比](滚动样本外对比.html) · [年度对比](年度对比.csv) · [观察账户实验](观察账户实验.csv) · [历史机会名单](历史机会名单.csv)','',
             '## 连续持仓的表现','',
             '各来源首个测试年初用 10 万元建账，之后保留跨年持仓与在途订单，每年首个测试日收盘切换规则。'
             '两种资金定义、行业与热点覆盖不同，两段独立建账，不合并净值。']
    for study in studies:
        lines.extend(['',f"**{study['label']}**　{study['note']}"])
    table(lines,'来源 周期 原策略 三项全开 平仓笔数前→后 平均仓位前→后 日均差及95%区间(bp)',
          ([label,duration(p),_stats(a),_stats(b),f"{a['n']} → {b['n']}",
            f"{_pct(a['capital_utilization'])} → {_pct(b['capital_utilization'])}",pair_text(p['paired'])]
           for label,p in plans for a,b in [(p['before']['summary'],p['after']['summary'])]))
    lines.extend(['按共同交易日对优化后减原策略的日对数收益差做 20 日循环分块重采样，5,000 次，保留空仓日。'
                  '区间单位为基点/日，1 基点为 0.01 个百分点。未校正多次试验与市场变化，跨零意味着方向不明确。','',
                  '## 按年独立建账','',
                  '每年用上一完整年训练，接下来一年固定。每个测试年重新空仓，年末按收盘估值，不强制卖出。'
                  '各年收益不能直接连乘复现连续账户。跨年持仓的分年结果见 [跨年持仓分解](跨年持仓分解.csv)。'])
    folds = sorted([(y['year'],p['period'],y) for _,p in plans for y in p['years']])
    table(lines,'测试年 周期 原策略 三项全开 收益变化(百分点) 平仓前→后 上年选中规则',
          ([year,n,_stats(a),_stats(b),f"{100*(b['account_return']-a['account_return']):+.2f}",
            f"{a['n']} → {b['n']}",y['params']] for year,n,y in folds
           for a,b in [(y['before']['summary'],y['after']['summary'])]))
    lines.extend(['### 单独启用每条规则','',
                  '单项沿用当年联合选中的对应档位，不对测试期重新择优。下表只展示账户收益率，完整指标见 [单项对照](单项对照.csv)。'])
    table(lines,'测试年 周期 原策略 仅市场过滤 仅提前退出 仅质量过滤 三项全开',
          ([year,n]+[_pct(r['summary']['account_return'],True)
                     for r in (y['before'],*y['variants'].values(),y['after'])] for year,n,y in folds))
    lines.extend(['### 交易损益与成本','',
                  '保持相同成交不变，期末权益减初始资金再加回费用，可判断亏损有多少来自费用。'
                  '该金额含期末浮动损益。高费率列按 0.50% 重新撮合，参数仍沿用主实验，股数、资金和后续交易可能变化。'])
    table(lines,'来源 周期 版本 交易费用(元) 加回费用损益(元) 浮动损益(元) 高费率收益',
          ([label,duration(p),name,f"{s['fees']:,.2f}",f"{s['end_value']-CAPITAL+s['fees']:+,.2f}",
            f"{s['unrealized_pnl']:+,.2f}",_pct(p['stressed'][key]['summary']['account_return'], True)]
           for label,p in plans for key,name in SIDES for s in [p[key]['summary']]))
    if (root/'交易归因.csv').is_file():
        with (root/'交易归因.csv').open(encoding='utf-8-sig',newline='') as stream:
            original = [r for r in csv.DictReader(stream) if r['区间']=='全期' and r['情景'].startswith('五年留出')]
        lines.extend(['[上一轮原始交易归因](交易归因.csv) 单独覆盖包含 2020 年的五年账户、东财重叠段和原两年账户。'
                      '本轮四年主对照将 2020 年留作训练。下表的盈亏平衡胜率按实际平均盈利和平均亏损金额估算，不含浮动损益。'])
        table(lines,'五年原策略 胜率 金额盈亏平衡胜率 加回费用损益(元) 原费用(元) 总损益(元)',
              ([r['方案'],_pct(float(r['盈利胜率'])),_pct(float(r['金额盈亏平衡胜率']))]
               +[f"{float(r[k]):,.2f}" for k in ('原成交扣费前损益元','账单费用元','净损益元')] for r in original))
    lines.extend(['### 行业转弱是否过早卖出','',
                  '固定每笔的实际买入日、股数和费用基础，比较次日离场与原定到期卖出，排除期末仍未完成的配对。'
                  '比较只覆盖相同交易，不包含提前回笼资金后的新交易。[全部退出原因](提前退出对照.csv)'])
    table(lines,'来源 方案 配对笔数 早退胜率 到期胜率 早退减到期单笔均值(百分点) 早退改善比例',
          ([r['source'],r['name'],r['n'],_pct(r['early_win_rate']),_pct(r['expiry_win_rate']),
            f"{100*r['delta']:+.3f}",_pct(r['improvement_rate'])] for r in exits if r['reason']=='行业转弱'))
    lines.extend(['按已实现盈亏事后分组只能解释损益来源。正数表示早退改善净收益，负数表示继续持有至到期更有利。'])
    table(lines,'行业转弱 方案 早退盈利笔数 盈利组差值(百分点) 早退亏损笔数 亏损组差值(百分点)',
          ([r['source'],r['name'],r['wins'],f"{100*r['win_delta']:+.3f}",r['losses'],f"{100*r['loss_delta']:+.3f}"]
           for r in exits if r['reason']=='行业转弱' and r['wins'] and r['losses']))
    lines.extend([
                  '## 投资机会挖掘','',
                  '工作台的「强势反转机会复核」提供原榜、三项全开的筛后名单和下文的观察模式。'
                  '历史名单只展示当日可见依据。入选还须经过预算、持仓和可成交性检查。'
                  '可手动追加前五只到指定股票池，不自动扫描或交易。','',
                  '只在两榜均有候选的交易日比较各自前五名，次日收盘每票独立投入含费 1 万元，'
                  '买入受阻不补位，按原定期限卖出，无提前退出，不跨年结算。'
                  '合计按已平仓笔数加权，重复标的与持有期可重叠，不能解释为组合收益。'])
    table(lines,'来源 周期 共同日 平仓前→后 胜率前→后 单笔平均净收益前→后',
          ([label,duration(p),sum(y['candidates']['common_days'] for y in p['years']),
            f'{a[0]} → {b[0]}',f'{_pct(a[1])} → {_pct(b[1])}',f'{_pct(a[2],True)} → {_pct(b[2],True)}']
           for label,p in plans for a,b in [(combined(p,'before'),combined(p,'after'))]))
    lines.extend([f"归档截至 {latest['day']}，原榜 {latest['plans'][0]['n']} 只。"
                  '候选质量过滤只在部分区间有改善。逐年样本量、未完结和未成交数见 [机会挖掘对照](机会挖掘对照.csv)。',''])
    table(lines,'周期 三项全开入选 观察账户近120日收益 观察档允许新买',
          ([p['period'],p['qualified'],_pct(p['feedback_return'],True),'是' if p['feedback_ok'] else '否']
           for p in latest['plans']))
    exploration(lines, plans)
    methodology(lines)
    (root/'滚动样本外复核.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def exploration(lines, plans):
    lines.extend(['## 观察账户实验','',
                  '**这是看到主实验后提出的探索性规则，未获得独立前瞻验证。** '
                  '在每个来源内，按原排名和原到期日另行模拟同周期账户。信号日收盘，只有过去 120 个交易日扣费后净值上升时才开放次日新买。'
                  '保留原风险限制，不干预原有卖出。训练与测试分界处重建空仓账户，只串联日收益，避免依赖跨缓存缺失报价。'
                  '测试期观察账户始终连续，实际实验账户同时给出连续与逐年重启两种结果。','',
                  '下表后两项逐步增加条件。确认退出采用宽止损、宽移动止盈，行业转弱须在买入后连续两个交易日出现，且持仓浮亏。'
                  '第三项再要求正净流入且质量至少 2 分。高费率时同时重跑观察账户。'])
    table(lines,'来源 周期 条件 胜率/收益/回撤 平仓笔数 空仓日 平均仓位 高费率收益 日均差及95%区间(bp)',
          ([label,duration(p),name,_stats(s),s['n'],flat_days(r['account']),_pct(s['capital_utilization']),
            _pct(r['stress']['account_return'],True),pair_text(r['paired'])]
           for label,p in plans for name,r in p['exploration']['runs'].items() for s in [r['account']['summary']]))
    lines.extend(['### 只使用观察账户，按年重启实验账户','',
                  '— 表示当年没有平仓样本。平均仓位为零且没有平仓交易时，全年未持仓。'])
    table(lines,'测试年 周期 胜率/收益/回撤 平仓笔数 平均仓位',
          ([year,period,_stats(s),s['n'],_pct(s['capital_utilization'])]
           for year,period,s in sorted((y,p['period'],s) for _,p in plans
                                     for y,s in p['exploration']['runs']['仅观察账户']['annual'].items())))
    lines.extend(['### 改变窗口与平均仓位对照','',
                  '附列 100 日、140 日窗口的连续账户收益，不按结果重新挑选窗口。'
                  '等仓位对照把原策略含费日收益按目标和原策略的平均仓位之比固定缩放，再按日复利，未投入资金收益设为零。'
                  '缩放比例用到全段事后平均仓位，只能做归因，不能作为可交易的历史策略。'])
    table(lines,'来源 周期 原收益 100日 120日 140日 120日等仓位对照 三项全开收益 三项等仓位对照',
          ([label,duration(p)]+[_pct(v,True) for v in
           (p['before']['summary']['account_return'],e['sensitivity']['100']['account_return'],
            r['summary']['account_return'],e['sensitivity']['140']['account_return'],
            scaled_return(p['before'],r),p['after']['summary']['account_return'],
            scaled_return(p['before'],p['after']))] for label,p in plans for e in [p['exploration']]
           for r in [e['runs']['仅观察账户']['account']]))
    lines.extend(['三项全开在四组中均低于各自的等仓位对照。10 日只加观察过滤在两段均优于对应等仓位对照，'
                  '但日均增益的区间都跨零，近两年邻近窗口也未跑赢原策略。无法据此认定 120 日最优。',''])


def methodology(lines):
    lines.extend(['## 规则与边界','',
                  '1. 强势反转保留原有剔除 ST、同行强势、一阳穿线、相对峰值缩量至一半及以内等条件。'
                  '以收盘信号下一交易日为买入日 D。涨停、停牌买不到不补单，卖出受阻保留到可成交日。'
                  '单股上限 10%，行业 25%，题材 30%，预留现金 10%。两方案均沿用原 5 日波动预算以隔离持有期影响。',
                  '2. '+describe_market(),
                  '3. 收盘检查毛收益。紧档止损 5%，盈利达 5% 后从峰值回落 3% 退出。宽档分别为 7%、8%、4%。'
                  '主实验另在剔除个股后同行涨幅和资金均为负、涨幅分位落后于中位数时离场。'
                  '最早 D+1 收盘触发，次日按原时点执行，到期日优先。',
                  '4. 质量要求个股当日资金净流入为正。20 日复权上涨、成交量不少于 5 万手、连续净流入至少两日、'
                  '剔除本股后同行涨幅分位至少 90%，每项一分。要求至少 2 或 3 分，优先高分，同分沿用原净流入排名。',
                  '5. 每年固定八组，市场温和到严格，退出紧到宽，质量 2 到 3 分。'+describe_selection(),
                  '6. 胜率为扣费盈利平仓数除以总平仓数。账户收益含期末持仓按参考价接续的市值，最大回撤按日终权益相对历史峰值计算。'
                  '每手 100 股，双边费率合计 0.20% 含卖出印花税假设 0.05%，最低佣金每笔 5 元，另加单边滑点 0.05%。'
                  '为复现原账单，未分段调整历史税费，早期成本可能偏低。税率变化见[财政部公告](https://www.mof.gov.cn/jrttts/202308/t20230828_3904235.htm)。'
                  '按收盘成交价倒算整手数量，未模拟竞价排队和真实分红到账。',
                  '7. 每个测试年只使用过去一年做参数选择，但研究者已看过历史结果，持有周期也曾以 2025–2026 年数据筛选。'
                  '本报告是历史滚动模拟。早期热点、原始行业档案、原始限价表覆盖有限，保留原归档及补建口径。'
                  '不同阶段不能直接解释成市场环境引起的因果差异。','',
                  '[连续账户](连续账户.csv) · [训练选参](训练选参.csv) · [每日净值](每日净值.csv) · [逐笔平仓](逐笔平仓.csv)','',
                  'CSV 中没有标明百分号的比例为小数，金额单位为元。建账区间为年份时仅覆盖该独立测试年，连续代表整个来源的测试段。'])


def export(root: Path, studies: list):
    plans = [(s['label'],p) for s in studies for p in s['plans']]
    export_csv(root, plans)
    latest = export_opportunities(root)
    exits = export_exits(studies)
    report(root, studies, plans, latest, exits)
    render(root, studies)
    print(root/'滚动样本外复核.md')
