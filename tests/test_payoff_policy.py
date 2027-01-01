from math import log
import pytest

from analysis.payoff_policy import GRID, OFF, admission, budget, choose, cold_metrics, rank


def test_only_confirmed_weak_rebounds_can_override_old_gate():
    signal = dict(prob=.5,ready=True,confirm=True,diffusion=.5)
    def permit(**kwargs):
        return admission('二次确认','反弹',3,dict(signal,**kwargs),False,15)
    assert permit()==(True,18,5)
    for change in [dict(confirm=False),dict(ready=False),dict(prob=.49),dict(diffusion=.49)]:
        assert permit(**change)==(False,0,15)
    assert admission('试仓','下跌',4,signal,False,10)==(False,0,10)
    assert admission(OFF,'反弹',4,signal,False,15)==(False,90,15)
    assert admission('试仓','上涨',4,signal,True,15)==(True,90,15)


def test_rank_veto_and_model_warmup():
    codes = ['a','b','c']
    p = {x:dict(ready=True,ratio=r,edge=e,mae=.05) for x,r,e in zip(codes,[2.,.8,1.2],[-.01,.02,.01])}
    assert rank(codes,p,'弱势择优','常态')==(codes,set(codes))
    ordered,allowed = rank(codes,p,'弱势择优','弱势')
    assert ordered[0]=='c' and allowed=={'c'}
    p['c']['ready'] = False
    assert rank(codes,p,'高盈亏比','弱势')==(codes,set(codes))
    with pytest.raises(ValueError):
        rank(codes[:1],p,'净收益','弱势')


def test_volatility_changes_all_new_order_limits():
    assert budget(OFF,'预警',.02,90)==(90,None)
    assert budget('回撤优先','常态',.01,90)==(90,(18.,1.5,.04,.5))
    cap,b = budget('回撤优先','弱势',.03,18)
    assert cap==8
    assert b==pytest.approx((8.1,.675,.04,.5))
    with pytest.raises(ValueError):
        budget('防守','弱势',float('nan'),18)


def trial():
    rows = [dict(n=12,dd=-.1,end=f'2023-{m:02}-28',nav=1.1,weak_nav=1.02) for m in (3,6,9,12)]
    paths = {f'0+{d}':[dict(x) for x in rows] for d in (0,5,10)}
    paths.update({f'{i}+0':[rows[i]] for i in range(1,4)})
    return dict(main=rows,stress=rows,starts=paths)


def test_empty_account_validation_changes_winner_and_ignores_future():
    trials = {c:trial() for c in GRID}
    c,stats = choose(trials,4)
    assert c==GRID[0] and stats[c]['cold']==pytest.approx(log(1.1))
    trials[c]['starts']['0+5'].append(dict(nav=.01,weak_nav=.01))
    assert choose(trials,4)==(c,stats)
    trials[c]['starts']['0+5'][3]['nav'] = .6
    winner,s = choose(trials,4)
    assert winner!=c and not s[c]['eligible']
    assert cold_metrics(trials[c]['starts'],4)['cold_min']==pytest.approx(-.4)
    trials[c]['starts']['0+10'][3]['end'] = '2024-01-01'
    with pytest.raises(ValueError):
        choose(trials,4)
