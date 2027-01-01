"""龙头趋势研究的可复核账户、候选和逐笔决策。"""
from statistics import median

from analysis.leader_trend import Setting
from scripts.backfill_reversal import load
from scripts.compound_report import series, monthly, window_stats, concentration
from scripts.cycle_report import pct, table
from scripts.leader_chart import render
from scripts.rotation_report import PAIRS, stats
from scripts.validate_reversal import _csv


VERSIONS = {'base':'机器学习＋大盘过滤','opt':'龙头与趋势'}


def write_files(root,data,lock):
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
                trades.append(head+[t.get(key) for key in ('signal','code','buy','entry','qty','sell','exit',
                              'delayed','basis','fees','pnl','net','industry','evidence','exit_reason','trigger_day',
                              'base_period','extended')])
    _csv(root/'每日滚动收益.csv','账户 版本 日期 上日权益元 当日权益元 现金元 持股数 仓位 当日收益 净值 累计收益 回撤 近20日 近60日 近120日 近242日',daily)
    _csv(root/'逐月复利.csv','账户 版本 月份 期初权益元 期末权益元 月收益率 累计收益率',months)
    _csv(root/'年度资金承接.csv','账户 版本 年度 期初权益元 期末权益元 平仓数 盈利数 胜率 年度收益率 年内最大回撤 平均仓位 已实现净损益元 浮盈变动元',annual)
    _csv(root/'滚动窗口.csv','账户 版本 交易日窗口 样本个数 正收益占比 中位数 最弱 最强',windows)
    _csv(root/'逐笔平仓.csv','账户 版本 信号日 代码 买入日 买价 股数 卖出日 卖价 受阻延期天数 含费成本元 费用元 净损益元 单笔收益率 行业 信号依据 卖出原因 触发日 新版原持有期 批准延持天数',trades)
    _csv(root/'机会排名.csv','信号日 代码 行业 原排名 新排名 龙头分 行业持续分 连强天数 暂停新买 次日拟买预算元 沪深300 均线60 原持有期 方案',
         ([d['day'],x['code'],x['industry'],x['original'],i,x['leader'],x['persistence'],x['streak'],
           d['paused'],x['amount'],d['index'],d['ma60'],d['period'],d['policy']]
          for d in data['days'] for i,x in enumerate(d['candidates'],1)))
    _csv(root/'持仓决策.csv','账户 决策日 代码 决策 原因',
         ([name,d['day'],x['code'],x['action'],x['reason']] for k,name in PAIRS.items()
          for d,events in zip(data[k]['opt']['curve'],data[k]['opt']['daily_events'],strict=True) for x in events))
    _csv(root/'启动日检验.csv','首日 机器学习加大盘过滤 龙头与趋势',
         ([s['day'],s['base'],s['opt']] for s in data['starts']))
    if data.get('rank_only'):
        _csv(root/'滚动选参.csv','训练末日 生效期 沿用排序',
             ([s['train_end'],s['effective'] if s['effective']!='2026Q1' else '2026全年',s['config']['ranking']]
              for s in data['steps']))
        return
    _csv(root/'买点配对.csv','账户 买入日 代码 分类 重排卖出日 重排股数 重排损益元 全开卖出日 全开股数 全开损益元',
         ([name]+[r[v] for v in ('buy','code','group','rank_sell','rank_qty','rank_pnl','full_sell','full_qty','full_pnl')]
          for k,name in PAIRS.items() for r in data['matched'][k]))
    _csv(root/'滚动选参.csv','训练末日 生效期 配置 合格数 累计收益 最大回撤 稳健评分',
         ([s['train_end'],s['effective'] if s['effective']!='2026Q1' else '2026全年',Setting(**s['config']).label(),
           s['eligible'],*[(s['metrics'] or {}).get(k) for k in ('ret','dd','score')]] for s in lock['steps']))
    _csv(root/'开发期对比.csv','配置 合格 平仓数 收益 压力收益 最大回撤 盈利季度 剔除最佳季度后收益 相邻收益中位数 初评分 稳健分',
         ([Setting(**r['config']).label()]+[r['metrics'][k] for k in
           ('eligible','n','ret','stress','dd','positive','without_best','neighbor','raw','score')]
          for r in sorted(lock['trials'],key=lambda r:-r['metrics']['score'])))
    _csv(root/'分项年度.csv','账户 启用项 年度 平仓数 胜率 年度收益率 年内最大回撤 期初权益元 期末权益元',
         ([PAIRS[k],name]+[a[v] for v in ('year','n','win_rate','account_return','max_dd','start_value','end_value')]
          for k,groups in data['parts_annual'].items() for name,years in groups.items() for a in years))


def effects(lines,data):
    lines.extend(['## 分拆选股和退出规则','',
        '不重新选参。排序同时包括龙头和行业两项。不含排序的对照按原机器学习榜成交。'
        '排序与跟踪是看过结果后补做的关闭延持对照。'
        '所有组合沿用原大盘、宽度和预算限制，分别独立计算资金与持仓。'])
    rows = []
    for k,label in PAIRS.items():
        for name,s in [('基准',data[k]['base']['summary']),*data['parts'][k].items(),('全开',data[k]['opt']['summary'])]:
            rows.append([label,*stats(name,s)])
    table(lines,'账户 启用项 平仓 胜率 复合收益 最大回撤 平均仓位 费用元 损益元 期末元',rows)
    lines.extend(['按买入日和代码配对，仅重排与四项全开之间的损益差可按下表相加。'
        '共同买入也会因现金余额而改变股数。两边各自买入的交易包括同一股票在不同日期成交的情况。'
        '买点变化受持仓名额、预算、相关性和整手约束共同影响，无法全部归因于单项规则。'])
    rows = []
    for k,label in PAIRS.items():
        for group in ('共同买入','仅重排买入','仅全开买入'):
            matched = [r for r in data['matched'][k] if r['group']==group]
            x,y = [sum(r[v] for r in matched) for v in ('rank_pnl','full_pnl')]
            rows.append([label,group,len(matched),f'{x:+,.2f}',f'{y:+,.2f}',f'{y-x:+,.2f}'])
    table(lines,'账户 买点 笔数 仅重排损益元 全开损益元 全开减重排元',rows)
    rows = []
    for k,label in PAIRS.items():
        t = data[k]['opt']['trades']
        ex = [x for x in t if x['extended']]
        tr = [x for x in t if x['exit_reason']=='趋势回撤']
        rows.append([label,len(ex),sum(x['extended'] for x in ex),len(tr),
                     len([x for x in tr if x['extended']]),sum(x['delayed'] for x in t)])
    lines.extend(['按已平仓交易统计。延持与回撤退出可以发生在同一笔持仓。'])
    table(lines,'账户 有延持笔数 累计延持天数 趋势退出笔数 其中曾延持 受阻延期天数',rows)


def robustness(lines,data):
    lines.extend(['## 滚动窗口和稳定性','',
        '用各日权益除以窗口开始前的权益再减一。窗口相互重叠，空仓也计入。'])
    table(lines,'账户 版本 天数 窗口数 正收益占比 中位收益 最低 最高',
          ([label,name,n,w[0],pct(w[1]),*[pct(x,True) for x in w[2:]]]
           for k,label in PAIRS.items() for v,name in VERSIONS.items() for n in (20,60,120,242)
           for w in [window_stats(data[k][v],n)] if w[0]>1))
    lines.extend(['往返成本提至 0.50% 后重新成交。前五笔盈利占全部正损益的比例及扣除后损益按常规成本计算，'
                  '仅从账上扣除，未模拟少做这些交易后的换股。'])
    table(lines,'账户 版本 高成本收益 高成本回撤 前五盈利占比 扣除后损益元',
          ([label,name,pct(s['account_return'],True),pct(s['max_dd']),pct(top),f'{remaining:+,.2f}']
           for k,label in PAIRS.items() for v,name in VERSIONS.items() for s in [data['stress'][k][v]]
           for top,remaining in [concentration(data[k][v])]))
    lines.extend(['2026 年前 15 个交易日依次空仓启动，统一算至年末。各窗口包含相同的后续行情。'])
    table(lines,'方案 盈利起点数 中位收益 最差 最好',
          ([name,sum(v>0 for v in values),pct(median(values),True),pct(min(values),True),pct(max(values),True)]
           for key,name in VERSIONS.items() for values in [[r[key] for r in data['starts']]]))
    lines.extend(['对全开减基准的每日对数收益差，以 20 个交易日为块循环重抽样 5,000 次。'
        '单位为基点/日。区间含零时，没有足够证据表明存在稳定超额。未校正多次试验。'])
    table(lines,'账户 日均差 95%下限 95%上限',
          ([PAIRS[k],*[f"{s[v]:+.3f}" for v in ('mean','low','high')]] for k,s in data['paired'].items()))


def method(lines,data,lock):
    lines.extend(['## 选择和执行','',
        '使用本地沪深主板和创业板历史行情，按当日风险警示、行业、资金流及交易状态处理。2022 年数据仅预热。'
        '2023 年沿用原账本建立训练历史，2024–2025 年从上季末向前取全部已完成季度，选下一季配置。'
        '2026 年固定 2025 年末的模型、选股和退出参数，行情与候选按交易日更新。'
        '训练标签截止 '+data['training'][-1]['label_end']+'。每笔交易使用信号日参数，跨季不改已有持仓的规则。'])
    table(lines,'训练截至 生效期 配置 合格数',
          ([s['train_end'],s['effective'] if s['effective']!='2026Q1' else '2026全年',
            Setting(**s['config']).label(),s['eligible']] for s in lock['steps']))
    lines.extend([
        f"2023–2025 年按季滚动，原账户收益 {pct(lock['base'][-1]['nav']-1,True)}，"
        f"增强账户收益 {pct(lock['dev'][-1]['nav']-1,True)}。开发表内每个配置从头固定跑完，不能视作按季滚动的业绩。",'',
        '9 种股票重排 × 3 种延持上限（5、10、15 日）× 3 种跟踪回撤（5%、8%、12%）。'
        '先要求累计为正、平均每季至少平仓 3 笔、最大回撤不超过 30%。'
        '常规成本、高成本、剔除最佳季的年化对数收益分别加权 70%、20%、10%，减去最大回撤绝对值的四分之一。'
        '最终得分取本组 80% 和同排序下相邻一档参数得分中位数 20%。仅在没有合格组合时回退原方案。'
        '原方案单列对照，故合格不意味着优于基准。','',
        '保留原模型前 12 只候选、原持有期、市场宽度条件及沪深 300 收盘低于 60 日均线时暂停新买的规则。'
        '原模型按已成熟的第 1 至第 6 交易日收益分位训练，历史不足时沿用原有融合排序。'
        '龙头分由近 5、20 日收益、成交额、大单及特大单净流入率、距 20 日收盘高点的同行分位等权形成。'
        '行业分取剔除本股后同行近 5、20 日平均收益、上涨占比、净流入率的行业分位和近 20 日跑赢市场频率的均值。'
        '同行不足 10 只时向中性 0.5 收缩。连续跑赢天数另列展示。'
        '龙头优先按原名次、龙头分、行业分各占 50%、35%、15% 排序，同步走强则各占 40%、30%、30%。','',
        f"到期前一交易日收盘，持仓须可卖出、预计扣双边成本后的浮盈率严格高于 {data.get('min_gain',0.):.0%}，"
        '且复权收盘不低于 10 日均线才延长一天，每晚重评。买入后收盘峰值涨幅达到 5% 时启动跟踪，'
        '从峰值回撤超过阈值且跌破 5 日均线，优先于延持发出卖单，下一交易日收盘执行。'
        '停牌或涨停不买，停牌或跌停卖单顺延。','',
        '不加杠杆，单股预算 18%、行业 25%、现金预留 10%、波动风险预算 1.5%，每 100 股向下取整。'
        '往返费率 0.20%，内含固定卖方税 0.05%，每边佣金最低 5 元，另计单边滑点 0.05%。'
        '价格按前收参考价衔接，未模拟收盘排队、退市清算或分红实际到账。实际成交可能不同。','',
        '[开发期比较](开发期对比.csv) · [逐季参数](滚动选参.csv) · [机会排名](机会排名.csv) · '
        '[持仓决策](持仓决策.csv) · [逐笔平仓](逐笔平仓.csv) · [分项年度](分项年度.csv) · '
        '[买点配对](买点配对.csv) · [滚动窗口](滚动窗口.csv) · [启动日检验](启动日检验.csv)'])


def rank_export(root,data):
    if not data.get('rank_only') or any(t['extended'] or t['exit_reason']!='到期'
                                        for k in PAIRS for t in data[k]['opt']['trades']):
        raise ValueError('仅排序对照含有增强退出规则')
    export(root,data,None)
    if (root.parent/'review.json.gz').is_file():
        comparison(root.parent,data)


def comparison(root,rank):
    first = load(root/'review.json.gz')
    strict = load(root/'高盈利延持探索/review.json.gz')
    if any(first[k]['base']!=strict[k]['base'] or strict[k]['base']!=rank[k]['base']
           or strict['parts'][k]['排序']!=rank[k]['opt']['summary'] for k in PAIRS):
        raise ValueError('比较组来源不一致')
    cases = [('原基准',first,'base'),('四项全开',first,'opt'),('盈利超10%延持',strict,'opt'),('仅重排',rank,'opt')]
    lines = ['# 机器学习与大盘过滤 · 三组增强对照','',
             '四年滚动和 2026 年空仓重启的结果不同。首轮四项全开未跑赢基准。'
             '提高延持门槛后另做了两组探索。仅重排的累计收益最高，但 2026 年新买入的持仓合计亏损。'
             '没有证据表明这些改动能稳定提高未来收益。','',
             '10 万元起步，最多持仓 5 只，前收盘生成信号，下一交易日收盘买入，按收盘卖出。'
             '胜率按扣费后盈利平仓数计算。年度复利含空仓天数和未平仓市值，年内回撤从上年末权益重算。'
             '2023 年为初始化期，2024–2025 年逐季扩展训练，2026 年固定参数。'
             '历史研究已使用过 2026 年，后两组还看过首轮结果。所有成绩均为本地历史回放。','',
             '[首轮曲线](龙头趋势对比.html) · [提高延持门槛](高盈利延持探索/龙头趋势对比.html) · '
             '[仅重排曲线](仅排序探索/龙头趋势对比.html) · [仅重排逐日收益](仅排序探索/每日滚动收益.csv)','',
             '## 四年连续与 2026 年独立账户']
    table(lines,'账户 方案 平仓 胜率 复合收益 最大回撤 平均仓位 费用元 损益元 期末元',
          ([label,*stats(name,d[k][v]['summary'])] for k,label in PAIRS.items() for name,d,v in cases))
    lines.append('## 按年度承接资金')
    table(lines,'年度 方案 盈利笔数/平仓 胜率 滚动收益 年内最大回撤 年度损益元 年末权益元',
          ([y['year'],name,f"{y['wins']}/{y['n']}",pct(y['win_rate']),pct(y['account_return'],True),
            pct(y['max_dd']),f"{y['end_value']-y['start_value']:+,.2f}",f"{y['end_value']:,.2f}"]
           for i in range(4) for name,d,v in cases for y in [d['carry'][v]['annual'][i]]))
    lines.extend(['## 2026 年连续账户的收益来源','',
                  '跨年持仓按上年末估值结转，扣除已计入 2025 年的浮盈。新买入仅统计 2026 年成交的买单。'
                  '跨年持股会占用名额和本金，因此新买入的损益与独立空仓账户不同。'])
    rows = []
    for name,d,v in cases:
        r = d['carry'][v]
        y = r['annual'][-1]
        old = [t for t in r['trades'] if t['buy']<'2026'<=t['sell']]
        rolled = sum(t['pnl'] for t in old)+y['unrealized_change']
        fresh = sum(t['pnl'] for t in r['trades'] if t['buy']>='2026')
        if r['holdings'] or abs(rolled+fresh-y['end_value']+y['start_value'])>.01:
            raise ValueError('年末未清仓或跨年持仓对账不符')
        rows.append([name,len(old),f'{rolled:+,.2f}',f'{fresh:+,.2f}',f'{rolled+fresh:+,.2f}'])
    table(lines,'方案 跨年持仓数 跨年持仓当年损益元 当年新买损益元 2026年合计元',rows)
    lines.extend(['## 对交易成本与启动日的敏感性','',
                  '高成本以往返 0.50% 重跑。独立账户用年初前 15 个交易日分别从空仓启动，均计到年底。'])
    table(lines,'方案 高成本四年收益 高成本独立收益 独立盈利起点数 独立收益中位数',
          ([name,*[pct(d['stress'][k][v]['account_return'],True) for k in PAIRS],
            sum(x[v]>0 for x in d['starts']),pct(median(x[v] for x in d['starts']),True)] for name,d,v in cases))
    lines.extend(['[首轮方法与分项](龙头趋势滚动复核.md) · [延持门槛探索](高盈利延持探索/龙头趋势滚动复核.md) · '
                  '[仅重排与风险检验](仅排序探索/龙头趋势滚动复核.md)'])
    (root/'三组收益对照.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


def export(root,data,lock):
    gain = data.get('min_gain',0.)
    rank = data.get('rank_only',False)
    if not rank and (data['steps']!=lock['steps'] or gain!=lock.get('min_gain',0.)):
        raise ValueError('锁定记录与账户不一致')
    write_files(root,data,lock)
    scenario = '探索性复测，净盈利超过 10% 才延持' if gain else '初次锁参，净盈利才延持'
    if rank:
        scenario = '探索性复测，仅重排候选，原到期日卖出'
    render(root,data if rank else dict(data,selected=scenario+' · '+data['selected']))
    lines = ['# 龙头与趋势 · '+scenario,'',
             '2026 年未进入本轮模型训练和季度选参。此前研究已看过这一年，并据此提出过大盘过滤。'
             +('本组在查看全开结果后单列，仅用于探索。' if rank or gain else '本组为时间隔离的历史复演。'),
             '',f"**2026 年配置**　{data['selected']}。",'',
             '两个版本各以 10 万元起步，持仓最多 5 只。信号日收盘后冻结预算，次日收盘买入，收盘卖出。'
             '资金和持仓逐日承接，年末不强平。年收益以年末权益除以上年末权益减一计算，含空仓与浮盈变化。'
             '胜率为按平仓日归属、扣费后盈利笔数占平仓总笔数的比例。年内回撤从年初权益重算，全期回撤跨年延续。'
             '独立账户 2026 年重置本金、持仓和委托，另计收益。','',
             '[交互曲线](龙头趋势对比.html) · [每日滚动收益](每日滚动收益.csv) · '
             '[月度复利](逐月复利.csv) · [年度资金](年度资金承接.csv)','',
             '## 账户对比']
    table(lines,'账户 方案 平仓 胜率 复合收益 最大回撤 平均仓位 费用元 损益元 期末元',
          ([label,*stats(name,data[k][v]['summary'])] for k,label in PAIRS.items() for v,name in VERSIONS.items()))
    lines.extend(['## 连续账户年度结果'])
    table(lines,'年度 方案 平仓 胜率 年度滚动收益 年内最大回撤 年初权益元 年末权益元 年度损益元',
          ([a['year'],name,a['n'],pct(a['win_rate']),pct(a['account_return'],True),pct(a['max_dd']),
            f"{a['start_value']:,.2f}",f"{a['end_value']:,.2f}",f"{a['end_value']-a['start_value']:+,.2f}"]
           for i in range(4) for v,name in VERSIONS.items() for a in [data['carry'][v]['annual'][i]]))
    days = [d for d in data['days'] if d['day']>='2026']
    active = [d for d in days if not d['paused']]
    if active:
        lines.extend([f"2026 年 {len(days)} 个交易日中有 {len(active)} 天允许新开仓，最后一天为 {active[-1]['day']}。"
                      '此后仍计入剩余持仓损益和空仓日。',''])
    if not rank:
        effects(lines,data)
    robustness(lines,data)
    if rank:
        lines.extend(['## 对照来源','',
            '沿用净盈利超过 10% 才延持这组探索的季度选股参数，关闭延持和趋势提前卖出。'
            '这是该组已记录的排序分项，未另行调参。其余交易约束、费用和资金管理与原机器学习大盘过滤账本相同。'
            '2023 年沿用原模型，2024 年起逐季更换重排参数，2026 年全年冻结。'
            '比较多个分项后再挑选回报较高的路径可能高估表现。','',
            '[上级探索报告](../高盈利延持探索/龙头趋势滚动复核.md) · [逐季排序](滚动选参.csv) · '
            '[机会排名](机会排名.csv) · [持仓决策](持仓决策.csv) · [逐笔平仓](逐笔平仓.csv) · '
            '[窗口统计](滚动窗口.csv) · [启动日检验](启动日检验.csv)'])
    else:
        method(lines,data,lock)
    path = root/'龙头趋势滚动复核.md'
    path.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(path)
