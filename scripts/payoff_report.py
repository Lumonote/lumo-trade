"""收益优先的季度选参、独立账户及两类预测复核。"""
from statistics import mean

from analysis.payoff_policy import BUDGET, OBJECTIVES, PAYOFF, RECOVERY, Rule, cold_metrics
from scripts.backfill_reversal import load
from scripts.compound_report import series
from scripts.cycle_report import pct, table
from scripts.leader_chart import render
from scripts.rebound_report import trades_by_signal
from scripts.validate_reversal import _csv
from scripts.weak_report import PAIRS, checks, ledgers, performance, write_files


def files(root,data,lock):
    write_files(root,data,lock,Rule)
    _csv(root/'模型训练.csv','模型 训练首日 最后信号 最晚标签 训练日数 样本数 预测首日 预测末日 冻结',
         ([r[k] for k in ('state','train_start','train_end','label_end','train_days','samples',
                           'predict_start','predict_end','frozen')] for r in data['models']))
    _csv(root/'期末持仓.csv','账户 方案 代码 买入日 股数 市值 浮动损益',
         (head+[t[k] for k in ('code','buy','qty','value','pnl')] for _,_,head,r in ledgers(data)
          for t in r['holdings']))
    _csv(root/'交易信号归因.csv','账户 信号日 行情阶段 代码 盈亏比 预期收益 买入日 卖出日 损益元',
         ([label,d['day'],d['phase'],x['code'],x['payoff']['ratio'] if x['payoff']['ready'] else None,
           x['payoff']['edge'] if x['payoff']['ready'] else None,t['buy'],t.get('sell'),t['pnl']]
          for k,label in PAIRS.items() for d,t,x in trades_by_signal(data,k)))
    _csv(root/'个股预测.csv','信号日 代码 排名 资格 预测就绪 五日胜率 盈利幅度 亏损幅度 预期盈亏比 净期望 最大不利幅度',
         ([d['day'],x['code'],i,x['eligible'],p['ready'],
           *[p[f] if p['ready'] else None for f in ('win','gain','loss','ratio','edge','mae')]]
          for d in data['days'] for i,x in enumerate(d['candidates'],1) for p in [x['payoff']]))
    _csv(root/'反弹与预算.csv','账户 信号日 阶段 延续概率 行业扩散 二次确认 指数波动率 近20日回撤 已缩减 总上限百分数 单股上限百分数 风险百分数 暂停新买 拟买金额',
         ([label,d['day'],d['phase'],r['prob'] if r['ready'] else None,r['diffusion'],r['confirm'],d['volatility'],
           b['dd'],b['cut'],b['target'],b['stock'],b['risk'],d['paused'],sum(x['amount'] for x in orders)]
          for k,label in PAIRS.items() for a in [data[k]['opt']]
          for d,b,orders in zip(data['days'][-len(a['curve']):],a['budgets'],a['daily_orders'],strict=True)
          for r in [d['recovery']]))
    _csv(root/'空仓开发账户.csv','方案 起步年度 季度 延后交易日 起步方式 统计截止 累计天数 复合收益 弱势收益',
         ([label,2023+i//4,1+i%4,offset,'年初兼首季' if i%4==0 and offset==0 else '年初' if i%4==0 else '季初',
           r['end'],sum(t['days'] for t in path[:j+1]),r['nav']-1,r['weak_nav']-1]
          for k,label in [('base','原版'),('opt','新版')] for key,path in lock['resets'][k].items()
          for i,offset in [map(int,key.split('+'))] for j,r in enumerate(path)))
    _csv(root/'滚动规则比较.csv','规则 入选 开发期复利 弱势复利 最大回撤 年初空仓中位数 最差年初空仓 末次配置',
         ([name,name==lock['winner'],x['dev'][-1]['nav']-1,x['dev'][-1]['weak_nav']-1,
           min(r['dd'] for r in x['dev']),c['cold_median'],c['cold_min'],Rule(**x['steps'][-1]['plan']).label()]
          for name,x in sorted(lock['rolling'].items(),key=lambda t:-t[1]['dev'][-1]['nav'])
          for c in [cold_metrics(x['resets'],12)]))
    _csv(root/'空仓选参.csv','配置 年初年化对数收益 年初弱势对数贡献 季初年化对数收益 季初弱势对数贡献 最差年初收益 盈利年初账户 年初账户数',
         ([Rule(**t['plan']).label(),*[t['metrics'][f] for f in ('cold','cold_weak','reset','reset_weak',
                                                               'cold_min','cold_wins','cold_count')]]
          for t in lock['trials']))


def diagnostics(lines,data):
    lines.extend(['## 2026 年预测检验','',
        '只用年内已走完 5 日窗口的信号。反弹延续指沪深 300 在入场后 5 次收盘至少 3 次高于入场收盘，且第 5 次仍然高于入场。'
        '个股预测为 5 日净收益，预测验证以 0.30% 估算往返费用及滑点。'
        '下表评估全部可观察标签，未过滤撮合限制。实际交易收益见账户表。'])
    days = {d['day']:d for d in data['days']}
    pairs = [(days[o['day']],o) for o in data['assessment']]
    def compare_group(label,group):
        subset = [(d['recovery']['prob'],o['continued']) for d,o in group
                  if d['recovery']['ready'] and o['continued'] is not None]
        if not subset:
            return [label,0,'—','—','—']
        return [label,len(subset),pct(mean(p for p,_ in subset)),pct(mean(y for _,y in subset)),
                f"{mean((p-y)**2 for p,y in subset):.4f}"]
    table(lines,'信号日 样本数 平均预测延续概率 实际延续比例 概率均方误差',
          [compare_group('全部',pairs),compare_group('反弹',[(d,o) for d,o in pairs if d['phase']=='反弹']),
           compare_group('反弹且允许新买',[(d,o) for d,o in pairs if d['phase']=='反弹' and not d['paused']])])
    rows = []
    for name,keep in [('原榜前三',lambda j,x:x['original']<=3),('新榜前三',lambda j,x:j<=3 and x['eligible']),
                      ('全部候选',lambda j,x:True)]:
        group = [(x['payoff'],o['stocks'][x['code']]) for d,o in pairs for j,x in enumerate(d['candidates'],1)
                 if x['code'] in o['stocks'] and keep(j,x) and x['payoff']['ready']]
        if group:
            rows.append([name,len(group),pct(mean(x['win'] for x,_ in group)),pct(mean(t['net']>0 for _,t in group)),
                         pct(mean(x['edge'] for x,_ in group),True),pct(mean(t['net'] for _,t in group),True),
                         pct(mean(x['mae'] for x,_ in group)),pct(mean(t['mae'] for _,t in group))])
    table(lines,'候选 股票样本 平均预测胜率 实际胜率 平均净期望 实际平均净收益 预测不利幅度 实际不利幅度',rows)
    lines.append('以下按 2026 年反弹信号实际买入并平仓的整笔损益统计。账户弱势日复利还含原有持仓，统计范围不同。')
    rows = []
    for k,label in PAIRS.items():
        trades = [t for d,t,_ in trades_by_signal(data,k) if d['phase']=='反弹' and d['day']>='2026']
        sold = [t for t in trades if t.get('sell')]
        r = data[k]['opt']
        rows.append([label,len(trades),len(sold),sum(t['pnl']>0 for t in sold),
                     f"{sum(t['pnl'] for t in sold):+,.2f}",f"{sum(t['pnl'] for t in trades if 'sell' not in t):+,.2f}",
                     sum(b['cut'] for b in r['budgets'][-242:])])
    table(lines,'账户 反弹开仓 已平仓 盈利笔数 平仓损益元 未平仓损益元 全年回撤缩减日数',rows)


def selection(lines,lock,data):
    lines.extend(['## 收益优先的开发期选择','',
        '初始资金 10 万元。2023 年运行原版并积累历史数据。2024 年起，分别比较每个季度、每半年和每年更新交易规则。'
        '两类预测器独立地按季度扩展训练，仅使用截至前一季末已结束的标签。2026 年的模型与交易规则均在 2025 年末锁定。','',
        '6 档反弹门槛、6 档个股预测权重和 5 档风险预算合计 180 组。每次对各配置按照当期前全部完整季度复算。'
        '连续账户须盈利，最大回撤幅度不超过 30%，平均每季平仓至少 3 笔。'
        '空仓账户在每年首日及延后 5、10 个交易日分别以 10 万元启动，最差收益不低于 −25%，合计对数收益为正。'
        '另在每一季首日独立启动，季末按收盘估值。截断当季后的模拟记录，所有空仓账户均重新计算持仓、资金、回撤和挂单。','',
        '前六种目标依次对连续收益、年初空仓、季初空仓、弱势日贡献与高成本收益的年化对数值加权。'
        '弱势取连续和年初空仓贡献的均值。第七种稳健目标取 40% 连续、40% 年初、20% 季初，各加入两倍弱势贡献，'
        '再加最差年初收益的 25%。其中连续项还考虑压力成本、剔除最佳季度和回撤。稳健分以 35% 相邻配置中位数平滑。'])
    table(lines,'目标 连续 年初空仓 季初空仓 弱势 高成本',([k,*[pct(x) for x in v]] for k,v in OBJECTIVES.items()))
    lines.extend([f"按 2023—2025 年实际滚动期末净值在 21 条路径中取最高，选中 **{lock['winner']}**。"
                  '此处存在多重比较偏差。固定参数按全开发期选取，单列用于检查重选参数与跨年持仓的影响。'])
    fixed = data['fixed']
    table(lines,'开发期账户 复合收益 弱势日复利 最大回撤',
          ([name,pct(r[-1]['nav']-1,True),pct(r[-1]['weak_nav']-1,True),pct(min(q['dd'] for q in r))]
           for name,r in [('原版',lock['base']),('最终滚动',lock['dev']),('事后固定最高',fixed['dev'])]))
    lines.append('开发期固定最高配置为 '+Rule(**fixed['plan']).label()+'。以下为该固定配置的 2026 结果。')
    table(lines,'固定对照 胜率 年度复利 弱势日复利 最大回撤 期末元',
          ([label,pct(y['win_rate']),pct(y['account_return'],True),pct(fixed[k]['states']['2026']['弱势']['factor']-1,True),
            pct(y['max_dd']),f"{y['end_value']:,.2f}"] for k,label in PAIRS.items() for y in [fixed[k]['annual'][-1]]))
    table(lines,'年度 方案 年初空仓 延后5日空仓 延后10日空仓',
          ([2023+i//4,label,*[pct(lock['resets'][v][f'{i}+{delay}'][-1]['nav']-1,True) for delay in (0,5,10)]]
           for i in (0,4,8) for v,label in [('base','原版'),('opt','最终滚动')]))
    table(lines,'观察截至 生效期 重选 合格组数 采用规则',
          ([s['train_end'],'2026全年' if s['effective']=='2026Q1' else s['effective'],
            '是' if s['updated'] else '沿用',s['eligible'],Rule(**s['plan']).label()] for s in lock['steps']))
    table(lines,'锁定模型 训练天数 样本数 最晚标签 首次预测',
          ([r['state'],r['train_days'],r['samples'],r['label_end'],r['predict_start']] for r in data['models'] if r['frozen']))


def method(lines,rule):
    prob,votes,confirm,diffusion,cap = RECOVERY[rule.recovery]
    normal,weak,scope,minimum = PAYOFF[rule.payoff]
    target,warning,low,dd,factor = BUDGET[rule.budget]
    lines.extend(['## 最终交易规则','',
        '沪深 300 在 60 日线下时，指数上涨、个股上涨面至少 55%、大单资金净流入占比改善、跌停家数减少或为零各计一票。'
        '指数上涨且至少三票视作反弹。行业扩散为有效成员至少 5 家的行业中等权上涨的比例。二次确认要求指数高于 5 日均线，近 3 日至少两次收涨且至少半数行业上涨。'
        '使用指数、行业扩散、资金变化、榜内相对强度及弱势交互项进行标准化逻辑回归，至少 40 个成熟信号日才训练。','',
        f"反弹新买至少 {votes} 票，模型延续概率至少 {pct(prob)}，行业扩散至少 {pct(diffusion)}，"
        f"{'要求' if confirm else '不强制'}二次确认。反弹总预算上限 {cap}%，计划持有 5 日。其余弱势日不买，"
        '非弱势沿用原版的指数过滤、宽度限制和交易期限。指数不低于 60 日均线时，低于 20 日均线、近 5 日指数下跌、近 5 日平均上涨面低于 45% 满足至少两项计为预警。','',
        '个股以 12 项榜内因子及波动、下行波动和相对大盘强度建模。用逻辑回归估计胜率，分别用岭回归估计盈利条件下收益、'
        '亏损条件下损失及收盘最大不利幅度。幅度标签按训练集第 99 分位截尾，预测向训练均值收缩 20%。'
        '净期望为胜率乘盈利幅度再减去亏损概率乘亏损幅度。盈亏比为盈利幅度除以亏损幅度。'
        '榜内新评分由净期望除以预计最大不利幅度的排名与盈亏比排名按 7 比 3 组合，不利幅度分母至少 0.5%。'
        f"与原榜混合时，新评分在非弱势占 {pct(normal)}，反弹占 {pct(weak)}。"
        +('不额外剔除候选。' if scope=='无' else f"正期望约束适用于{scope}，同时要求盈亏比至少 {minimum}。"),'',
        f"用 {pct(target)} 除以沪深 300 近 20 日日收益标准差，最高为 1。预警乘 {warning}，弱势乘 {low}，综合倍率最低 0.25。"
        f"各自账户近 20 个净值点的回撤达到 {pct(dd)} 时再乘 {factor}。缩放总仓位、单股 18% 上限和单笔 1.5% 风险额度。"
        '不强制卖出现有持仓。行业上限 25%，原风控及可用现金约束继续生效，实际持仓可能与目标上限不同。','',
        '本地沪深主板及创业板历史日线、资金及行业数据，2022 年末仅用于预热。100 股一手，往返费率 0.20% 含卖方税费 0.05%，'
        '单边最低佣金 5 元，另计单边滑点 0.05%。涨停或停牌不买，跌停或停牌卖出顺延。不借用未到账卖款。'
        '按前收参考价衔接估值，未模拟收盘排队、退市清算及分红到账。','',
        '[滚动规则比较](滚动规则比较.csv) · [参数比较](开发期对比.csv) · [逐季规则](滚动选参.csv) · '
        '[开发期空仓](空仓开发账户.csv) · [空仓选参](空仓选参.csv) · [启动日](启动日检验.csv) · [模型训练](模型训练.csv)','',
        '[日度风险预算](反弹与预算.csv) · [个股预测](个股预测.csv) · [交易归因](交易信号归因.csv) · '
        '[逐笔平仓](逐笔平仓.csv) · [期末持仓](期末持仓.csv) · [滚动窗口](滚动窗口.csv) · [分市场损益](分市场损益.csv)'])


def capacity(root,lines,lock):
    if not (root/'capacity.json.gz').exists():
        return
    data = load(root/'capacity.json.gz')
    trials = load(root/'capacity_lock.json.gz')
    if data['steps']!=trials['steps'] or trials['source']!=lock['steps']:
        raise ValueError('补充检验与首轮选参不匹配')
    labels = {'rolling':'逐年调整','fixed':'全期固定预算参数'}
    lines.extend(['## 补充检验 · 提高单股资金上限','',
        '这一组研究是在查看首轮 2026 年表现之后增加的，不能作为新的独立样本。选择只使用 2023—2025 数据，'
        '三项增强沿用首轮逐年选出的信号，另比较保持原榜及仅弱势时用增强规则。'
        '在各模式下组合 18%、20%、22.5%、25% 单股上限和 1.5%、2%、2.5%、3% 风险额度。总预算仍不超过 90%，不借款。'
        '每年选择满足年初空仓合计对数收益为正、最差起点至少 −25%、连续最大回撤幅度不超过 30% 的最高复利配置。'
        '固定对照将开发期选出的资金参数回用于全部年份，包含事后选择。2026 年空仓启动时二者交易完全相同。'])
    table(lines,'年份 模式 单股上限 单笔风险预算',
          ([year,mode,f'{stock}%',f'{risk}%'] for year,(mode,stock,risk) in enumerate(data['steps'],2023)))
    table(lines,'预算方案 账户 全期收益 2026胜率 2026复利 2026弱势日 2026最大回撤 期末资产元',
          ([name,label,pct(r['summary']['account_return'],True),pct(y['win_rate']),pct(y['account_return'],True),
            pct(item['states']['2026']['弱势']['factor']-1,True),pct(y['max_dd']),f"{y['end_value']:,.2f}"]
           for mode,name in labels.items() for k,label in PAIRS.items() for item in [data[mode][k]]
           for r in [item['book']] for y in [r['annual'][-1]]))
    _csv(root/'资金配置比较.csv','模式 单股上限百分数 风险额度百分数 开发期复合收益 弱势日复利 最大回撤 最差年初启动',
         ([*r['plan'],r['path'][-1]['nav']-1,r['path'][-1]['weak_nav']-1,min(q['dd'] for q in r['path']),
           cold_metrics(r['resets'],12)['cold_min']] for r in trials['trials']))
    _csv(root/'资金配置日账.csv','预算方案 账户 日期 上日权益元 当日权益元 现金元 持股数 仓位 当日收益 净值 累计收益 回撤 近20日 近60日 近120日 近242日',
         ([name,label]+row for mode,name in labels.items() for k,label in PAIRS.items()
          for row in series(data[mode][k]['book'])))
    lines.extend(['[资金配置开发期对比](资金配置比较.csv) · [补充检验每日账户](资金配置日账.csv)',''])


def comparison(root,lines,data):
    """只比较研究面板六个完整版本，样本外结果不回传选参。"""
    leader = root.parent/'leader_trend_20270101'
    other = {'首轮龙头趋势':leader,'高盈利延持':leader/'高盈利延持探索',
             '弱市防守':root.parent/'weak_review_20270101','弱势反弹':root.parent/'rebound_review_20270101'}
    if not all((folder/'review.json.gz').is_file() for folder in other.values()):
        return
    accounts = {'龙头＋行业重排':(data,'base'),'盈亏比与动态预算':(data,'opt')}
    for label,folder in other.items():
        accounts[label] = (load(folder/'review.json.gz'),'opt')
    rows = []
    for name,(source,version) in accounts.items():
        r = source['carry'][version]
        start = source['test'][version]
        if any([x['day'] for x in report['curve']]!=[x['day'] for x in data[k]['base']['curve']]
               or report['summary']['max_positions']>5 or report['annual'][0]['start_value']!=100000
               for k,report in [('carry',r),('test',start)]):
            raise ValueError('版本的交易日历、限仓或起始资金不一致')
        s = r['summary']
        rows.append((name,s['account_return'],s['win_rate'],s['max_dd'],s['end_value'],
                     r['annual'][-1]['account_return'],start['summary']['account_return']))
    rows.sort(key=lambda r:-r[1])
    lines.extend(['## 六个完整版本的四年收益排名','',
        f"四年累计收益最高的是 **{rows[0][0]}**，10 万元滚动至 **{rows[0][4]:,.2f} 元**。"
        '这是对六条已有历史路径的事后比较。两列 2026 年数据分别承接跨年持仓和用 10 万元空仓重启。'
        '最高收益只针对表内版本及这段历史，不代表未来表现。'])
    table(lines,'版本 四年复利 胜率 最大回撤 最终资产元 2026连续 2026空仓',
          ([name,pct(r,True),pct(w),pct(dd),f'{end:,.2f}',pct(carry,True),pct(start,True)]
           for name,r,w,dd,end,carry,start in rows))
    _csv(root/'六版收益排名.csv','版本 四年复利 胜率 最大回撤 最终资产元 2026连续 2026空仓',rows)


def export(root,data,lock):
    if (data['steps']!=lock['steps'] or data['days'][:len(lock['days'])]!=lock['days']
            or lock['dev']!=lock['rolling'][lock['winner']]['dev']):
        raise ValueError('开发与正式归档不一致')
    files(root,data,lock)
    render(root,data)
    lines = ['# 龙头行业重排 · 盈亏比与动态预算','',
             f"三项增强的锁定配置为 **{data['selected']}**。按 2023—2025 年滚动净值选出，2026 年不再调整模型或参数。"
             '本轮训练不使用 2026 年标签。项目此前多次查看过 2026 年，该年为按时间隔离的历史检验，仍可能有选择偏差。','',
             '每个账户以 10 万元启动，最多持有 5 只，信号收盘后确定，下一交易日收盘买入，到期收盘卖出。'
             '连续账户跨年保留持仓和未执行委托。2026 独立账户从该年首日空仓开始。','',
             '[交互净值与每日机会](盈亏比与动态预算对比.html) · [逐日滚动复利](每日滚动收益.csv) · '
             '[月度损益](逐月复利.csv) · [年度资金](年度资金承接.csv)','']
    comparison(root,lines,data)
    performance(lines,data)
    diagnostics(lines,data)
    checks(lines,data)
    selection(lines,lock,data)
    capacity(root,lines,lock)
    method(lines,Rule(**lock['steps'][-1]['plan']))
    path = root/'盈亏比与动态预算复核.md'
    path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(path)
