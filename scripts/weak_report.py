"""弱市防守的逐日资金、分市场表现和增强项拆分。"""
from statistics import median

from analysis.weak_market import Plan, CAPS, STOPS, RANKINGS
from scripts.backfill_reversal import load
from scripts.compound_report import series, window_stats, monthly
from scripts.cycle_report import pct, table
from scripts.leader_chart import render
from scripts.rotation_report import PAIRS, stats
from scripts.validate_reversal import _csv


VERSIONS = {'base':'龙头＋行业重排','opt':'弱市防守'}


def versions(data):
    if data.get('payoff'):
        return dict(VERSIONS,opt='盈亏比与动态预算')
    return dict(VERSIONS,opt='弱势反弹') if data.get('rebound') else VERSIONS


def ledgers(data):
    for k,label in PAIRS.items():
        for v,name in versions(data).items():
            yield k,v,[label,name],data[k][v]


def write_files(root,data,lock,plan_type=Plan):
    days = {d['day']:d for d in data['days']}
    accounts = list(ledgers(data))
    _csv(root/'每日滚动收益.csv','账户 版本 日期 上日权益元 当日权益元 现金元 持股数 仓位 当日收益 净值 累计收益 回撤 近20日 近60日 近120日 近242日 前收状态',
         (head+row+[days[row[0]]['prior_state']] for _,_,head,r in accounts for row in series(r)))
    _csv(root/'逐月复利.csv','账户 版本 月份 期初权益元 期末权益元 月收益率 累计收益率',
         (head+list(row) for _,_,head,r in accounts for row in monthly(r)))
    _csv(root/'年度资金承接.csv','账户 版本 年度 期初权益元 期末权益元 平仓数 盈利数 胜率 年度收益率 年内最大回撤 平均仓位 已实现净损益元 浮盈变动元',
         (head+[a[f] for f in ('year','start_value','end_value','n','wins','win_rate','account_return','max_dd',
                               'capital_utilization','realized_pnl','unrealized_change')]
          for _,_,head,r in accounts for a in r['annual']))
    _csv(root/'滚动窗口.csv','账户 版本 交易日窗口 样本个数 正收益占比 中位数 最弱 最强',
         (head+[n,*window_stats(r,n)] for _,_,head,r in accounts for n in (20,60,120,242)))
    _csv(root/'逐笔平仓.csv','账户 版本 信号日 代码 行业 买入日 买价 股数 卖出日 卖价 原定持有期 受阻延期天数 含费成本元 费用元 净损益元 单笔收益率 卖出原因 提前退出触发日',
         (head+[t[f] for f in ('signal','code','industry','buy','entry','qty','sell','exit')]
          +[t.get('base_period',days[t['signal']]['period'])]+[t.get(f) for f in ('delayed','basis','fees','pnl','net','exit_reason','trigger_day')]
          for _,_,head,r in accounts for t in sorted(r['trades'],key=lambda x:x['sell'])))
    _csv(root/'持仓决策.csv','账户 决策日 代码 计划 原因 当日收盘状态 目标仓位百分数 亏损阈值',
         ([label,d['day'],e['code'],e['action'],e['reason'],f['state'],
           data[k]['opt']['budgets'][i]['target'] if data.get('payoff') else f['target'],f['stop']]
          for k,label in PAIRS.items()
          for i,(d,events) in enumerate(zip(data[k]['opt']['curve'],data[k]['opt']['daily_events'],strict=True))
          for f in [days[d['day']]] for e in events))
    _csv(root/'机会排名.csv','信号日 代码 行业 原龙头行业排名 新排名 龙头分 行业持续分 5日超额 20日超额 相对强度 暂停新买 连续账户次日拟买元',
         ([d['day'],x['code'],x['industry'],x['original'],i,x['leader'],x['persistence'],x['excess5'],
           x['excess20'],x['strength'],d['paused'],x['amount']]
          for d in data['days'] for i,x in enumerate(d['candidates'],1)))
    _csv(root/'每日预警.csv','日期 今日收益归属 收盘状态 沪深300 均线20 均线60 指数5日涨跌 指数20日涨跌 五日平均上涨占比 近20日上涨占比 '
         '次日目标仓位百分数 亏损阈值 暂停新买 计划持有期 规则',
         ([d[f] for f in ('day','prior_state','state','index','ma20','ma60','ret5','ret20','breadth5','breadth20',
                          'target','stop','paused','period','policy')] for d in data['days']))
    _csv(root/'分市场损益.csv','账户 版本 区间 前收状态 交易日 期初有仓日 平均期初仓位 状态日复合收益 损益元',
         (head+[year,s,x['days'],x['active'],x['exposure'],x['factor']-1,x['pnl']]
          for k,v,head,_ in accounts for year,group in data['states'][k][v].items() for s,x in group.items()))
    _csv(root/'开发期对比.csv','配置 合格 平仓数 总收益 弱势收益 高成本收益 高成本弱势收益 最大回撤 剔除最佳季度后收益 初评分 稳健分',
         ([plan_type(**s['plan']).label()]+[s['metrics'][f] for f in ('eligible','n','ret','weak','stress','stress_weak',
            'dd','without_best','raw','score')] for s in sorted(lock['trials'],key=lambda t:-t['metrics']['score'])))
    _csv(root/'滚动选参.csv','训练截至 生效期 规则 合格数 累计收益 弱势收益 最大回撤 稳健分',
         ([s['train_end'],s['effective'] if s['effective']!='2026Q1' else '2026全年',plan_type(**s['plan']).label(),
           s['eligible'],*[(s['metrics'] or {}).get(f) for f in ('ret','weak','dd','score')]] for s in lock['steps']))
    _csv(root/'启动日检验.csv','首日 原版收益 新版收益 原版弱势收益 新版弱势收益',
         ([r[f] for f in ('day','base','opt','base_weak','opt_weak')] for r in data['starts']))


def downside(report,days):
    """只用于事后分解，无订单或选参调用。"""
    aligned = days[-len(report['curve']):]
    rows = {side:dict(count=0,held=0,growth=1.) for side in ('反弹','下跌或持平')}
    index = days[-len(aligned)-1]['index'] if len(days)>len(aligned) else None
    nav,weight = 1.,0.
    for d,p in zip(aligned,report['curve'],strict=True):
        if p['day']!=d['day']:
            raise ValueError('指数归因日历不符')
        if d['day']>='2026' and d['prior_state']=='弱势':
            row = rows['反弹' if d['index']>index else '下跌或持平']
            row['count'] += 1
            row['held'] += int(weight>0)
            row['growth'] *= p['nav']/nav
        index,nav,weight = d['index'],p['nav'],p['exposure']
    return rows


def performance(lines,data):
    lines.append('## 同本金比较')
    table(lines,'账户 方案 平仓 胜率 复合收益 最大回撤 平均仓位 费用元 净收益元 最终资产元',
          ([head[0],*stats(head[1],r['summary'])] for _,_,head,r in ledgers(data)))
    lines.extend(['## 连续账户按年结算','',
        '资金与在途委托跨年承接。按平仓日期计算扣费后盈利比例，年末持仓按市值计入，年度收益以年末权益除以上年末权益减一。'
        '年内最大回撤从当年起始权益重算，总回撤保留跨年的历史高点。'])
    table(lines,'年度 方案 盈利/平仓 胜率 年度滚动收益 年内最大回撤 年初权益元 年末权益元 年度损益元',
          ([y['year'],name,f"{y['wins']}/{y['n']}",pct(y['win_rate']),pct(y['account_return'],True),
            pct(y['max_dd']),f"{y['start_value']:,.2f}",f"{y['end_value']:,.2f}",f"{y['end_value']-y['start_value']:+,.2f}"]
           for i in range(4) for v,name in versions(data).items() for y in [data['carry'][v]['annual'][i]]))
    lines.extend(['## 弱势日的账户表现','',
        '前一交易日沪深 300 收盘低于 60 日均线，次日计入弱势日。将这些交易日的账户净值变动逐日复合。'
        '无持仓日也纳入计算。平均仓位取期初持仓市值占比。金额为各日净损益相加，受账户规模变化影响。'])
    table(lines,'账户 年份 方案 弱势天数 有仓天数 平均仓位 弱势日复利 弱势日损益元',
          ([label,y,name,x['days'],x['active'],pct(x['exposure']),pct(x['factor']-1,True),f"{x['pnl']:+,.2f}"]
           for k,label in PAIRS.items() for y in (['2023','2024','2025','2026','合计'] if k=='carry' else ['2026'])
           for v,name in versions(data).items() for x in [data['states'][k][v][y]['弱势']]))
    lines.extend(['## 2026 年复合收益来源','',
        '按前一收盘的常态、预警和弱势拆分，三个阶段的回报应连乘。下表后两列再将弱势日按当日指数涨跌拆开，'
        '当日涨跌仅用于事后解释，不用于生成交易指令。'])
    rows = []
    for k,v,head,r in ledgers(data):
        states = data['states'][k][v]['2026']
        moves = downside(r,data['days'])
        if abs(moves['反弹']['growth']*moves['下跌或持平']['growth']-states['弱势']['factor'])>1e-9:
            raise ValueError('弱势日涨跌分解未还原净值')
        rows.append(head+[pct(states[s]['factor']-1,True) for s in ('常态','预警','弱势')]
                    +[pct(t['growth']-1,True) for t in moves.values()])
    table(lines,'账户 方案 常态日 预警日 弱势日 其中指数反弹日 其中指数下跌或持平日',rows)
    rows = []
    for v,name in versions(data).items():
        r = data['carry'][v]
        y = r['annual'][-1]
        old = [t for t in r['trades'] if t['buy']<'2026'<=t['sell']]
        carried = sum(t['buy']<'2026' for t in r['holdings'])
        floating = sum(t['pnl'] for t in r['holdings'] if t['buy']>='2026')
        prior = sum(t['pnl'] for t in old)+y['unrealized_change']-floating
        fresh = sum(t['pnl'] for t in r['trades'] if t['buy']>='2026')+floating
        if abs(prior+fresh-y['end_value']+y['start_value'])>.01:
            raise ValueError('跨年损益无法核对')
        rows.append([name,len(old)+carried,f'{prior:+,.2f}',f'{fresh:+,.2f}',f'{prior+fresh:+,.2f}'])
    lines.append('跨年贡献已扣除上年末计入权益的浮盈。当年新买包含年末浮动损益，受持仓名额和可用资金影响。')
    table(lines,'连续账户 跨年持仓数 跨年股年内损益元 当年新买损益元 2026年合计元',rows)


def checks(lines,data):
    rebound = data.get('rebound')
    reasons = ('到期','个股独立风险') if rebound else ('到期','亏损退出','主动降仓')
    explanation = ('仅反弹使用原榜及原到期规则，反弹新开仓按所选反弹持有期退出。关闭反弹则不放宽原来的指数过滤。'
                   if rebound else '仅降仓保留基准排序和到期日，关闭降仓则保留超额排序和亏损退出。')
    if data.get('payoff'):
        reasons = ('到期',)
        explanation = ('仅反弹延续保留原榜，开启通过延续概率和反弹条件的新买机会。关闭反弹延续时沿用原版指数过滤。'
                       '动态风险预算只约束新买，保留原有卖出期限。')
    lines.extend(['## 单项与组合','',
        '同一个季度配置下分别启用一项、关闭一项或三项全开。'+explanation+
        '每条路径独立模拟可用资金和持仓名额，收益差不能直接相加。'])
    rows = []
    for k,label in PAIRS.items():
        for name,s in [('原版',dict(data[k]['base'],states=data['states'][k]['base'])),*data['parts'][k].items(),
                       ('三项全开',dict(data[k]['opt'],states=data['states'][k]['opt']))]:
            a = s['summary']
            rows.append([label,name,pct(a['win_rate']),pct(a['account_return'],True),pct(a['max_dd']),
                         pct(s['annual'][-1]['account_return'],True),pct(s['states']['2026']['弱势']['factor']-1,True)])
    table(lines,'账户 项目 全期胜率 全期收益 全期最大回撤 2026全年收益 2026弱势日复利',rows)
    rows = []
    for k,label in PAIRS.items():
        for y in data[k]['opt']['annual']:
            trades = [t for t in data[k]['opt']['trades'] if t['sell'].startswith(y['year'])]
            counts = [sum(t['exit_reason']==s for t in trades) for s in reasons]
            if sum(counts)!=len(trades):
                raise ValueError('存在未分类退出原因')
            rows.append([label,y['year'],*counts,sum(t['delayed']>0 for t in trades)])
    lines.append('实际卖出原因按成交日统计。受阻顺延另列，属于前三类交易的一部分。')
    table(lines,'账户 年份 '+' '.join(reasons)+' 卖出受阻笔数',rows)
    lines.extend(['## 成本、启动日与不确定性','',
        '往返成本由 0.20% 提到 0.50% 重新回放，保持模型及每季规则。'])
    table(lines,'账户 版本 高成本收益 高成本弱势日复利 高成本最大回撤',
          (head+[pct(s['account_return'],True),pct(s['weak'],True),pct(s['max_dd'])]
           for k,v,head,_ in ledgers(data) for s in [data['stress'][k][v]]))
    starts = data['starts']
    lines.extend([f"从 2026 年最初 {len(starts)} 个交易日分别以 10 万元空仓起步，均估值至年末。"
                  f"新版有 {sum(x['opt']>x['base'] for x in starts)} 个起点全年胜过原版，"
                  f"按弱势日复利单独比较，有 {sum(x['opt_weak']>x['base_weak'] for x in starts)} 个起点高于原版。"
                  '各起点后续行情高度重合。'])
    table(lines,'版本 盈利起点数 收益中位数 最低 最高 弱势日收益中位数',
          ([name,sum(x>0 for x in values),pct(median(values),True),pct(min(values),True),pct(max(values),True),
            pct(median(x[k+'_weak'] for x in starts),True)]
           for k,name in versions(data).items() for values in [[x[k] for x in starts]]))
    lines.append('按 20 个交易日循环分块重抽样 5,000 次，检查全样本日对数收益差。单位为基点/日，区间未校正多次试验。')
    table(lines,'账户 日均差 95%下限 95%上限',
          ([PAIRS[k],*[f"{s[f]:+.3f}" for f in ('mean','low','high')]] for k,s in data['paired'].items()))


def method(root,lines,lock):
    lines.extend(['## 开发期选参','',
        '使用原方案本地沪深主板和创业板行情归档及当时的行业分类。2022 年末仅供预热，'
        '2023 年按基准运行并收集第一年数据。2024 年起每季只看到上季末，沿用原模型和原 12 只候选。'
        '2026 年全年固定 2025 年末确定的模型与规则。历史行情会逐日更新，风险阈值按当日收盘应用到全部持仓。'])
    progress = [['原龙头行业重排',pct(lock['base'][-1]['nav']-1,True),pct(lock['base'][-1]['weak_nav']-1,True)]]
    initial = root/'initial_96.json.gz'
    if initial.exists():
        old = load(initial)
        if old['inputs']==lock['inputs'] and old['base']==lock['base']:
            progress.append(['初版96组',pct(old['dev'][-1]['nav']-1,True),pct(old['dev'][-1]['weak_nav']-1,True)])
    progress.append(['扩展192组',pct(lock['dev'][-1]['nav']-1,True),pct(lock['dev'][-1]['weak_nav']-1,True)])
    table(lines,'2023–2025阶段 实际滚动收益 弱势日复利',progress)
    lines.extend(['初版 96 组用了四档仓位上限，扩展后增加四档有条件降仓。'
        '选参按单组规则的累积表现计算，按季更换规则的实际账户保留旧持仓和委托，表现可能显著不同。'
        '附表列出训练窗口内固定配置的比较，不能替代实际逐季复利。'])
    table(lines,'训练截至 生效期 配置 合格数',
          ([s['train_end'],s['effective'] if s['effective']!='2026Q1' else '2026全年',Plan(**s['plan']).label(),
            s['eligible']] for s in lock['steps']))
    lines.extend(['入选要求为累计收益正、平均每季至少平仓三次、最大回撤幅度不超过 30%。'
        '以常规和高成本下全期对数收益、剔除最佳季后的对数收益按 70%、20%、10% 折算成年化分数。'
        '另加两倍的弱势日对数收益贡献（常规与高成本按 80%、20% 加权，按全部观察年数折算），'
        '扣除最大回撤幅度的 40%。最后取自身得分 75% 加只改一项的其他组合得分中位数 25%。','',
        '## 交易规则','',
        '个股 5 日和 20 日复合收益减同期沪深 300 涨跌幅，分别除以 5 和 10 个百分点，再用双曲正切函数压缩。'
        '两项平均后换算为 0 至 1 分，与线性折算的原名次加权，同分保留原序。'])
    table(lines,'排序 保持前几名 常态超额权重 预警及弱势权重',
          ([k,n,pct(a),pct(b)] for k,(n,a,b) in RANKINGS.items() if k!='原榜'))
    lines.extend(['沪深 300 收盘低于 60 日均线时，原版和新版均暂停新买。其余日期里，'
        '低于 20 日均线、5 日指数收益为负、近 5 日平均上涨家数比例低于 45% 这三项满足至少两项就预警。'
        '余下为常态。预警不保证随后转弱。','',
        '亏损幅度为当晚持仓估价扣除预计卖出成本后相对含买费成本的损失比例。达到门槛才触发。'
        '先保留到期和已挂卖单，再处理亏损退出，最后按净收益从低到高整只卖出以压低超额仓位。'
        '目标按信号日估值计算，次日价格、停牌或跌停可能让实际仓位偏离。'])
    table(lines,'亏损退出 常态 预警 弱势',([k,*[pct(x) if x else '关闭' for x in v]] for k,v in STOPS.items() if k!='关闭'))
    table(lines,'仓位方案 预警上限 弱势上限',([k,f'{a}%',f'{b}%'] for k,(a,b) in CAPS.items() if k!='关闭'))
    lines.extend(['临界两档还要求指数不超过 60 日均线的 102% 且 5 日下跌。广度恶化要求近 20 日累计上涨的'
        '个股占比低于 40%。快速下行要求 5 日指数下跌且 5 日平均上涨家数占比低于 40%。'
        '未满足附加条件时上限为 90%，不再主动降仓。原有风险限制仍可进一步压低买入预算。','',
        '单股预算 18%、单行业 25%、风险预算 1.5%，100 股一手。固定往返成本含卖方税费 0.05%，'
        '单边最低佣金 5 元，另计单边滑点 0.05%。涨停或停牌不买，跌停或停牌卖单顺延。'
        '不提前使用待卖资金，不加杠杆。按前收参考价处理除权，未模拟收盘排队、退市清算及分红实际到账。','',
        '[开发期对比](开发期对比.csv) · [滚动选参](滚动选参.csv) · [每日预警](每日预警.csv) · '
        '[候选与预算](机会排名.csv) · [持仓决策](持仓决策.csv) · [逐笔平仓](逐笔平仓.csv) · '
        '[启动日](启动日检验.csv) · [分市场损益](分市场损益.csv) · [滚动窗口](滚动窗口.csv)'])


def export(root,data,lock):
    if lock['steps']!=data['steps'] or lock['days']!=data['days'][:len(lock['days'])]:
        raise ValueError('开发和验证归档不一致')
    write_files(root,data,lock)
    render(root,data)
    old,new = [data['states']['carry'][v]['2026']['弱势'] for v in VERSIONS]
    lines = ['# 龙头行业重排与弱市防守','',
             f"2026 年连续账户共 {old['days']} 个弱势日。原版其中 {old['active']} 天有期初持仓，"
             f"弱势日复利为 {pct(old['factor']-1,True)}。新版有仓 {new['active']} 天，"
             f"弱势日复利为 {pct(new['factor']-1,True)}。"
             f"独立空仓起步的全年收益从 {pct(data['test']['base']['summary']['account_return'],True)} "
             f"变为 {pct(data['test']['opt']['summary']['account_return'],True)}。",'',
             '2026 年在本轮调参时隔离，但项目此前已多次研究这一年。两种账户均为历史复演。'
             '10 万元起步、最多同时持有 5 只。收盘得到信号，下一交易日收盘买入，到期或提前退出均按收盘成交。'
             '连续账户从 2023 年起跨年承接。独立账户 2026 年空仓启动，重新投入 10 万元且不继承挂单。','',
             f"**2026 年冻结规则**　{data['selected']}。",'',
             '[交互净值与信号](弱市防守对比.html) · [每日滚动收益](每日滚动收益.csv) · '
             '[逐月复利](逐月复利.csv) · [年度资金](年度资金承接.csv)','']
    performance(lines,data)
    checks(lines,data)
    method(root,lines,lock)
    path = root/'弱市防守滚动复核.md'
    path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(path)
