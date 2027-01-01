"""两种收盘买入方案的向前历史留出检验。全程读取冻结数据，按资金来源分开建账。"""
import argparse
from datetime import date

from scripts.backfill_reversal import DEFAULT, load, store
from scripts.reversal_oos_eval import evaluate, evaluate_years, rolling, verify_prior
from scripts.reversal_oos_source import DC_GAP, DC_START, END, ROOT, START
from scripts.validate_reversal import CAPITAL, LEG, RULES, frames, read_tape, snapshots


def account(data, label, note, *, reset=False, monthly=False, **rules):
    rows = evaluate(data, **rules)
    print(label, [(r['name'], r['checked']['days'], r['checked']['total']['n'],
                   round(r['checked']['total']['account_return']*100, 3)) for r in rows], flush=True)
    if monthly and rules:
        raise ValueError('滚动检验只针对初始冻结参数')
    return dict(label=label, note=note, overrides=rules, rows=rows,
                years=evaluate_years(data, **rules) if reset else {},
                windows=rolling(data) if monthly else [])


def unknown(dates):
    # 进入引擎后，空题材统一计入“未分类”且共用 30% 限额。
    return {d: dict(source='unavailable', complete=False, themes={}) for d in dates}


def pauses(root):
    if (root/'source/moneyflow_dc'/(DC_GAP+'.json.gz')).exists():
        return set()
    return {date.fromisoformat(DC_GAP).isoformat()}


def dated_tape(root, source):
    calendar = load(root/'source/index.json.gz')
    begin = START if source == 'moneyflow' else DC_START
    dates = [date.fromisoformat(d).isoformat() for d in sorted(calendar) if begin <= d <= END]
    if len(dates) != (1212 if source == 'moneyflow' else 316) or dates[-1] >= '2025-01-01':
        raise ValueError('留出交易日范围错误')
    tape = read_tape(root/source, dates, paused=pauses(root) if source == 'moneyflow_dc' else ())
    if any(x['coverage']['source'] != source for x in tape):
        raise ValueError('混入不同来源的资金数据')
    return dates, tape


def proxy(root):
    dates, tape = dated_tape(root, 'moneyflow')
    data = frames(tape, unknown(dates))
    cases = [account(data, '五年留出 · 统一代理资金',
                     '逐日大单及特大单买入减卖出，按当日申万二级成分重算同行排名。全期无题材标签，未分类持仓共用 30% 额度。',
                     reset=True, monthly=True)]
    if len(cases[0]['windows']) != 49:
        raise ValueError('滚动年度缺失')
    cases.append(account(data, '五年留出 · 取消题材限额',
                         '仅将题材上限改为 100%，检查未分类股票共用 30% 额度造成的影响。', theme_cap=100))
    cases.append(account(data, '五年留出 · 往返费率 0.50%',
                         '保持统一代理资金与题材限额，另计单边 0.05% 滑点。', fee=.5))
    start = date.fromisoformat(DC_START).isoformat()
    paused = pauses(root)
    overlap = [dict(f, available=[False], signals=[{}]) if f['day'] in paused else f
               for f in data if f['day'] >= start]
    cases.append(account(overlap, '同区间对照 · 代理资金',
                         '与东财资金覆盖期同日起步，均不加载题材，在东财缺失日同步暂停新信号。', reset=True))
    return cases


def eastmoney(root):
    dates, tape = dated_tape(root, 'moneyflow_dc')
    hot = snapshots(root/'hot.jsonl.gz', dates)
    complete = [k for k in dates if hot[k]['complete']]
    if any(hot[k]['themes'] for k in dates if not hot[k]['complete']):
        raise ValueError('不完整的热点日期含部分题材，须先核对')
    note = (f"使用前次东财个股资金和严格同价筛选，{len(dates)} 日中仅 {len(complete)} 日可用同日补位热点。"
            "其余日期按未分类合并限仓，2023 年仅含 9 月 11 日起的交易日。"
            + ("2023-11-22 缺个股资金，仅暂停当天新信号。" if pauses(root) else ""))
    data = frames(tape, hot)
    cases = [account(data, '短段留出 · 东财资金与可用热点', note, reset=True)]
    cases.append(account(frames(tape, unknown(dates)), '同区间对照 · 东财资金',
                         '统一去掉题材信息，与同期代理资金账户对比。2023 年为不完整年度。', reset=True))
    cases.append(account(data, '短段留出 · 取消题材限额',
                         '东财个股资金。将题材上限改为 100%，保留其他预算约束。', theme_cap=100))
    return cases


def baseline(history):
    dates = [x['day'] for x in load(history/'manifest.json.gz')['days']]
    if len(dates) != 485 or dates[0] != '2025-01-02' or dates[-1] != '2026-12-31':
        raise ValueError('选参期异常')
    tape = read_tape(history, dates)
    data = frames(tape, snapshots(history/'hot.jsonl.gz', dates))
    base = account(data, '选参期 · 前次原口径',
                   '仅作历史基准。已参与持有期与时点选择，不计入样本外年度或滚动窗口。', reset=True)
    verify_prior(base['rows'], history)
    blank = account(frames(tape, unknown(dates)), '选参期 · 无题材标签',
                    '保留前次选参期信号，模拟完全缺失题材名单。与五年代理方案使用相同的未分类限额。')
    return [base, blank]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--part', choices=['proxy', 'eastmoney', 'baseline', 'report'])
    args = parser.parse_args()
    for key, fn in [('baseline', baseline), ('eastmoney', eastmoney), ('proxy', proxy)]:
        if args.part in (None, key):
            cases = fn(DEFAULT if key == 'baseline' else ROOT)
            store(ROOT/(key+'.json.gz'), dict(capital=CAPITAL, leg=LEG, risk_period=5, fee=.2,
                                              rules=dict(RULES, max_positions=5), cases=cases))
    if args.part in (None, 'report'):
        from scripts.reversal_oos_report import export
        export(ROOT)


if __name__ == '__main__':
    main()
