"""从本地同源归档提取逐日可见的价格、资金、限价、风险标记和申万二级行业。"""
from __future__ import annotations

import argparse
from pathlib import Path
from datetime import date

import numpy as np

from scripts.compound_inputs import DEFAULT, records, tape_path, unpack
from scripts.reversal_inputs import classification


ROOT = Path('results/rotation_review_20270101')
FIELDS = ('close','ref','upper','lower','amount','flow','industry','allowed','open','high','low')


def filename(year):
    return ROOT/'market'/f'{year}.npz'


def extract(year):
    frames = unpack(tape_path(year))['frames']
    if year==2022:
        frames = frames[-125:]
    members = unpack(DEFAULT/'source/index_member_all.json.gz')
    sectors = ['']+sorted({m['l2_name'] for m in members if m['l2_name']})
    labels = {name:i for i,name in enumerate(sectors)}
    days, offsets, points = [], [0], []
    for f in frames:
        day = f['day'].replace('-','')
        bars, flow, st, limits = (records(kind,day,0) for kind in
                                  ('daily','moneyflow','st_verified','stk_limit'))
        industry = classification(members,day)
        rows = []
        for symbol,b in bars.items():
            code = symbol[:6]
            # 统一按沪深主板与创业板的 100 股买入单位回放。
            if code[:2] not in ('00','30','60') or not b['vol'] or b['vol']<=0:
                continue
            cap = limits.get(symbol)
            if not cap or cap['up_limit'] is None or cap['down_limit'] is None:
                raise ValueError((day,symbol,'缺限价'))
            m = flow.get(symbol)
            net = np.nan
            if m:
                parts = [m[k] for k in ('buy_lg_amount','sell_lg_amount','buy_elg_amount','sell_elg_amount')]
                if all(x is not None and x>=0 for x in parts):
                    net = parts[0]-parts[1]+parts[2]-parts[3]
            sector = labels[industry.get(code,('',''))[1]]
            rows.append((int(code),b['close'],b['pre_close'],cap['up_limit'],cap['down_limit'],
                         b['amount']/10,net,sector,int(symbol not in st),b['open'],b['high'],b['low']))
        values = np.asarray(rows,dtype=np.float64)
        if len(rows)<3000 or min(values[:,1:3].min(),values[:,3].min())<=0:
            raise ValueError(day+' 无效行情')
        points.append(values)
        days.append(f['day'])
        offsets.append(offsets[-1]+len(rows))
        if len(days)%60==0:
            print(day,len(rows),flush=True)
    path = filename(year)
    path.parent.mkdir(parents=True,exist_ok=True)
    temp = path.with_suffix('.part.npz')
    np.savez(temp,days=days,sectors=sectors,points=np.concatenate(points),offsets=offsets,
             market=[f['index'] for f in frames],regime=[f['regime'] for f in frames],fields=FIELDS)
    temp.replace(path)
    print(year,len(days),offsets[-1],flush=True)


def panel(last):
    years = range(2022,last+1)
    codes, days, regime, index = set(), [], [], []
    for year in years:
        with np.load(filename(year),allow_pickle=False) as part:
            if year==2022:
                sectors = part['sectors'].tolist()
            if sectors!=part['sectors'].tolist() or tuple(part['fields'])!=FIELDS:
                raise ValueError('行业或行情字段不一致')
            days.extend(part['days'].tolist())
            index.extend(part['market'].tolist())
            regime.extend(part['regime'].tolist())
            codes.update(np.unique(part['points'][:,0].astype(int)).tolist())
    if (days!=sorted(set(days)) or len(days)!={2025:852,2026:1094}[last]
            or any(date.fromisoformat(d).year>last for d in days)):
        raise ValueError('交易日异常')
    symbols = np.asarray(sorted(codes))
    data = {k:np.full((len(days),len(symbols)),np.nan,
                      dtype=np.float64 if k in ('close','ref','upper','lower') else np.float32)
            for k in FIELDS}
    t = 0
    for year in years:
        with np.load(filename(year),allow_pickle=False) as part:
            points, offsets = part['points'],part['offsets']
            for a,b in zip(offsets,offsets[1:]):
                cols = np.searchsorted(symbols,points[a:b,0].astype(int))
                if len(set(cols))!=b-a:
                    raise ValueError('股票代码冲突')
                for i,k in enumerate(FIELDS,1):
                    data[k][t,cols] = points[a:b,i]
                t += 1
    prev = data['close'][:-1]
    ref = data['ref'][1:]
    # 对齐历史引擎处理前收四舍五入的规则，除权日延用正式参考价。
    delta = np.abs(data['close'][1:]/prev-data['close'][1:]/ref)
    np.copyto(ref,prev,where=delta<=.000051)
    data['returns'] = data['close']/data['ref']-1
    data.update(days=days,symbols=[f'{s:06d}' for s in symbols],sectors=sectors,market=index,regime=regime)
    return data


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('year',type=int,choices=range(2022,2027))
    extract(parser.parse_args().year)
