from copy import deepcopy

import pytest

from analysis.rebound_policy import BASE, GRID, Rule, choose, classify, entry, rank
from scripts.rebound_review import fit, schedule


def test_rebound_needs_index_rise_and_weak_context():
    before = dict(index=90.,flow=-.05,limit_down=15)
    row = dict(index=91.,ma60=100.,ma20=95.,ret20=-.01,breadth=.55,flow=-.02,limit_down=10)
    assert classify(row,before)==('反弹',4)
    assert classify(dict(row,index=90.),before)==('下跌',3)
    assert classify(dict(row,breadth=.54,flow=-.05),before)==('下跌',2)
    assert classify(dict(row,index=100.),before)==('震荡',4)
    assert classify(dict(row,index=100.,ret20=.03),before)==('上涨',4)
    assert classify(row,None)[0]=='下跌'


def test_confirmation_and_off_switch():
    rule = Rule('前日普跌强确认','持续','轻量')
    assert entry(rule,'反弹',4,False,15,[])==(False,90,15)
    assert entry(rule,'反弹',3,False,15,['前日普跌'])==(False,90,15)
    assert entry(rule,'反弹',4,False,15,['前日普跌'])==(True,36,5)
    assert entry(rule,'上涨',4,True,15,[])==(True,90,15)
    assert entry(BASE,'反弹',4,False,15,[])==(False,90,15)


def test_rank_uses_only_available_models():
    names = list('abcdef')
    score = dict.fromkeys(names,0.)
    score['f'] = 1.
    assert rank(names,score,'反弹','模型优先',False)==names
    assert rank(names,score,'反弹','模型优先',True)[0]=='f'
    assert rank(names,score,'震荡','保留前三',True)[:3]==names[:3]
    assert rank(names,score,'反弹','原榜',True)==names
    with pytest.raises(ValueError):
        rank(names,dict(score,a=float('nan')),'反弹','轻量',True)


def test_expanding_windows_do_not_see_next_quarter():
    quarters = [dict(end=f'{2023+i//4}-{3*(i%4+1):02d}-28',nav=1.01**(i+1),weak_nav=.99,n=5,dd=-.10)
                for i in range(12)]
    paths = {c:dict(main=deepcopy(quarters),stress=deepcopy(quarters)) for c in GRID}
    first = fit(paths)[0]
    paths[GRID[-1]]['main'][-1]['weak_nav'] = 1.2
    second = fit(paths)[0]
    assert first[:-1]==second[:-1] and first[-1]!=second[-1]
    assert schedule([dict(day=s) for s in ['2023-10-12','2025-10-12','2026-01-05','2026-12-31']],second)==[
        BASE,GRID[0],GRID[-1],GRID[-1]]
    paths[GRID[-1]]['main'][6]['end'] = '2026-12-31'
    assert choose(paths,6)[0]==GRID[0]
    with pytest.raises(ValueError):
        choose(paths,7)
