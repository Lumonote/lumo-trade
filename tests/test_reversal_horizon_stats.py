import datetime as dt
import json
from itertools import product

import numpy as np
import pytest

from scripts.reversal_horizon_stats import analyze


def fixture_rows():
    days = [(dt.date(2025, 1, 1) + dt.timedelta(days=i)).isoformat() for i in range(485)]
    return [dict(name=b+s, buy=b, sell=s, period=h, nav=[1.]*485, dates=days[:])
            for b,s,h in product(('open','close'), ('open','close'), range(2,11))]


def test_paired_intervals_against_direct_date_resampling():
    rows = fixture_rows()
    rows[4]['nav'][80:190] = [1.1]*110
    rows[4]['nav'][190:] = [1.15]*295
    rows[0]['nav'][250:] = [.98]*235
    result = analyze(rows)
    assert json.loads(json.dumps(result,allow_nan=False)) == result
    assert analyze(rows[::-1]) == result
    assert len(result['comparisons']) == 32
    pair = result['comparisons'][0]
    assert (pair['buy'],pair['sell'],pair['period']) == ('open','open',2)
    assert pair['mean'] == pytest.approx(np.log(1.15/.98)/485)
    rng = np.random.default_rng(42)
    x = np.diff(np.log(rows[4]['nav']), prepend=0.)
    y = x - np.diff(np.log(rows[0]['nav']), prepend=0.)
    for length in (10,20):
        starts = rng.integers(485, size=((485+length-1)//length,5000)).T
        indices = (starts[:,:,None]+np.arange(length)).reshape(5000,-1)[:,:485] % 485
        samples = np.array([v[indices].mean(axis=1) for v in (x,y)])
        errors = samples - np.array([[x.mean()],[y.mean()]])
        max_t = np.abs(errors / samples.std(axis=1,ddof=1)[:,None]).max(axis=0)
        crit = float(np.quantile(max_t,.95))
        assert result['critical'][str(length)] == pytest.approx(crit)
        interval = pair['blocks'][str(length)]
        assert [interval['low'],interval['high']] == pytest.approx(np.quantile(samples[1],[.025,.975]))
        assert interval['sim_low'] == pytest.approx(pair['mean']-crit*samples[1].std(ddof=1))
        assert interval['sim_high'] == pytest.approx(pair['mean']+crit*samples[1].std(ddof=1))


def test_zero_variance_and_bad_inputs():
    rows = fixture_rows()
    result = analyze(rows,draws=4000)
    assert result['critical'] == {'10':0,'20':0}
    assert all(not any(values.values()) for item in result['comparisons'] for values in item['blocks'].values())
    with pytest.raises(ValueError):
        analyze(rows[:-1])
    with pytest.raises(ValueError):
        analyze(rows[:-1] + rows[:1])
    rows[-1]['dates'][0] = '2000-01-01'
    with pytest.raises(ValueError):
        analyze(rows)
    for value in (0.,float('nan'),float('inf')):
        rows = fixture_rows()
        rows[8]['nav'][10] = value
        with pytest.raises(ValueError):
            analyze(rows)
