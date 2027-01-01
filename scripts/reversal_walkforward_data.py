"""复用两套冻结信号，只提取信号日和持仓跟踪所需的同日同行排名。"""
from pathlib import Path

from analysis.screener_portfolio import Quote
from scripts.backfill_reversal import DEFAULT, load, store
from scripts.reversal_oos import dated_tape, unknown
from scripts.reversal_oos_source import ROOT
from scripts.validate_reversal import LEG, frames, read_tape, snapshots


OUTPUT = Path('results/reversal_walkforward_20270101')
SOURCES = {
    'proxy': ('资金分项 · 2021–2024', '2020 年起使用大单及特大单买入减卖出。题材缺失按未分类合计限仓 30%。'),
    'dc': ('东财资金 · 2025–2026', '2024 年训练数据仅末尾 8 日有补位热点，2025–2026 年使用前次归档和补建热点。'
           '后两年曾用于选择持有期，只作历史滚动复核。'),
}


def pack(home, tape, hot):
    for f, raw in zip(frames(tape, hot), tape, strict=True):
        day = f['day']
        peer = load(home/'peers'/(day.replace('-', '')+'.json.gz'))
        if peer['coverage'] != raw['coverage']:
            raise ValueError(day+' 行业排名与行情不对应')
        ranks = peer['ranked']
        if f['signals'][0].keys() - ranks.keys():
            raise ValueError(day+' 入选股票缺同行排名')
        f['peers'] = {k:ranks[k] for k in f['quotes'] if k in ranks}
        f['quotes'] = {k:[getattr(q, v) for v in Quote.__slots__] for k, q in f['quotes'].items()}
        yield f


def prepare(source):
    index = load(ROOT/'source/index.json.gz')
    if source == 'proxy':
        dates, tape = dated_tape(ROOT, 'moneyflow')
        data = list(pack(ROOT/'moneyflow', tape, unknown(dates)))
        first = '20200101'
    elif source == 'dc':
        dates, tape = dated_tape(ROOT, 'moneyflow_dc')
        hot = snapshots(ROOT/'hot.jsonl.gz', dates)
        data = list(pack(ROOT/'moneyflow_dc', [x for x in tape if x['day'] >= '2024-01-01'], hot))
        first = '20240101'
        dates = [d['day'] for d in load(DEFAULT/'manifest.json.gz')['days']]
        data.extend(pack(DEFAULT, read_tape(DEFAULT, dates), snapshots(DEFAULT/'hot.jsonl.gz', dates)))
    else:
        raise ValueError('资金来源无效')
    warmup = [index[d] for d in sorted(index) if d < first][-20:]
    if len(warmup) != 20:
        raise ValueError('缺少指数预热')
    store(OUTPUT/(source+'_inputs.json.gz'), dict(leg=LEG, fields=list(Quote.__slots__),
                                                 warmup=warmup, data=data))
    print(source, len(data), data[0]['day'], data[-1]['day'], flush=True)


def read(source):
    cache = load(OUTPUT/(source+'_inputs.json.gz'))
    if cache['leg'] != LEG or cache['fields'] != list(Quote.__slots__):
        raise ValueError('行情结构或信号规则有变，需重新提取')
    data = cache['data']
    for f in data:
        f['quotes'] = {k:Quote(*q) for k, q in f['quotes'].items()}
    if len(data) != {'proxy':1212, 'dc':727}[source] or any(
            a['day'] >= b['day'] for a,b in zip(data, data[1:])):
        raise ValueError('交易日历有误')
    return data, cache['warmup']


if __name__ == '__main__':
    for key in SOURCES:
        prepare(key)
