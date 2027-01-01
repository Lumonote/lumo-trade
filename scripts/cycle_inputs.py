"""离线提取按日全市场候选。只携带入选日及此后平仓所需的报价，不回写行情库。"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date
import gzip
import json
from pathlib import Path

import numpy as np

from analysis.screener_portfolio import Quote
from data_store import screener_history as history
from scripts.backfill_reversal import DATABASE, DEFAULT, open_db, store
from scripts.reversal_inputs import reconcile
from scripts.reversal_oos_inputs import historical_names
from scripts.reversal_oos_source import ROOT
from scripts.reversal_walkforward_data import OUTPUT as PRIOR
from scripts.validate_reversal import LEG, frames as base_frames, read_tape, snapshots

try:
    from orjson import loads
except ImportError:
    loads = json.loads

OUTPUT = Path('results/portfolio_cycles_20270101')
SPANS = {'proxy':range(2022,2025), 'dc':range(2024,2027), 'aligned':range(2025,2027)}
SOURCES = {'proxy':'资金分项','dc':'东财'}
TOP = 12


def unpack(path):
    with gzip.open(path) as stream:
        return loads(stream.read())


def archive(source):
    if source=='aligned':
        dates = [r['day'] for r in unpack(DEFAULT/'manifest.json.gz')['days']]
        hot = snapshots(DEFAULT/'hot.jsonl.gz',dates)
        rows = base_frames(read_tape(DEFAULT/'aligned',dates),hot)
        for f in rows:
            f['quotes'] = {k:[getattr(q,v) for v in Quote.__slots__] for k,q in f['quotes'].items()}
        return rows
    data = unpack(PRIOR/(source+'_inputs.json.gz'))
    if data['fields'] != list(Quote.__slots__) or data['leg'] != LEG:
        raise ValueError('原始行情或信号定义已变化')
    return data['data']


def dated(path, day):
    rows = unpack(path/(day+'.json.gz'))
    if any(r['trade_date'] != day for r in rows):
        raise ValueError(day+' 存在异日行情')
    by_code = {r['ts_code']:r for r in rows}
    if len(by_code)!=len(rows):
        raise ValueError(day+' 存在重复代码')
    return by_code


def inputs(db, source, day, warmup=False):
    recent = day >= '20250101'
    raw = (DEFAULT if recent else ROOT)/'source'
    method = 'moneyflow' if source=='proxy' else 'moneyflow_dc'
    bar_file = (raw/'daily'/(day+'.json.gz')).exists()
    flow_file = (raw/method/(day+'.json.gz')).exists()
    flows, bars = {}, {}
    iso = date.fromisoformat(day).isoformat()
    if not bar_file or (not flow_file and not warmup):
        if not recent:
            raise ValueError(day+' 缺少原始行情或资金')
        flows, bars = history._source_rows(db, iso)
    if bar_file:
        bars = dated(raw/'daily', day)
    if recent and len(bars)<history.MIN_MARKET:
        raise ValueError(day+' 本地日线覆盖不足')
    if warmup:
        return bars
    if flow_file:
        flows = dated(raw/method,day)
    if recent:
        events = history._raw(db,'market_limits_v1','day:'+iso,{})
        limits = {e['ts_code']:e for e in events.get('events',[]) if e.get('date')==iso}
    else:
        limits = dated(raw/'stk_limit',day)
    folder = DEFAULT if recent else ROOT/method
    if source=='aligned':
        flows,count = reconcile(flows,bars)
        folder = DEFAULT/'aligned'
    groups = unpack(folder/'peers'/(day+'.json.gz'))
    if source=='aligned' and count!=groups['coverage']['reconciled']:
        raise ValueError(day+' 补充核对数量有变化')
    if groups['coverage']['day']!=iso or len(groups['ranked'])!=groups['coverage']['used']:
        raise ValueError(day+' 同行排名不匹配')
    return bars,flows,limits,groups['ranked']


def advance(prior, bars):
    """缺交易即中断连续窗口。沿用本地行情的除权参考价，含当日。"""
    result = {}
    for key,b in bars.items():
        price,ref = b.get('close'),b.get('pre_close')
        if (not (price and price>0 and ref and ref>0 and (b.get('vol') or 0)>0)
                or b.get('pct_chg') is None):
            continue
        prev, changes = prior.get(key,(None,()))
        if prev and abs((price/prev-1)*100-b['pct_chg']) <= .0051:
            ref = prev
        result[key] = price, changes[-19:]+(price/ref-1,)
    return result


def net_amount(source, r):
    if source!='proxy':
        return r.get('net_amount')
    v = [r.get(k) for k in ('buy_lg_amount','sell_lg_amount','buy_elg_amount','sell_elg_amount')]
    if all(x is not None and x>=0 for x in v):
        return round(v[0]-v[1]+v[2]-v[3],2)
    return None


def classify(source, bars, flows, groups, prices, reversal):
    """同行归档已剔除风险警示、无效资金和连续行情不足的股票。"""
    from analysis.cycle_ranking import score_styles
    stocks, changes, amounts, money, peers, original = [], [], [], [], [], []
    for key,(_,returns) in prices.items():
        code = key[:6]
        if code not in groups or key not in flows or len(returns)<20:
            continue
        flow, b = flows[key], bars[key]
        if source!='proxy' and (flow.get('close')!=b['close'] or 'ST' in (flow.get('name') or '').upper()):
            continue
        value = net_amount(source,flow)
        amount = (b.get('amount') or 0)/10  # 日线千元 → 万元
        if value is None or amount<=0:
            continue
        stocks.append(key)
        changes.append(returns)
        amounts.append(amount)
        money.append(value)
        peers.append(groups[code][3])
        original.append(code in reversal)
    if len(stocks)<1000:
        raise ValueError(f'有效宽基过少 {len(stocks)}')
    ranked = score_styles(np.asarray(changes),np.asarray(amounts),np.asarray(money),np.asarray(peers),
                          np.ones(len(stocks),dtype=bool),np.asarray(original))
    result = {}
    for style,(mask,scores) in ranked.items():
        order = sorted(np.flatnonzero(mask),key=lambda i:(-scores[i],stocks[i]))
        limit = len(order) if style=='reversal' else TOP
        result[style] = {stocks[i]:round(float(scores[i]),6) for i in order[:limit]}
    return result,len(stocks)


def quote(key, b, flow, levels, changes, theme, industry, name, source):
    code = key[:6]
    ref = b['close']/(1+changes[-1])
    cap = 30 if key.endswith('.BJ') else 20 if code.startswith(('30','68')) else 10
    if 'ST' in name.upper() and cap==10:
        cap = 5
    cents = round(ref*100)
    upper = levels.get('up_limit') or (cents*(100+cap)+50)//100/100
    lower = levels.get('down_limit') or (cents*(100-cap)+50)//100/100
    return Quote(name,b['close'],b['pct_chg'],ref,upper,lower,net_amount(source,flow),None,True,
                 open=b.get('open'),volume=b['vol'],industry=industry,theme=theme,
                 returns=tuple(100*x for x in changes))


def warm_days(rows, target):
    dates = set(unpack(ROOT/'source/index.json.gz'))
    dates.update(r['day'].replace('-','') for r in rows)
    return sorted(d for d in dates if d<target)[-20:]


def build_year(db, source, year, rows, themes, events):
    subset = [f for f in rows if f['day'][:4]==str(year)]
    prior = {}
    for d in warm_days(rows,subset[0]['day'].replace('-','')):
        prior = advance(prior,inputs(db,source,d,True))
    tape,tracked = [],{}
    for i,f in enumerate(subset):
        day = f['day']
        d = day.replace('-','')
        bars,flows,limits,peers = inputs(db,source,d)
        prior = advance(prior,bars)
        original = f['signals'][0]
        ranks,n = classify(source,bars,flows,peers,prior,original)
        names = historical_names(events,d) if source=='proxy' else {}
        hot = themes.get(day,{}).get('themes',{})
        picks = {}
        for style,board in ranks.items():
            picks[style] = {key[:6]:score for key,score in board.items()}
            if style!='reversal':
                tracked.update({key:i+11 for key in board})
        # 原榜完整保留。不可比的资金或成交额排到最后，缺分不会被当成高分。
        picks['reversal'] = {c:picks['reversal'].get(c) for c in original}
        extra = {}
        for key,due in list(tracked.items()):
            if key not in prior:
                continue
            code = key[:6]
            group = peers.get(code)
            flow = flows.get(key,{})
            name = names.get(key) or flow.get('name') or code
            q = quote(key,bars[key],flow,limits.get(key,{}),prior[key][1],hot.get(code,''),
                      group[0] if group else '',name,source)
            if code not in f['quotes']:
                extra[code] = [getattr(q,k) for k in Quote.__slots__]
            if i>=due and q.close>q.lower+1e-6:
                del tracked[key]
        if any(c not in f['quotes'] and c not in extra for s in picks.values() for c in s):
            raise ValueError(day+' 候选缺少报价')
        tape.append(dict(day=day,n=n,extra=extra,picks=picks))
        if i%60==0:
            print(day,source,n,len(extra),flush=True)
    store(cache_file(source,year),dict(fields=list(Quote.__slots__),top=TOP,rows=tape))
    print(source,year,'完成',len(tape),flush=True)


def cache_file(source,year):
    return OUTPUT/'inputs'/f'{source}_{year}.json.gz'


def prepare(source, years=None, force=False):
    selected = [y for y in SPANS[source] if (not years or y in years) and
                (force or not cache_file(source,y).exists())]
    if not selected:
        return
    rows = archive(source)
    themes = {}
    if source!='proxy':
        for home in [ROOT,DEFAULT]:
            with gzip.open(home/'hot.jsonl.gz') as stream:
                dates = [loads(line)['day'] for line in stream]
            themes.update(snapshots(home/'hot.jsonl.gz',dates))
    events = unpack(ROOT/'source/names.json.gz')
    with closing(open_db(DATABASE)) as db:
        for year in selected:
            build_year(db,source,year,rows,themes,events)


def merge(rows, source, year):
    packed = unpack(cache_file(source,year))
    if packed['fields']!=list(Quote.__slots__) or packed['top']!=TOP:
        raise ValueError('行情结构已变，请重建输入')
    base = [f for f in rows if f['day'][:4]==str(year)]
    frames = []
    for f,r in zip(base,packed['rows'],strict=True):
        if f['day']!=r['day'] or list(f['signals'][0])!=list(r['picks']['reversal']):
            raise ValueError('行情与原信号未对齐')
        q = {k:Quote(*raw) for k,raw in (r['extra']|f['quotes']).items()}
        frames.append(dict(f,quotes=q,picks=r['picks'],universe=r['n']))
    return frames


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',choices=tuple(SPANS))
    parser.add_argument('--years',type=int,nargs='+')
    parser.add_argument('--force',action='store_true')
    args = parser.parse_args()
    prepare(args.source,args.years,args.force)
