from copy import deepcopy

import pytest

from analysis.leader_trend import BASE, GRID, Setting, choose, rerank
from scripts.leader_review import attribution, fit, rollout


def trials():
    path = [dict(end=f'{2023+i//4}-{3*(1+i%4):02d}-28',n=5,dd=-.10,nav=1.02**(i+1))
            for i in range(12)]
    return {c:dict(main=deepcopy(path),stress=deepcopy(path)) for c in GRID}


def test_ranking_preserves_head_and_requires_both_for_bonus():
    names = list('abcdef')
    f = {s:dict(leader=.5,persistence=.5) for s in names}
    f['b']['leader'] = 1.
    f['c'].update(leader=.9,persistence=.9)
    assert rerank(names,f,'原榜')==names
    assert rerank(names,f,'保留前二')[:2]==['a','b']
    assert rerank(names,f,'双强确认')==list('cabdef')
    # 龙头优先时 b 得 0.8417，c 得 0.7833。双强确认才会将 c 提到榜首。
    assert rerank(names,f,'龙头优先')[:2]==['b','c']
    assert rerank([],{},'原榜')==[]
    with pytest.raises(ValueError):
        rerank(names[:-1],f,'双强确认')
    f['a']['persistence'] = float('nan')
    with pytest.raises(ValueError):
        rerank(names,f,'保留前二')


def test_lock_prefix_and_rollover():
    paths = trials()
    assert len(paths)==81
    before = fit(paths)[0]
    paths[GRID[-1]]['main'][-1]['nav'] = 2.
    after = fit(paths)[0]
    assert before[:-1]==after[:-1] and before[-1]!=after[-1]
    assert after[-1]['train_end']<'2026'
    dates = ['2023-12-29','2024-01-02','2025-12-31','2026-01-05','2026-12-31']
    assert rollout([dict(day=d) for d in dates],after)==[BASE,GRID[0],GRID[0],GRID[-1],GRID[-1]]
    assert Setting(**after[-1]['config'])==GRID[-1]


def test_bad_calendar_and_ineligible_fallback():
    paths = trials()
    for p in paths.values():
        p['main'][1]['dd'] = -.31
    assert choose(paths,4)[0]==BASE
    paths[GRID[-1]]['stress'][4]['end'] = '2026-01-05'
    assert choose(paths,4)[0]==BASE
    with pytest.raises(ValueError):
        choose(paths,5)
    paths[GRID[0]]['main'][-1]['end'] = '2026-01-05'
    with pytest.raises(ValueError):
        choose(paths,12)
    paths.pop(GRID[0])
    with pytest.raises(ValueError):
        choose(paths,4)


def test_entry_matches_include_open_pnl_and_reject_lost_cash():
    def account(offset,day):
        return dict(summary=dict(end_value=100009+offset),
                    trades=[dict(buy='2026-02-02',code='a',pnl=10+offset)],
                    holdings=[dict(buy=day,code='b',pnl=-1)])
    a,b = account(0,'2026-02-03'),account(2,'2026-02-04')
    rows = attribution(a,b)
    assert [r['group'] for r in rows]==['共同买入','仅重排买入','仅全开买入']
    b['summary']['end_value'] += 1
    with pytest.raises(ValueError):
        attribution(a,b)
