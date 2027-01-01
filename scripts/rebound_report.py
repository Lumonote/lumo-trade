"""反弹信号、个股风险、分模型训练及逐日账户的对账报告。"""
from math import prod

from analysis.rebound_policy import ENTRY, RISK, WEIGHTS, Rule
from scripts.cycle_report import pct,table
from scripts.leader_chart import render
from scripts.validate_reversal import _csv
from scripts.weak_report import PAIRS, checks, performance, write_files


def trades_by_signal(data,k):
    days = {d['day']:d for d in data['days']}
    out = data[k]['opt']
    previous = {b['day']:a['day'] for a,b in zip(out['curve'],out['curve'][1:])}
    for t in out['trades']+out['holdings']:
        d = days[previous[t['buy']]]
        x = next(c for c in d['candidates'] if c['code']==t['code'])
        yield d,t,x


def details(root,data):
    _csv(root/'模型训练.csv','市场阶段 训练首日 训练末信号 标签截止 训练天数 样本数 预测首日 预测末日 全年冻结',
         ([r[k] for k in ('state','train_start','train_end','label_end','train_days','samples',
                           'predict_start','predict_end','frozen')] for r in data['models']))
    _csv(root/'反弹与个股.csv','日期 阶段 满足条件数 附加条件 模型已训练 代码 原名次 新名次 模型分位 风险分 风险阈值 净亏损阈值 暂停新买 连续账户拟买元',
         ([d['day'],d['phase'],d['rebound'],'、'.join(d['confirmations']),d['model_ready'],c['code'],
           c['original'],j,c['model'] if d['model_ready'] else None,c['risk'],d['risk_limit'],
           d['stop'],d['paused'],c['amount']] for d in data['days'] for j,c in enumerate(d['candidates'],1)))
    _csv(root/'交易信号归因.csv','账户 信号日 当日阶段 代码 模型分位 原排名 买入日 卖出日 净损益元',
         ([label,d['day'],d['phase'],t['code'],x['model'] if d['model_ready'] else None,x['original'],
           t['buy'],t.get('sell'),t['pnl']] for k,label in PAIRS.items() for d,t,x in trades_by_signal(data,k)))
    days = {d['day']:d for d in data['days']}
    exits = []
    for k,label in PAIRS.items():
        sales = {(t['trigger_day'],t['code']):t for t in data[k]['opt']['trades'] if t.get('trigger_day')}
        for e in data['risk_evidence'][k]:
            d = days[e['day']]
            t = sales.pop((e['day'],e['code']),{})
            if e['risk']<d['risk_limit'] or d['stop']<=0:
                raise ValueError('独立风险触发证据无效')
            exits.append([label,e['day'],e['code'],e['risk'],d['risk_limit'],d['stop'],t.get('sell'),t.get('pnl')])
        if sales:
            raise ValueError('存在未核实的个股风险退出')
    _csv(root/'个股风险退出.csv','账户 决策日 代码 当日独立风险分 风险门槛 净亏损门槛 实际卖出日 整笔净损益元',exits)
    _csv(root/'期末持仓.csv','账户 版本 代码 买入日 股数 期末市值元 浮动损益元',
         ([label,name,h['code'],h['buy'],h['qty'],h['value'],h['pnl']] for k,label in PAIRS.items()
          for v,name in [('base','原版'),('opt','新版')] for h in data[k][v]['holdings']))


def diagnostics(lines,data):
    lines.extend(['## 弱势反弹的两种统计口径','',
        '反弹阶段在收盘后识别。第一张表按前一交易日确认的阶段拆分随后账户收益，含既有持仓和空仓日。'
        '反弹与下跌都处于指数 60 日线以下，两者的增长倍数相乘还原弱势日复利。'])
    out = []
    for k,label in PAIRS.items():
        for v,name in [('base','原版'),('opt','新版')]:
            curve = data[k][v]['curve']
            days = data['days']
            offset = len(days)-len(curve)
            nav = [1.]+[r['nav'] for r in curve]
            for year in data[k][v]['annual']:
                groups = {'反弹':[],'下跌':[]}
                for i,p in enumerate(curve):
                    if p['day'][:4]!=year['year'] or days[offset+i]['prior_state']!='弱势':
                        continue
                    phase = days[offset+i-1]['phase'] if offset+i else '下跌'
                    groups[phase].append(nav[i+1]/nav[i])
                x,y = [prod(values) for values in groups.values()]
                if abs(x*y-data['states'][k][v][year['year']]['弱势']['factor'])>1e-9:
                    raise ValueError('反弹阶段归因未还原弱势收益')
                out.append([label,name,year['year'],len(groups['反弹']),pct(x-1,True),len(groups['下跌']),pct(y-1,True)])
    table(lines,'账户 版本 年度 前收反弹天数 次日复利 前收下跌天数 次日复利',out)
    lines.extend(['第二张表只统计新版在反弹阶段发出信号、实际成交且已平仓的交易，按信号年归属。'
        '整笔收益可能跨市场状态甚至跨年，受资金占用和后续换股影响，不能直接当成新增收益。'])
    rows = []
    for k,label in PAIRS.items():
        for y in data[k]['opt']['annual']:
            year = y['year']
            signals = [d for d in data['days'] if d['day'][:4]==year and d['phase']=='反弹']
            trades = [t for d,t,_ in trades_by_signal(data,k)
                      if d['phase']=='反弹' and d['day'][:4]==year and 'sell' in t]
            wins = sum(t['pnl']>0 for t in trades)
            rows.append([label,year,len(signals),sum(not d['paused'] for d in signals),len(trades),wins,
                         pct(wins/len(trades) if trades else None),f"{sum(t['pnl'] for t in trades):+,.2f}"])
    table(lines,'账户 信号年 反弹天数 允许新买天数 平仓数 盈利数 胜率 整笔净损益元',rows)


def development(lines,data,lock):
    lines.extend(['## 滚动优化与持仓路径','',
        '2023 年运行原方案并收集首年训练数据，2024–2025 年按季度扩展训练。先试 120 组，再添加前日普跌、'
        '资金转正和指数不低于 5 日均线的确认条件，并单独检查基础组中仅允许反弹交易持有 5 日的子集。'
        '三个范围相互重叠，共 240 种组合。开发阶段试过多种规则，存在选择偏差。','',
        '每次取当季之前的完整季度，要求累计盈利、平均每季至少平仓 3 笔、最大回撤不超过 30%。'
        '常规成本、高成本、剔除最佳季的年化对数收益加权 70%、20%、10%，再加两倍按观察年数折算的弱势日对数收益贡献'
        '（常规成本占 80%、高成本占 20%），减去最大回撤绝对值的 40%。'
        '选参得分取 65% 自身评分与 35% 仅改一项的相邻配置评分中位数。','',
        '用各组在开发期的实际逐季账户计算同一评分，选择范围时不再做相邻调整。开发期对比表列出全部 240 组固定配置，'
        '其相邻评分按全表计算。实际逐季选参只在各自候选范围内计算相邻评分。以下三条路径均在查看本轮 2026 年结果前确定。'])
    table(lines,'候选范围 组合数 开发期复利 弱势日复利 高成本弱势日 最大回撤 开发评分',
          ([name+('（选中）' if name==lock['family'] else ''),r['count'],pct(s['ret'],True),
            pct(s['weak'],True),pct(s['stress_weak'],True),pct(s['dd']),f"{s['raw']:.5f}"]
           for name,r in lock['families'].items() for s in [r['metrics']]))
    table(lines,'候选范围 2026年固定规则 2026连续收益 弱势日复利 年内回撤 2026年末元',
          ([name,a['selected'],pct(y['account_return'],True),pct(a['states']['2026']['弱势']['factor']-1,True),
            pct(y['max_dd']),f"{y['end_value']:,.2f}"] for name,a in data['alternatives'].items()
           for y in [a['annual'][-1]]))
    lines.append('即使年末选出相同的交易规则，跨年仓位、买卖时间、可用资金和后续整手成交仍会造成差异。')
    table(lines,'训练末日 生效期 实际配置 合格数',
          ([s['train_end'],'2026全年' if s['effective']=='2026Q1' else s['effective'],Rule(**s['plan']).label(),s['eligible']]
           for s in lock['steps']))
    lines.extend(['## 四种市场状态的独立模型','',
        '指数低于 60 日均线时计入弱势。沪深 300 上涨、当日上涨股票占比至少 55%、'
        '大单及特大单净流入占成交额比例较前日提高、跌停家数较前日下降或为零，各计一项。'
        '指数上涨且满足至少三项归入反弹，其他弱势日归入下跌。指数不低于 60 日均线时，'
        '若不低于 20 日均线且 20 日涨幅为正则归入上涨，否则归入震荡。','',
        '每季分别对四个状态拟合岭回归，正则系数为 10。每个模型只使用该状态历史信号日的 12 只候选。'
        '特征为原名次、龙头和行业分、连强日数、5 日及 20 日超额、相对强度、同行入榜数、'
        '日涨幅、20 日波动和两个成交额比值，均按当日榜内分位处理。目标为信号后第 1 至第 6 个交易日收盘之间'
        '的复合收益分位。只用在训练截止前已走完标签的样本，每状态至少 18 个有效信号日，不足时沿用原榜。'
        '模型分代表相对排序，不能解释为盈利概率。2026 年每种状态只拟合一次。'])
    table(lines,'冻结模型 训练日数 股票样本数 最晚信号 最晚标签 首个预测日',
          ([r[k] for k in ('state','train_days','samples','train_end','label_end','predict_start')]
           for r in data['models'] if r['frozen']))
    table(lines,'模型方案 非弱势保留名次 上涨权重 震荡权重 下跌权重 反弹权重',
          ([k,x[0],*[pct(v) for v in x[1:]]] for k,x in WEIGHTS.items() if k!='原榜'))
    lines.extend(['下跌阶段仅显示评分，不开新仓。反弹允许新买时放宽原指数和宽度过滤，'
        '仍遵守暂停、风险预算、行业、相关性和成交限制。反弹仓位指允许新买时账户持股的总预算上限，'
        '不强制卖出原持仓。非弱势下新买保留原持有期。原有仓位的到期日不因切换模型而改变。','',
        '## 个股独立风险','',
        '先要求近 5 日个股累计下跌且同时跑输沪深 300 和同行至少 2 个百分点，记 30 分。'
        '两项都落后至少 5 个百分点再加 20 分。至少 3 天同时下跌并跑输两者加 30 分，'
        '近 3 日合计净流出且至少 2 日净流出加 10 分，跌幅达到 2% 且成交额达到此前 20 日均值的 1.5 倍加 10 分。'
        '同行按逐日行业剔除自身，任一日不足 10 只时不新触发。只有评分和预计双边费用后净亏损同时达标，'
        '才安排次日收盘卖出。原有卖单及次日到期优先。'])
    table(lines,'方案 独立风险分下限 净亏损幅度下限',
          ([k,int(s*100),pct(loss)] for k,(s,loss) in RISK.items() if k!='关闭'))
    lines.extend(['沿用本地沪深主板、创业板历史日线、资金和行业数据，2022 年末仅预热。'
        '单股预算 18%，单行业 25%，风险预算 1.5%，100 股一手，不借用未到账卖款。'
        '固定往返费率 0.20% 含卖方税费 0.05%，单边佣金最低 5 元，另计单边滑点 0.05%。'
        '涨停或停牌不买，跌停或停牌卖出顺延。估值按前收参考价衔接，未模拟收盘排队、退市清算及分红到账。','',
        '[模型训练](模型训练.csv) · [开发期比较](开发期对比.csv) · [逐季选参](滚动选参.csv) · '
        '[反弹与风险评分](反弹与个股.csv) · [候选与预算](机会排名.csv) · [个股风险退出](个股风险退出.csv) · '
        '[买入信号归因](交易信号归因.csv) · [逐笔平仓](逐笔平仓.csv) · [期末持仓](期末持仓.csv) · '
        '[市场归因](分市场损益.csv) · [启动日](启动日检验.csv) · [滚动窗口](滚动窗口.csv)'])


def export(root,data,lock):
    if data['steps']!=lock['steps'] or data['days'][:len(lock['days'])]!=lock['days']:
        raise ValueError('选参或归档不一致')
    write_files(root,data,lock,Rule)
    details(root,data)
    render(root,data)
    c = Rule(**lock['steps'][-1]['plan'])
    votes,target,period = ENTRY[c.entry]
    risk,stop = RISK[c.risk]
    original,enhanced = [data['states']['carry'][v]['2026']['弱势'] for v in ('base','opt')]
    lines = ['# 弱势反弹与分市场模型','',
        f"连续账户 2026 年的弱势日复利从 {pct(original['factor']-1,True)} 变为 {pct(enhanced['factor']-1,True)}，"
        f"全年收益从 {pct(data['carry']['base']['annual'][-1]['account_return'],True)} 变为 "
        f"{pct(data['carry']['opt']['annual'][-1]['account_return'],True)}。"
        f"独立账户全年收益从 {pct(data['test']['base']['summary']['account_return'],True)} 变为 "
        f"{pct(data['test']['opt']['summary']['account_return'],True)}。",'',
        f"**2026 年锁定配置**　{c.label()}。反弹需 {votes} 项确认，新买时总仓位上限 {target}%，"
        f"持有 {period} 个交易日。个股独立风险达到 {risk*100:.0f} 分且预计净亏损达到 {pct(stop)} 才提前退出。",'',
        '各账户初始 10 万元，最多持有 5 只。收盘后冻结预算，下一交易日收盘买入，按收盘卖出。'
        '连续账户保留跨年持仓和未执行委托，独立账户于 2026 年首日空仓重启。'
        '本轮训练未使用 2026 年标签，项目以往多次查看过该年表现。结果是时间隔离的历史模拟，仍有选择偏差。','',
        '选股采用上涨、震荡、下跌、反弹四种模型。为方便跨版本比较，收益归因保留常态、预警、弱势三组。'
        '前收盘低于沪深 300 的 60 日均线时计入弱势。其余日期中，前收盘低于 20 日均线、指数近 5 日下跌、'
        '近 5 日平均上涨家数占比低于 45% 三项满足至少两项计入预警，余下为常态。','',
        '[交互净值与每日机会](弱势反弹对比.html) · [逐日复利](每日滚动收益.csv) · [月度损益](逐月复利.csv) · [年度资金](年度资金承接.csv)','']
    performance(lines,data)
    diagnostics(lines,data)
    checks(lines,data)
    development(lines,data,lock)
    path = root/'弱势反弹滚动复核.md'
    path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(path)
