"""固定的合成净值，不读取历史交易数据。"""
from copy import deepcopy
from datetime import date, timedelta
import json

import numpy as np
import pytest

from analysis.reversal_statistics import describe_selection, paired, score, select_config


def report(nav, n=30, exposure=.05):
    values = np.asarray(nav, dtype=float)
    peaks = np.maximum.accumulate(np.r_[1.,values])[1:]
    drawdowns = values/peaks - 1
    curve = [dict(day=(date(2025,1,1)+timedelta(days=t)).isoformat(), nav=float(v), dd=float(d))
             for t,(v,d) in enumerate(zip(values, drawdowns))]
    return dict(curve=curve, summary=dict(n=n, wins=n//2, account_return=float(values[-1]-1),
                                         max_dd=float(drawdowns.min()), capital_utilization=exposure,
                                         fees=0., win_rate=.5 if n else None))


def test_unequal_quarter_lengths_and_drawdown_penalty():
    # 9 日四段终值为 1.1 / 1.1 / 1.2 / 1.25，平段不计盈利。
    path = report([1,1,1.1,1,1.1,1.15,1.2,1.21,1.25])
    assert score(path) == pytest.approx(100*(.25-.75*(1-1/1.1)+.1*(.75-.5)))
    assert score(report([1,1.1])) == pytest.approx(10)
    assert '30' in describe_selection() and '5%' in describe_selection()
    # 同终值、同回撤的情况下，收益分布更均匀者优先。
    steady = report([1,1.05,1.06,1.07,1.08,1.09,1.10,1.12])
    late = report([1]*7+[1.12])
    assert select_config([late,steady]) == 1
    volatile = report([1,1.2,.8,.9,.95,1,1.1,1.13])
    assert select_config([volatile,steady]) == 1


def test_eligibility_ties_and_fallback_do_not_mutate_candidates():
    low = report([1]*5+[.9])
    candidates = [report([1]*6,0,0), report([1]*5+[2],29), report([1]*5+[2],120,.049)]
    candidates += [low]*5
    saved = deepcopy(candidates)
    assert select_config(candidates) == 3
    assert candidates == saved
    assert select_config([report([1]*6,n) for n in (2,20,29,29,20)]) == 2
    with pytest.raises(ValueError):
        select_config([])
    with pytest.raises(ValueError):
        select_config([low, report([1]*7)])


@pytest.mark.parametrize('n',[40, 63, 242])
def test_paired_against_direct_circular_indices(n):
    x = np.sin(np.arange(n)/4)/1000
    y = np.cos(np.arange(n)/8)/1000
    x[0] = y[0] = 0.
    x[8:20] = y[8:20] = 0.
    a, b = report(np.exp(x.cumsum())), report(np.exp(y.cumsum()))
    expected = 10000*(y-x)
    starts = np.random.default_rng(42).integers(n, size=(5000,(n+19)//20))
    indices = (starts[:,:,None]+np.arange(20)).reshape(5000,-1)[:,:n]%n
    lo, hi = np.quantile(expected[indices].mean(axis=1),[.025,.975])
    result = paired(a,b)
    assert result == pytest.approx(dict(mean=expected.mean(),low=lo,high=hi))
    assert paired(b,a) == pytest.approx(dict(mean=-expected.mean(),low=-hi,high=-lo))
    assert result == json.loads(json.dumps(paired(a,b), allow_nan=False))
    assert paired(a,a) == dict(mean=0.,low=0.,high=0.)


def test_reject_misaligned_or_invalid_curves():
    a = report([1]*30)
    with pytest.raises(ValueError):
        paired(a,report([1]*29))
    with pytest.raises(ValueError):
        paired(a,report([1]*29+[0]))
    with pytest.raises(ValueError):
        paired(report([1]*20),report([1]*20))
    b = deepcopy(a)
    b['curve'][0]['day'] = b['curve'][1]['day']
    with pytest.raises(ValueError):
        paired(a,b)
