"""用合成交易日验证反弹延续预测的标签时点、行业扩散与冻结边界。"""
import json

import numpy as np
import pytest

from analysis.recovery_learning import _diffusion, _target, predict


def _panel():
    rng = np.random.default_rng(718)
    dates = np.arange('2024-12-01', '2027-01-01', dtype='datetime64[D]')
    days = dates[np.is_busday(dates)].astype(str).tolist()
    n = len(days)
    market = 100*np.cumprod(1+rng.normal(0, .01, n))
    p = dict(days=days, market=market.tolist(), sectors=['', '煤炭', '钢铁', '软件'],
             industry=np.tile(np.repeat([1., 2., 3.], 6), (n, 1)),
             allowed=np.ones((n, 18)), returns=rng.normal(0, .01, (n, 18)))
    ind, board = [], []
    for t, day in enumerate(days):
        if day >= '2025':
            ind.append(dict(day=day, index=market[t], ma60=100.,
                            ret5=market[t]/market[t-5]-1, flow=rng.normal(0, .03)))
            board.append({'000001': dict(strength=rng.random())})
    return p, ind, board


@pytest.mark.parametrize('path,expected', [
    ([101, 102, 99, 98, 101], 1), ([100, 101, 99, 98, 110], 0),
    ([101, 102, 103, 104, 100], 0), ([101, 102, 103, np.nan, 105], None),
    ([101, 102, 103, 104], None), ([101, 102, 0, 104, 105], None),
])
def test_entry_and_sustained_label(path, expected):
    for signal in (50., 150.):
        assert _target([signal, 100.] + path, 0) == expected


def test_diffusion_asof_and_secondary_confirmation():
    p, ind, board = _panel()
    t = p['days'].index(ind[0]['day'])
    p['market'][t-4:t+1] = [98., 99., 101., 100., 102.]
    ind[0]['index'] = 102.
    # 两个有效行业，一涨一跌。第三个行业仅四只有效成员。
    p['returns'][t] = [-.01]*5+[.06]+[-.01]*6+[.03]*6
    p['allowed'][t, 12] = 0
    p['industry'][t, 13] = 0
    assert _diffusion(p, t) == .5
    out, log = predict(p, ind[:1], board[:1])
    assert out == [dict(diffusion=.5, confirm=True, prob=.5, ready=False)]
    assert not log
    p['returns'][t, 5] = np.nan
    assert not predict(p, ind[:1], board[:1])[0][0]['confirm']
    p['allowed'][t] = 0
    assert predict(p, ind[:1], board[:1])[0][0]['diffusion'] == 0.


def test_expanding_fits_and_freeze():
    p, ind, board = _panel()
    out, log = predict(p, ind, board)
    json.dumps([out, log], allow_nan=False)
    assert len(out) == len(ind)
    assert [r['predict_start'] for r in log] == [
        '2025-04-01', '2025-07-01', '2025-10-01', '2026-01-01']
    assert [r['frozen'] for r in log] == [False]*3+[True]
    assert log[-1]['predict_end'] == ind[-1]['day']
    for r in log:
        assert r['state'] == '反弹延续'
        assert r['train_days'] == r['samples'] >= 40
        assert r['label_end'] < r['predict_start'] and r['label_end'] < '2026'
        assert p['days'].index(r['label_end'])-p['days'].index(r['train_end']) == 6
    for f, d in zip(out, ind, strict=True):
        assert f['ready'] == (d['day'] >= '2025-04')
        assert 0 <= f['prob'] <= 1 and 0 <= f['diffusion'] <= 1
        assert f['ready'] or f['prob'] == .5


def test_prefix_and_heldout_year_changes():
    p, ind, board = _panel()
    out, log = predict(p, ind, board)
    for day in ('2025-08-06', '2025-12-31', '2026-06-30'):
        n = next(i for i, d in enumerate(ind) if d['day'] > day)
        end = p['days'].index(day)+1
        part = {k: v if k == 'sectors' else v[:end] for k, v in p.items()}
        result, audit = predict(part, ind[:n], board[:n])
        assert result == out[:n]
        assert audit == [dict(r, predict_end=min(day, r['predict_end']))
                         for r in log if r['predict_start'] <= day]
    # 改变冻结年一月的行情。二月之后没有重训，历史冲击离开观察窗口后预测应完全一致。
    for d in ind:
        if d['day'].startswith('2026-01'):
            d['index'] = 50.
            p['market'][p['days'].index(d['day'])] = 50.
    changed, audit = predict(p, ind, board)
    assert audit == log
    assert changed != out
    assert all(a == b for a, b, d in zip(changed, out, ind, strict=True)
               if d['day'] < '2026' or d['day'] >= '2026-03')


def test_invalid_observations_and_single_class_fallback():
    p, ind, board = _panel()
    ind[-1]['flow'] = None
    out, _ = predict(p, ind, board)
    assert out[-2]['ready'] and not out[-1]['ready']
    p['market'] = [100.]*len(p['days'])
    for d in ind:
        d['index'] = 100.
    out, log = predict(p, ind, board)
    assert not log and all(not r['ready'] and r['prob'] == .5 for r in out)


def test_alignment_and_empty_input():
    p, ind, board = _panel()
    assert predict(p, [], []) == ([], [])
    with pytest.raises(ValueError):
        predict(p, ind, board[:-1])
    with pytest.raises(ValueError):
        predict(p, ind[:2]+ind[3:], board[:-1])
    with pytest.raises(ValueError):
        predict(p, [dict(ind[0], index=-1)], board[:1])
