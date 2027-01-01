"""统一分项资金、申万二级、日线复权和限价。连续推进交易日，跨年不断开跟踪。"""
from __future__ import annotations

import argparse
from contextlib import closing
from datetime import date
from time import monotonic, sleep

import numpy as np

from analysis.screener_portfolio import Quote
from data_store import screener_history as market
from scripts.backfill_reversal import DEFAULT, DATABASE, open_db, store
from scripts.compound_source import OUT, path, recent_days
from scripts.cycle_inputs import unpack
from scripts.reversal_inputs import classification, picks
from scripts.reversal_oos_inputs import proxy_flow
from scripts.reversal_oos_source import ROOT, check
from scripts.validate_reversal import LEG
from webui.services import screener_replay as replay


def records(kind,day,wait):
    filename = path(kind,day)
    until = monotonic()+wait
    while not filename.exists() and monotonic()<until:
        sleep(2)
    data = unpack(filename)
    check('stock_st' if kind=='st_verified' else kind,day,data)
    return {r['ts_code']:r for r in data if market.a_share(r['ts_code'])}


def calendar(db):
    index = unpack(ROOT/'source/index.json.gz')
    recent = dict(db.execute("""SELECT trade_date,close FROM market_daily
        WHERE ts_code='000300.SH' AND trade_date BETWEEN '20250101' AND '20261231' AND close>0"""))
    if sorted(recent)!=recent_days():
        raise ValueError('沪深300交易日历与个股归档存在差异')
    index.update(recent)
    return index


def factors(hist,valid,peers,selected):
    from analysis.cycle_ranking import factor_matrix
    codes = sorted(c for c in peers if (hist.history[c][-1]['amount'] or 0)>0)
    if len(codes)<3000 or not selected.keys()<=set(codes):
        raise ValueError('截面样本不足或命中股票缺少完整因子')
    closes = np.asarray([[bar['close'] for bar in hist.history[c][-21:]] for c in codes])
    matrix = factor_matrix(closes[:,1:]/closes[:,:-1]-1,
                           [hist.history[c][-1]['amount']/10000 for c in codes],
                           [valid[c].net for c in codes],[peers[c][3] for c in codes],
                           np.ones(len(codes),dtype=bool))
    keep = {c:matrix[i].tolist() for i,c in enumerate(codes) if c in selected}
    if any(len(v)!=5 or not all(0<=n<=100 for n in v) or not any(v) for v in keep.values()):
        raise ValueError('五因子不完整')
    return keep,len(codes)


def tape_path(year):
    return OUT/'inputs'/f'{year}.json.gz'


def build(first=2022,last=2026,wait=0):
    with closing(open_db(DATABASE)) as db:
        build_from_db(db,first,last,wait)


def build_from_db(db,first,last,wait):
    index = calendar(db)
    dates = sorted(index)
    start = next(i for i,d in enumerate(dates) if int(d[:4])==first)
    dates = [d for d in dates[start-125:] if int(d[:4])<=last]
    members = unpack(DEFAULT/'source/index_member_all.json.gz')
    cond = LEG['conditions']
    hist = market.History(db,date.fromisoformat(dates[0]).isoformat(),f'{last}-12-31',
                          lambda:None,official_only=True)
    tracked = {} if first==2022 else unpack(tape_path(first-1))['tracked']
    tape = []
    for i,d in enumerate(dates):
        year = int(d[:4])
        day = date.fromisoformat(d).isoformat()
        bars = records('daily',d,wait)
        if year<first:
            hist.read(day,day+'T23:59:59',inputs=({},bars))
            continue
        flows = records('moneyflow',d,wait)
        st = records('st_verified',d,wait)
        limits = records('stk_limit',d,wait)
        # 交易资格以同日风险标记和正式日线确定。未知名称只显示证券代码。
        funds = proxy_flow(flows,bars,{},st)
        if len(funds)<.85*len(bars):
            raise ValueError(day+' 资金分项覆盖率不足')
        quotes,_ = hist.read(day,day+'T23:59:59',inputs=(funds,bars))
        sw = classification(members,d)
        valid = {}
        for symbol in bars:
            c = symbol[:6]
            q = quotes.get(c)
            if q is None:
                continue
            cap = limits.get(symbol)
            # 首日可能明确给出 0.00 和 99999.99。0 是有效边界，仍需通过 21 日历史门槛。
            if (cap and cap['up_limit'] is not None and cap['down_limit'] is not None
                    and 0 <= cap['down_limit'] < cap['up_limit']):
                q.upper,q.lower = cap['up_limit'],cap['down_limit']
            elif c in tracked or symbol in funds:
                raise ValueError(day+' 缺少交易限价 '+symbol)
            q.industry = sw.get(c,('',''))[1]
            q.theme = ''
            if symbol not in st and q.valid and len(hist.history[c])>=21:
                valid[c] = q
        peers = replay.peers(valid,sw)
        hits = picks(valid,hist,peers,cond,{})
        scores,n = factors(hist,valid,peers,hits)
        frame = replay._frame(day,index[d],{'peers':peers},quotes,hist,[hits],
                              {c:valid[c].net for c in hits},[cond],valid,
                              [index[x] for x in dates[i-20:i+1]],tracked)
        if not frame['available'][0] or hits.keys()!=frame['signals'][0].keys():
            raise ValueError(day+' 无可用快照')
        frame.update(factors=scores,coverage=dict(market=len(bars),matched=len(funds),universe=n,
                                                st=len(st),signals=len(hits)))
        frame['quotes'] = {c:[getattr(q,v) for v in Quote.__slots__] for c,q in frame['quotes'].items()}
        tape.append(frame)
        if len(tape)%60==0:
            print(day,n,len(hits),flush=True)
        if i==len(dates)-1 or dates[i+1][:4]!=d[:4]:
            if len(tape)<220:
                raise ValueError('年度日历不完整')
            store(tape_path(year),dict(fields=list(Quote.__slots__),leg=LEG,tracked=tracked,frames=tape))
            print(year,len(tape),sum(len(f['factors']) for f in tape),flush=True)
            tape = []


def read(first,last):
    data = []
    for year in range(first,last+1):
        obj = unpack(tape_path(year))
        if obj['fields']!=list(Quote.__slots__) or obj['leg']!=LEG:
            raise ValueError('策略或行情结构已变化')
        frames = obj['frames']
        if len(frames)!={2022:242,2023:242,2024:242,2025:243,2026:242}[year]:
            raise ValueError('年度日历不完整')
        for f in frames:
            if not f['day'].startswith(str(year)) or f['factors'].keys()!=f['signals'][0].keys():
                raise ValueError('日期或信号未对齐')
            f['quotes'] = {c:Quote(*v) for c,v in f['quotes'].items()}
            data.append(f)
    if any(a['day']>=b['day'] for a,b in zip(data,data[1:])):
        raise ValueError('日期顺序无效')
    return data


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--first',type=int,default=2022,choices=range(2022,2027))
    parser.add_argument('--last',type=int,default=2026,choices=range(2022,2027))
    parser.add_argument('--wait',type=int,default=0)
    args = parser.parse_args()
    build(args.first,args.last,args.wait)
