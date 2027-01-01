from types import SimpleNamespace

import pytest

from analysis.regime_rotation import GRID, INITIAL, Policy, allocation, choose, classify, horizon, rank
from scripts.regime_review import apply_schedule, fit


def day(number,**kw):
    r = dict(day=f'2025-03-{number:02d}',index=100,ma20=98,ma60=99,ma120=95,
             slope=.01,ret5=.01,ret20=.02,ret60=.04,count=4000,breadth=.6,
             breadth20=.62,breadth5=.56,limit_up=50,limit_down=10,turnover=1.1,
             concentration=.5,flow=.01)
    return {**r,**kw}


def test_five_regimes_and_cooldown_never_relabel_prior_dates():
    rows = [day(1,ret20=.04),day(2),day(3,index=95),day(4,limit_down=150),day(5),
            day(6),day(7,index=90,slope=-.03,breadth20=.4)]
    states = classify(rows)
    assert states == [0,1,2,3,3,1,4]
    for i in range(len(rows)):
        assert classify(rows[:i])==states[:i]
    with pytest.raises(ValueError):
        classify([day(3),day(2)])


def test_preserved_slots_and_specialists_can_diverge():
    pool = dict(tree=['a','b','c'],high=['d','e','f'],dry=['f','d','e'],blend=['c','b','a'])
    quotes = {c:SimpleNamespace(valid=True,industry='sector') for c in 'abcdef'}
    prior = SimpleNamespace(style='blend',filter=True,period=15)
    assert rank(0,'形态优先',pool,[],quotes)[0]=='d'
    assert rank(2,'形态优先',pool,[],quotes)[0]=='f'
    assert rank(3,'模型优先',pool,[],quotes)==[]
    assert rank(0,'基准前2名',pool,[],quotes,prior)[:2]==['c','b']
    assert rank(0,INITIAL.ranking,pool,[],quotes,prior)==pool['blend']
    c = Policy('高参与','原滚动','基准前5名',True)
    assert horizon(c,0,prior)==15
    assert allocation(day(1),0,'neutral',c,prior,.39)==(90,True)
    assert allocation(day(1),0,'neutral',c,prior,.4)==(90,False)
    assert allocation(day(1),3,'neutral',c,prior,.9)==(35,True)
    assert allocation(day(1,index=96),4,'neutral',c,prior,.9)==(40,True)
    assert allocation(day(1),1,'risk_off',GRID[0])==(30,False)


def path(r):
    return [dict(nav=(1+r)**(i+1),dd=-.05,n=10,end=f'{2023+i//4}-{3*(i%4+1):02}-28') for i in range(12)]


def test_quarter_selection_has_no_future_access_and_no_refit_in_holdout():
    assert len(set(GRID))==110
    candidates = {c:dict(main=path(-.01),stress=path(-.02)) for c in GRID}
    assert choose(candidates,4)[0]==INITIAL
    candidates[GRID[0]] = dict(main=path(.01),stress=path(.008))
    candidates[GRID[1]] = dict(main=path(.05),stress=path(.04))
    saved = choose(candidates,4)
    candidates[GRID[1]]['main'][4:] = path(-.1)[4:]
    assert saved==choose(candidates,4)
    steps,_ = fit(candidates)
    dates = [dict(day=d) for d in ('2023-12-29','2024-01-02','2026-01-05','2026-12-31')]
    assert apply_schedule(dates,steps)==[INITIAL,GRID[1],GRID[0],GRID[0]]
    candidates[GRID[0]]['main'][-1]['end']='2026-01-01'
    with pytest.raises(ValueError,match='越界'):
        choose(candidates,12)
