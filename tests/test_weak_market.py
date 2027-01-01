import math
from copy import deepcopy

import pytest

from analysis.weak_market import BASE, GRID, Plan, choose, limits, reorder, state, strength
from scripts.weak_review import fit, paths, schedule, segment


def test_signal_lag_and_conditional_caps():
    d = dict(index=101.,ma20=102.,ma60=100.,ret5=-.01,ret20=.04,breadth5=.47,breadth20=.39)
    c = Plan('均衡','仅风险期','广度恶化')
    assert state(d)=='预警' and limits(c,state(d),d)==(60,.07)
    assert limits(c,'预警',dict(d,breadth20=.40))==(90,.07)
    assert state(dict(d,index=99.))=='弱势'
    assert limits(c,'弱势',d)==(45,.05)
    assert state(dict(d,ret5=.01))=='常态'
    assert limits(c,'常态',d)==(90,0)
    assert limits(BASE,'弱势',d)==(90,0.)
    assert limits(Plan('均衡','紧','临界防守'),'预警',dict(d,index=103.))==(90,.04)
    with pytest.raises(ValueError):
        state(dict(d,ma60=math.nan))


def test_relative_strength_compounds_and_changes_by_regime():
    d = dict(ret5=-.02,ret20=-.05)
    high = strength([.01]*20,d)
    assert high['excess5']==pytest.approx(1.01**5-1+.02)
    assert high['excess20']==pytest.approx(1.01**20-1+.05)
    assert high['strength']>strength([.01]*20,dict(ret5=.1,ret20=.3))['strength']
    codes = list('abcd')
    info = {s:strength([-.02]*20,d) for s in codes}
    info['c'] = high
    assert reorder(codes,info,'仅预警调整','常态')==codes
    assert reorder(codes,info,'仅预警调整','预警')[0]=='c'
    assert reorder(codes,info,'保留前二','预警')[:2]==['a','b']
    with pytest.raises(ValueError):
        strength([0.]*19,d)


def test_weak_returns_use_prior_close_and_include_cash():
    curve = [dict(day=f'2024-03-0{i}',nav=x,exposure=w,dd=0.)
             for i,(x,w) in enumerate([(1,.8),(.90,0.),(.90,.5),(.99,0.)],1)]
    r = dict(curve=curve,trades=[],summary=dict(account_return=-.01),
             annual=[dict(year='2024',account_return=-.01)])
    regimes = ['常态','弱势','弱势','预警']
    assert paths(r,regimes)[-1]['weak_nav']==.90
    s = segment(r,regimes)['2024']['弱势']
    assert s['days']==2 and s['active']==1
    assert s['pnl']==pytest.approx(-10000.) and s['exposure']==.4
    assert s['factor']==.90
    with pytest.raises(ValueError):
        paths(r,regimes[1:])


def test_expanding_selection_ignores_future_and_locks_full_year():
    record = [dict(end=f'{2023+i//4}-{3*(i%4+1):02d}-28',nav=1.01**(i+1),weak_nav=.99,n=5,dd=-.10)
              for i in range(12)]
    trials = {c:dict(main=deepcopy(record),stress=deepcopy(record)) for c in GRID}
    before = fit(trials)[0]
    trials[GRID[-1]]['main'][-1]['weak_nav'] = 1.1
    after = fit(trials)[0]
    assert before[:-1]==after[:-1] and before[-1]!=after[-1]
    assert schedule([dict(day=s) for s in ['2023-06-02','2025-12-31','2026-01-05','2026-12-31']],after)==[
        BASE,GRID[0],GRID[-1],GRID[-1]]
    trials[GRID[-1]]['stress'][6]['end'] = '2026-01-05'
    assert choose(trials,6)[0]==GRID[0]
    with pytest.raises(ValueError):
        choose(trials,7)
    with pytest.raises(ValueError):
        choose(trials,13)
