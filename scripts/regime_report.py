"""状态策略对账、年度复利、机会排序和风险归因。"""
from math import prod
from statistics import mean, median

from analysis.regime_rotation import EXTRA, SIZING, STATES, STYLES, Policy
from scripts.backfill_reversal import load
from scripts.compound_report import series, window_stats, monthly, concentration
from scripts.cycle_report import pct, table
from scripts.regime_chart import render
from scripts.rotation_report import stats
from scripts.validate_reversal import CAPITAL, _csv


PAIRS = {'carry':'四年连续','test':'2026年独立'}
VERSIONS = {'base':'机器学习＋大盘过滤','opt':'动态环境'}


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
                trades.append(head+[t[key] for key in ('signal','code','buy','entry','qty','sell','exit',
                              'delayed','basis','fees','pnl','net','industry','evidence','exit_reason')]+[t.get('trigger_day')])
    _csv(root/'每日滚动收益.csv','账户 版本 日期 上日权益元 当日权益元 现金元 持股数 仓位 当日收益 净值 累计收益 回撤 近20日 近60日 近120日 近242日',daily)
    _csv(root/'逐月复利.csv','账户 版本 月份 期初权益元 期末权益元 月收益率 累计收益率',months)
    _csv(root/'年度资金承接.csv','账户 版本 年度 期初权益元 期末权益元 平仓数 盈利数 胜率 年度收益率 年内最大回撤 平均仓位 已实现净损益元 浮盈变动元',annual)
    _csv(root/'滚动窗口.csv','账户 版本 交易日窗口 样本个数 正收益占比 中位数 最弱 最强',windows)
    _csv(root/'逐笔平仓.csv','账户 版本 信号日 代码 买入日 买价 股数 卖出日 卖价 延期天数 含费成本元 费用元 净损益元 单笔收益率 行业 信号依据 卖出原因 触发日',trades)
    _csv(root/'机会排名.csv','信号日 市场环境 策略 排名 代码 行业 次日拟买预算元 暂停新买',
         ([r['day'],r['state'],r['style'],i,x['code'],x['industry'],x['amount'],r['paused']]
          for r in data['days'] for i,x in enumerate(r['candidates'],1)))
    fields = ('day','state','style','policy','period','target','exposure','paused','index','ma20','ma60','ma120',
              'ret5','ret20','ret60','slope','breadth','breadth5','breadth20','limit_up','limit_down','turnover',
              'flow','concentration','coverage','count')
    _csv(root/'市场环境.csv','日期 状态 策略 参数 持有期 目标仓位百分数 实际仓位 暂停新买 沪深300 均线20 均线60 均线120 '
         '涨幅5 涨幅20 涨幅60 均线变化 上涨占比 五日平均占比 二十日上涨占比 涨停数 跌停数 成交额倍数 净流入占比 行业集中度 资金覆盖率 样本数 净流入领先行业',
         ([r[k] for k in fields]+['、'.join(r['leaders'])] for r in data['days']))
    _csv(root/'滚动选参.csv','训练末日 生效期 组合 合格数 累计收益 最大回撤 稳健评分',
         ([s['train_end'],s['effective'] if s['effective']!='2026Q1' else '2026全年',Policy(**s['plan']).label(),
           s['count'],*[(s['metrics'] or {}).get(k) for k in ('ret','dd','score')]] for s in lock['steps']))
    _csv(root/'开发期对比.csv','组合 合格 平仓数 收益 压力收益 最大回撤 盈利季度 剔除最佳季度后收益 初评分 稳健分',
         ([Policy(**v['config']).label()]+[v['stats'][k] for k in ('eligible','n','ret','stress','dd','positive','ex_best','raw','score')]
          for v in sorted(lock['trials'],key=lambda v:-v['stats']['score'])))
    _csv(root/'启动日检验.csv','首日 机器学习加大盘过滤 动态组合',
         ([s['day'],s['base'],s['opt']] for s in data['starts']))


def regimes(data,lines):
    lines.extend(['## 不同市场状态下的持仓与收益','',
                  '将收盘确认的市场状态与下一个交易日的账户回报配对，计算每类交易日的复合收益。'
                  '这里保留现有仓位的损益，开仓时点以逐笔记录为准。首日空仓收益为零，最后一天只作信号展示。'])
    rows = []
    for k,label in PAIRS.items():
        pair = data[k]
        days = data['days'][-len(pair['base']['curve']):]
        totals = {key:1. for key in pair}
        for state in STATES:
            indices = [i for i,d in enumerate(days[:-1]) if d['state']==state]
            if not indices:
                continue
            changes = []
            for key in VERSIONS:
                curve = pair[key]['curve']
                factor = prod(curve[i+1]['nav']/curve[i]['nav'] for i in indices)
                changes.append(pct(factor-1,True))
                totals[key] *= factor
            actual = mean(pair['opt']['curve'][i]['exposure'] for i in indices)
            rows.append([label,state,len(indices),pct(actual),*changes])
        if any(abs(nav-pair[key]['curve'][-1]['nav'])>1e-9 for key,nav in totals.items()):
            raise ValueError('状态归因无法复原全期净值')
    table(lines,'账户 前收状态 天数 动态实际仓位 基准复合收益 动态复合收益',rows)


def robustness(lines,data):
    lines.extend(['## 稳定性与交易成本','',
                  '从各交易日向前 60、120 和 242 个交易日计算收盘权益之比减一，空仓期计入，窗口有重叠。'])
    table(lines,'账户 版本 天数 窗口数 正收益占比 中位收益 最低 最高',
          ([label,name,n,w[0],pct(w[1]),*[pct(x,True) for x in w[2:]]]
           for k,label in PAIRS.items() for v,name in VERSIONS.items() for n in (60,120,242)
           for w in [window_stats(data[k][v],n)] if w[0]>1))
    lines.extend(['压力测试保持模型与季度决策不变，将往返费率从 0.20% 提至 0.50% 后重新模拟成交。'
                  '扣除最大五笔盈利仅为事后损益分解，保留其他成交不变。'])
    table(lines,'账户 版本 高成本收益 高成本回撤 前五盈利占比 剔除前五后损益元',
          ([label,name,pct(s['account_return'],True),pct(s['max_dd']),pct(top),f'{remaining:+,.2f}']
           for k,label in PAIRS.items() for v,name in VERSIONS.items() for s in [data['stress'][k][v]]
           for top,remaining in [concentration(data[k][v])]))
    lines.extend(['将 2026 年空仓启动日顺次延后 0 到 14 个交易日，均在年末收盘估值。起点间机会和可交易时间不同。'])
    table(lines,'方案 盈利起点数 中位收益 最差 最好',
          ([name,sum(v>0 for v in values),pct(median(values),True),pct(min(values),True),pct(max(values),True)]
           for key,name in VERSIONS.items() for values in [[r[key] for r in data['starts']]]))
    lines.extend(['对动态减基准的每日对数收益差做 20 个交易日循环分块重采样 5,000 次。'
                  '下表单位是基点/日。区间含零时，尚不足以确认收益稳定提高。未校正多次试验。'])
    table(lines,'账户 日均差 95%下限 95%上限',([PAIRS[k],*[f"{s[v]:+.3f}" for v in ('mean','low','high')]]
          for k,s in data['paired'].items()))


def controls(lines,data):
    lines.extend(['## 排序与交易规则分别有什么影响','',
        '固定每季的选择，不重新训练。只换排序时沿用基准的信号开关、持有期和仓位，'
        '没有动态排名时使用原榜。只换交易规则时保留原榜，改用动态仓位、信号开关、持有期与风险退出。'
        '整手取整、占用的持仓名额和现金都会影响下一轮成交，两个差额不能直接相加。'])
    rows = []
    for k,label in PAIRS.items():
        for name,s in [('原基准',data[k]['base']['summary']),('只换排序',data['controls'][k]['rank']),
                       ('只换交易规则',data['controls'][k]['timing']),('全部切换',data[k]['opt']['summary'])]:
            rows.append([label,*stats(name,s)])
    table(lines,'账户 配置 平仓 胜率 复合收益 最大回撤 平均仓位 费用元 净损益元 期末元',rows)
    n = sum(o['amount']>0 for r in data['days'] if r['day']>='2026' for o in r['candidates'])
    outside = sum(o['amount']>0 for r in data['days'] if r['day']>='2026' for o in r['candidates'][5:])
    lines.extend([f"2026 年延续基准排名的前 5 名，持有期为 15 个交易日。环境排序用于补足第 6 至 12 名。"
                  f"连续账户当年提交 {n} 笔买入计划，其中 {outside} 笔来自第 6 名或以后。"
                  '原榜前列可能受已持有、行业、相关性或整手预算限制而不能下单。',''])


def methodology(root,lines,data,lock):
    lines.extend(['## 滚动选择过程','',
        '基准为上一轮机器学习＋大盘过滤的原始执行路径，先复算再与旧账本逐笔核对。'
        '保留原来的按季排名、持有期、市场宽度条件及沪深 300 收盘低于 60 日均线时暂停新买的规则。'
        '2023 年作为首个训练年，最终方案从基准账户起步，年内只记录市场状态。2024–2025 年逐季重选，'
        '已提交的买单和已有持仓保留原到期日，只有风险卖出能提前结束。2026 年使用上年末固定的模型及决策参数，随当日市场状态切换。'])
    table(lines,'训练截至 生效期 配置 合格数',
          ([s['train_end'],s['effective'] if s['effective']!='2026Q1' else '2026全年',
            Policy(**s['plan']).label(),s['count']] for s in lock['steps']))
    progress = []
    for prefix,name in [('initial_','完全重排'),('expanded_','增加部分保留原榜'),('','增加基准开仓约束')]:
        path = root/(prefix+'frozen.json.gz')
        if not path.exists():
            continue
        trial = load(path)
        progress.append([name,len(trial['trials']),pct(max(r['stats']['ret'] for r in trial['trials']),True),
                         pct(trial['dev'][-1]['nav']-1,True)])
    lines.extend(['比较以下各轮时只使用截至 2025 年的绩效。前两轮从预设的均衡排序起步，'
                  '最后一轮用基准启动 2023 年。因此不同轮次间的差额同时包含起步方式与候选范围变化。'
                  '固定参数最高收益含事后选择，不作为逐季业绩。'])
    table(lines,'开发阶段 组合数 开发期最高固定收益 开发期逐季累计',progress)
    lines.extend(['## 市场状态与仓位','',
        '每晚根据沪深 300 的 20、60、120 日均线和近 5、20、60 日变化，结合上涨家数占比、'
        '涨跌停数、成交额相对前 20 日均值及申万二级行业正流入集中度分类。大单和特大单买入减卖出为资金净流入。'
        '若跌停家数占比至少 2.5%、指数 5 日跌幅达到 5.5%，或极低上涨家数伴随放量或跌停扩散，'
        '进入恐慌状态。须连续两个交易日无新冲击且上涨占比至少 40% 才恢复。'
        '其余状态依次检验中长期走弱、放量或多数股票参与的上涨、震荡上涨，余下归为横盘。'])
    table(lines,'状态 对应风格 '+ ' '.join([*SIZING,*EXTRA]),
          ([state,STYLES[i],*[f'{v[i]}%' for v in [*SIZING.values(),*EXTRA.values()]]]
           for i,state in enumerate(STATES)))
    lines.extend(['表内为名义仓位上限，实际持仓需结合信号与整手预算。风险限制可能进一步降低当日可买金额。'
        '暂停状态不新增委托，原市场风险偏低时新增预算受总计 30% 限制。'
        '目标降至 30% 及以下，先扣除次日已到期和待售股票，剩余仓位过高时先排市值最大的整只卖出。'
        '目标超过 30% 时只限制新增预算。温和与高参与两档在恐慌时停买并按原到期日退出。','',
        '五种状态分别偏向突破、回调、缩量、等待和防守。前 12 名按名次线性折算，模型权重取 30%、52%、75%，'
        '另一路使用对应风格，资金净流入领先的五个行业加 0.05 分。'
        '保留原榜的组合允许前 1、3 或 4 名保留原来次序。带基准条件的组合保留前 2 至 5 名，'
        '后续按 52% 模型分和 48% 对应风格分补齐，并沿用基准原有宽度要求、均线过滤和实际持有期。'
        '历史模型为 16 项截面特征的梯度提升树，训练信号后第 1 至第 6 日的收益分位。'
        '训练仅用已走完标签的过去 252 个信号日，样本不足 100 天时用预设融合排名。','',
        '每季候选需累计为正、至少三分之一季度盈利、平均每季平仓至少 3 笔，历史最大回撤不超过 30%。'
        '按 65% 常规成本、20% 高成本、15% 去掉最佳季度的年化对数收益加权，'
        '减去最大回撤绝对值的 45% 和下行季度波动的 50%，加上 0.06 ×（盈利季度比例 − 0.5）。'
        '总分取自身评分 70% 加同排名、同过滤条件的中位分 30%。无合格配置使用原基准。','',
        '沿用本地沪深主板、创业板历史归档，排除当时的风险警示股和行情、资金不完整的股票。'
        '不加杠杆，单股预算 18%、单行业 25%、风险预算 1.5%，按 100 股向下取整。'
        '单边滑点 0.05%、每笔最低佣金 5 元，固定卖方税费 0.05% 已包含在往返费率里。停牌或涨停不买，'
        '停牌或跌停延期卖出，复权参考价延续市值。未模拟收盘排队、退市清算或分红到账。','',
        '[逐季参数](滚动选参.csv) · [开发期对比](开发期对比.csv) · [候选及委托](机会排名.csv) · '
        '[市场环境](市场环境.csv) · [启动日](启动日检验.csv) · [逐笔平仓](逐笔平仓.csv)'])


def export(root,data,lock):
    if data['steps']!=lock['steps']:
        raise ValueError('选参记录与回放不匹配')
    write_files(root,data,lock)
    render(root,data)
    b,o = [data['carry'][k]['summary'] for k in VERSIONS]
    start = data['starts']
    test = data['test']['opt']['summary']
    baseline = data['test']['base']['summary']
    lines = ['# 市场环境切换与机器学习大盘过滤','',
             f"四年连续收益从 {pct(b['account_return'],True)} 变为 {pct(o['account_return'],True)}。"
             f"动态组合期末比基准相差 {o['end_value']-b['end_value']:+,.2f} 元。"
             f"2026 年等本金独立收益从 {pct(baseline['account_return'],True)} 变为 {pct(test['account_return'],True)}，"
             f"但在 {len(start)} 个启动日中，动态组合仅有 {sum(d['opt']>0 for d in start)} 个盈利。"
             '本轮不足以支持稳定增收的结论，未改变跟单设置。','',
             '初始资金各 10 万元，最多同时持仓 5 只。信号收盘后冻结预算，次日收盘买入，到期或触发降仓后的收盘卖出。'
             '资金留在同一账户滚动，现金和持仓按日估值，年末不强平。胜率等于扣费后盈利平仓笔数除以全部平仓笔数。','',
             f"**2026 年锁定配置**　{data['selected']}。2026 年未参与本轮训练，但项目此前已研究过这一年，"
             '并在看过 2026 年后加入了旧基准的均线过滤。因此这属于时间隔离的历史复演，非全新前瞻验证。','',
             '[交互曲线与每日选股](市场环境策略对比.html) · [每日滚动收益](每日滚动收益.csv) · '
             '[年度资金](年度资金承接.csv) · [月度复利](逐月复利.csv)','',
             '## 账户对比','',
             '连续账户从 2023 年开始。2026 年独立账户另以相同本金空仓起步，保留历史市场状态与模型，'
             '不继承之前的头寸和在途委托。独立账户的收益不能直接拼到连续曲线上。']
    table(lines,'账户 方案 平仓 胜率 复合收益 最大回撤 平均仓位 费用元 净损益元 期末元',
          ([label,*stats(name,data[k][v]['summary'])] for k,label in PAIRS.items() for v,name in VERSIONS.items()))
    lines.extend(['## 连续账户逐年对比',''])
    table(lines,'年度 方案 平仓数 胜率 年度滚动收益 年内最大回撤 年初权益元 年末权益元 年度损益元',
          ([a['year'],name,a['n'],pct(a['win_rate']),pct(a['account_return'],True),pct(a['max_dd']),
            f"{a['start_value']:,.2f}",f"{a['end_value']:,.2f}",f"{a['end_value']-a['start_value']:+,.2f}"]
           for i in range(4) for v,name in VERSIONS.items() for a in [data['carry'][v]['annual'][i]]))
    if 'controls' in data:
        controls(lines,data)
    regimes(data,lines)
    robustness(lines,data)
    methodology(root,lines,data,lock)
    (root/'市场环境滚动复核.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(root/'市场环境滚动复核.md')
