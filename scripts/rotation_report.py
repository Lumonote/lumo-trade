"""全市场滚动筛选的绩效及成本、仓位对照。"""
import csv
from math import prod
from statistics import median

from scripts.compound_report import series, window_stats, monthly, concentration
from scripts.backfill_reversal import load
from scripts.cycle_report import pct, table
from scripts.rotation_chart import render
from scripts.rotation_review import Plan, INITIAL
from scripts.validate_reversal import CAPITAL, _csv


PAIRS = {'carry':'四年连续','test':'2026年独立'}
VERSIONS = {'base':'原反转','opt':'新组合'}


def stats(name,s):
    return [name,s['n'],pct(s['win_rate']),pct(s['account_return'],True),pct(s['max_dd']),
            pct(s['capital_utilization']),f"{s['fees']:,.2f}",f"{s['end_value']-CAPITAL:+,.2f}",f"{s['end_value']:,.2f}"]


def exports(root,data,lock):
    daily,months,trades,annual,windows = [],[],[],[],[]
    for k,label in PAIRS.items():
        for v,name in VERSIONS.items():
            r = data[k][v]
            head = [label,name]
            daily.extend(head+row for row in series(r))
            months.extend(head+list(row) for row in monthly(r))
            for n in (20,60,120,242):
                windows.append(head+[n,*window_stats(r,n)])
            for a in r['annual']:
                annual.append(head+[a[key] for key in ('year','start_value','end_value','n','wins','win_rate',
                                'account_return','max_dd','capital_utilization','realized_pnl','unrealized_change')])
            for t in sorted(r['trades'],key=lambda t:t['sell']):
                trades.append(head+[t[key] for key in ('signal','code','buy','entry','qty','sell','exit',
                              'delayed','basis','fees','pnl','net','industry','evidence')])
    _csv(root/'每日滚动收益.csv','账户 版本 日期 上日权益元 当日权益元 现金元 持股数 仓位 当日收益 净值 累计收益 回撤 近20日 近60日 近120日 近242日',daily)
    _csv(root/'逐月复利.csv','账户 版本 月份 期初权益元 期末权益元 月收益率 累计收益率',months)
    _csv(root/'年度资金承接.csv','账户 版本 年度 期初权益元 期末权益元 平仓数 盈利数 胜率 年度收益率 年内最大回撤 平均仓位 已实现净损益元 浮盈变动元',annual)
    _csv(root/'滚动窗口.csv','账户 版本 交易日窗口 样本个数 正收益占比 中位数 最弱 最强',windows)
    _csv(root/'逐笔平仓.csv','账户 版本 信号日 代码 买入日 买价 股数 卖出日 卖价 延期天数 含费成本元 费用元 净损益元 单笔收益率 行业 信号依据',trades)
    _csv(root/'模型训练.csv','首个信号日 末个信号日 最晚标签日 信号日数 拟合样本数 预测开始 预测结束 年度冻结',
         ([t[k] for k in ('train_start','train_end','label_end','train_days','samples','predict_start','predict_end','frozen')]
          for t in data['training']))
    _csv(root/'开发期比较.csv','策略 持有日 宽度过滤 通过门槛 平仓数 开发收益 成本压力收益 最大回撤 盈利季数 剔除最佳季度后收益 初评分 稳健分',
         ([t['plan']['style'],t['plan']['period'],t['plan']['filter']]+[t['metrics'][k] for k in
           ('eligible','n','ret','stress','dd','positive','ex_best','score','robust')]
          for t in sorted(lock['trials'],key=lambda t:-t['metrics']['robust'])))


def attribution(lines,data):
    lines.extend(['## 收益来自哪里','',
                  '新旧策略都各跑两种仓位，其他规则不变。旧信号指原反转的历史观察开关和排名，'
                  '新信号包括扩展股票池、新排名、市场过滤及所选期限。仓位变化也可能改变取整和后续成交。'])
    rows = []
    for k,name in PAIRS.items():
        c = data['controls'][k]
        tests = [('原信号＋原仓位',data[k]['base']['summary']),('原信号＋新仓位',c['wide']),
                 ('新信号＋原仓位',c['small']),('新信号＋新仓位',data[k]['opt']['summary'])]
        rows.extend([[name,method,pct(s['account_return'],True),pct(s['max_dd']),pct(s['capital_utilization'])]
                     for method,s in tests])
    table(lines,'账户 对照 复合收益 最大回撤 平均仓位',rows)
    lines.extend(['压力测试保持策略和模型选择不变，往返费率由 0.20% 提至 0.50%，另计单边 0.05% 滑点和最低佣金。'
                  '原方案观察账户亦计入上调后的成本。剔除最大五笔盈利只做事后损益分解。'])
    table(lines,'账户 版本 高成本收益 高成本回撤 五大盈利占总盈利 剔除五大盈利后损益元',
          ([label,name,pct(s['account_return'],True),pct(s['max_dd']),pct(top),f'{rest:,.2f}']
           for k,label in PAIRS.items() for v,name in VERSIONS.items()
           for s in [data['controls'][k]['stress_'+v]] for top,rest in [concentration(data[k][v])]))
    lines.extend(['## 滚动收益与不确定性','',
                  '每个交易日向前看，含空仓日，以期末权益除以窗口起点权益再减一。相邻窗口有重叠。'])
    table(lines,'账户 版本 交易日 窗口数 正收益占比 中位收益 最低 最高',
          ([label,name,n,values[0],pct(values[1]),*[pct(x,True) for x in values[2:]]]
           for k,label in PAIRS.items() for v,name in VERSIONS.items() for n in (20,60,120,242)
           for values in [window_stats(data[k][v],n)]))
    lines.extend(['新方案减原方案的每日对数收益差，20 日循环分块重采样 5,000 次。单位为基点/日。'
                  '区间跨零时，现有证据不足以确认稳定超额。区间未校正多次试验或市场结构变化。'])
    table(lines,'账户 日均差 95%下限 95%上限',([PAIRS[k],*[f"{s[v]:+.3f}" for v in ('mean','low','high')]]
          for k,s in data['paired'].items()))


def market_section(root,lines,data,lock,market):
    staged = load(root/'staggered.json.gz')
    if any(f['steps']!=lock['steps'] or f['inputs']!=lock['inputs'] for f in (market,staged)):
        raise ValueError('大盘归因使用了不同的开发资料')
    def read_column(name,key):
        with (root/name).open(encoding='utf-8-sig') as f:
            return [float(r[key]) for r in csv.DictReader(f)]
    delayed = read_column('启动日检验.csv','收益率')
    random = read_column('同池随机抽取.csv','收益率')
    if abs(delayed[0]-data['test']['opt']['summary']['account_return'])>1e-10:
        raise ValueError('启动日原账户不一致')
    cases = {'锁定策略':dict(carry=data['carry']['opt'],test=data['test']['opt'],delayed=delayed),
             '分批建仓':staged,**market['cases']}
    lines.extend(['## 大盘走势与组合收益','',
        '**以下是查看 2026 年结果后追加的对照。** 固定此前的模型、选股顺序、季度配置和成本。'
        '新加的规则为沪深 300 收盘低于包括当天在内的 60 日均线时暂停产生新买单。'
        '此前已提交的订单照常执行，已有持仓按原定日期退出。分批方案将每次新委托限制为一只，'
        '按持有期除以 5 向下取整确定两次新买单最短间隔，15 日方案隔 3 个交易日。','',
        '先按上一个收盘的均线状态划分随后一天的收益，分别将每组日收益复合。'
        '两组收益相乘复合可还原全期，不能相加。这些是未加均线过滤时的历史归因。'
        '日相关系数和贝塔使用该账户全期的日收益，贝塔为策略与指数日收益协方差除以指数收益方差。'])
    table(lines,'区间 策略 日相关 贝塔 前收位置 天数 指数涨跌 仓位同步参照 账户收益',
          ([label,name,f"{v['corr']:.2f}",f"{v['beta']:.2f}",'线上或持平' if s['above'] else '线下',
            s['days'],pct(s['market'],True),pct(s['matched'],True),pct(s['net'],True)]
           for k,label in PAIRS.items() for key,name in VERSIONS.items()
           for v in [market['parts'][k][key]] for s in v['rows']))
    lines.extend(['下面才是按这些条件改变实际交易后的结果。停买会改变后续可用现金、持仓和买入时机。'])
    table(lines,'账户 方案 平仓 胜率 复合收益 最大回撤 平均仓位 费用元 净损益元 期末元',
          ([label,*stats(name,r[k]['summary'])] for k,label in PAIRS.items() for name,r in cases.items()))
    lines.extend(['### 大盘过滤的连续账户',''])
    gate = cases['大盘过滤']['carry']
    table(lines,'年度 年初元 年末元 胜率 年度收益 年内回撤 平均仓位',
          ([a['year'],f"{a['start_value']:,.2f}",f"{a['end_value']:,.2f}",pct(a['win_rate']),
            pct(a['account_return'],True),pct(a['max_dd']),pct(a['capital_utilization'])] for a in gate['annual']))
    lines.extend([f"按每年 242 个交易日折算，过滤后四年年化 {pct(gate['summary']['annualized_return'],True)}。"
                  '独立 2026 年和连续账户的年初本金、持仓、委托状态不同，不能拼接两条曲线。','',
                  '### 对启动日期的敏感性','',
                  f"2026 年独立回放每次把首个信号日顺延一个交易日，共试 {len(delayed)} 个起点。"
                  '每个起点均以十万元空仓开始，统一在年末估值，实际可交易天数不同。'])
    table(lines,'方案 盈利起点数 收益中位数 最低 最高',
          ([name,sum(x>0 for x in v),pct(median(v),True),pct(min(v),True),pct(max(v),True)]
           for name,r in cases.items() for v in [r['delayed']]))
    lines.extend([f"另从合格股中每天随机抽取 12 只候选，沿用锁定策略的期限和风控。{len(random)} 组同年"
                  f"随机收益中位数为 {pct(median(random),True)}，锁定策略跑赢其中 {sum(x<delayed[0] for x in random)} 组。"
                  '仅衡量这一段行情，同池随机组合不代表其他投资者。','',
                  '[市场规则逐日复利](大盘对照逐日复利.csv) · [各方案启动日](大盘对照启动日.csv) · '
                  '[同池随机抽取](同池随机抽取.csv)',''])
    _csv(root/'大盘对照逐日复利.csv','账户 版本 日期 上日权益元 当日权益元 现金元 持股数 仓位 当日收益 净值 累计收益 回撤 近20日 近60日 近120日 近242日',
         ([label,name,*d] for k,label in PAIRS.items() for name,r in cases.items() for d in series(r[k])))
    _csv(root/'大盘对照启动日.csv','方案 延后交易日 收益率',
         ([name,i,v] for name,r in cases.items() for i,v in enumerate(r['delayed'])))


def export(root,data,lock):
    exports(root,data,lock)
    extra = ('market_check.json.gz','staggered.json.gz','启动日检验.csv','同池随机抽取.csv')
    market = load(root/extra[0]) if all((root/f).exists() for f in extra) else None
    render(root,data,market=market)
    a,b = (data['test'][v]['summary'] for v in VERSIONS)
    lines = ['# 全市场策略滚动复核','',
             f"**2026 年锁定策略为{data['selected']}。** 独立账户收益从 {pct(a['account_return'],True)} "
             f"变为 {pct(b['account_return'],True)}，期末相差 {b['end_value']-a['end_value']:+,.2f} 元。"
             f"最大回撤从 {pct(a['max_dd'])} 变为 {pct(b['max_dd'])}。",'',
             '本轮选参隔离了 2026 年，但项目此前看过该年行情。历史复演尚缺全新前瞻样本，未启用跟单。','',
             '[交互曲线](策略滚动对比.html) · [每日滚动收益](每日滚动收益.csv) · [逐月复利](逐月复利.csv) · '
             '[年度资金](年度资金承接.csv) · [逐笔平仓](逐笔平仓.csv)','',
             '## 同本金比较','',
             '连续账户从 2023 年初的 10 万元起步，逐日按现金与复权持仓市值计算，不补钱、跨年不清仓。'
             '2026 年独立账户另用 10 万元空仓起步，不带入实际挂单和持仓。胜率为扣费后盈利的已平仓笔数占比。'
             '无平仓的年度不计算胜率。']
    table(lines,'账户 策略 平仓 胜率 复合收益 最大回撤 平均仓位 费用元 净损益元 期末元',
          ([label,*stats(name,data[k][v]['summary'])] for k,label in PAIRS.items() for v,name in VERSIONS.items()))
    lines.extend(['## 连续账户逐年表现',''])
    table(lines,'年度 版本 平仓 胜率 年度收益 年内回撤 期初元 期末元',
          ([a['year'],name,a['n'],pct(a['win_rate']),pct(a['account_return'],True),pct(a['max_dd']),
            f"{a['start_value']:,.2f}",f"{a['end_value']:,.2f}"]
           for i in range(4) for v,name in VERSIONS.items() for a in [data['carry'][v]['annual'][i]]))
    lines.extend(['本地沪深 300 价格序列为参照。仓位同步法按上日账户实际仓位持有指数，其余现金零息，指数不扣费用。'])
    refs = []
    for k,label in PAIRS.items():
        for v,name in VERSIONS.items():
            curve = data[k][v]['curve']
            ix = data['levels'][-len(curve)-1:]
            matched = prod(1+pt['exposure']*(hi/lo-1) for pt,lo,hi in zip(curve[:-1],ix[1:-1],ix[2:],strict=True))
            refs.append([label,name,len(curve),sum(pt['positions']==0 for pt in curve),pct(ix[-1]/ix[0]-1,True),pct(matched-1,True)])
    table(lines,'账户 版本 天数 收盘空仓日 沪深300 仓位同步参照',refs)
    if market:
        market_section(root,lines,data,lock,market)
    attribution(lines,data)
    lines.extend(['## 当时实际使用的参数','',
                  f"2023 年初始规则为{INITIAL.label()}。从 2024 年开始每季初只看已结束季度，"
                  '本季参数只影响新信号，以前的订单与持仓沿用各自到期日。2026 年全年沿用上年末参数和模型。'])
    table(lines,'训练末日 生效期 组合 合格组数 当时累计收益 当时最大回撤',
          ([s['train_end'],s['effective'] if s['effective']!='2026Q1' else '2026全年',Plan(**s['plan']).label(),
            s['eligible'],pct(s['metrics']['ret'],True),pct(s['metrics']['dd'])] for s in lock['steps']))
    lines.extend(['## 计算规则','',
          '原方案为强势反转、五项等权、10 日持有和 120 日观察。新方案使用同源日线、资金、当日申万二级、'
          '风险警示及限价。使用沪深主板与创业板，剔除风险警示、近 60 日收益有中断、缺行业或资金信息的股票。'
          '价格 3–90 元，当日成交额至少 2,000 万元，20 日均额至少 4,000 万元，剔除触及收盘限价或当日绝对涨跌达 9.5% 的股票。','',
          '每天比较缩量回归、强势回调、行业突破、低波防守、低成交额修复、树模型、多因子融合、市场切换。'
          '取前 12 名依次申请预算。每种风格试 5、10、15 日持有期及是否要求股票池近 20 日上涨家数占比至少 40%。'
          '沿用原市场风险限制，市场转弱时限制新开仓至合计 30%，暂停状态不买。','',
          '候选累计收益需为正，最大回撤不超过 30%，至少三分之一季度盈利，平均每季度平仓至少 3 笔。'
          '以两档成本下的年化对数收益按 7 比 3 加权，扣除最大回撤绝对值的 60% 和季度负收益均方根，'
          '加 0.08 ×（盈利季度占比 − 0.5）。最终得分为自身分数的 60% 加上同风格六个配置中位分的 40%。'
          '无合格配置沿用初始规则。筛选门槛用于历史评分，未来回撤可能超过门槛。','',
          '模型用 16 项截面分位训练浅层梯度提升树，以信号后第 1 日收盘到第 6 日收盘的收益分位为学习目标。'
          '每期只用标签已实现的最近 252 个信号日，按日均衡抽样至多 6 万条，少于 100 个有效日时用预置综合排名。'
          '预测不以未来是否可交易筛选。融合分取规则综合分 55% 和模型分 45%。','',
          '两组都最多持仓 5 只，信号次日收盘按 100 股整数倍买入，实际买入后第 N 个交易日收盘卖出。'
          '涨停或停牌不买，跌停或停牌推迟卖出。原仓位单股 10%、未分类题材合计 30%、单笔风险预算 1%。'
          '新仓位单股 18%、风险预算 1.5%，解除缺失题材标签形成的统一约束，保留单行业 25%、预留现金 10% 和相关性约束。'
          '单边滑点 0.05%，最低佣金 5 元，卖方税费按固定 0.05% 模拟，已计入往返费率。'
          '没有模拟真实收盘排队、成交冲击、退市清算或分红到账。候选范围、交易费用和成交假设均会影响结果。','',
          '[开发期参数对照](开发期比较.csv) · [模型训练截止日](模型训练.csv) · [滚动窗口](滚动窗口.csv)'])
    (root/'策略滚动复核.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
