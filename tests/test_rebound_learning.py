"""只用合成面板验证分市场模型，不访问行情归档。"""

import json

import numpy as np
import pytest

from analysis.rebound_learning import STATES, _target, predict


def _panel():
    rng = np.random.default_rng(812)
    dates = np.arange('2024-12-01', '2027-01-01', dtype='datetime64[D]')
    calendar = dates[np.is_busday(dates)].astype(str).tolist()
    codes = [f'{i:06d}' for i in range(12)]
    shape = (len(calendar), len(codes))
    p = dict(days=calendar, symbols=codes, returns=rng.normal(0, .02, shape),
             amount=rng.uniform(100, 1000, shape), close=np.full(shape, 10.))
    rows, states, info = [], [], []
    for day in calendar:
        if day < '2025':
            continue
        states.append(STATES[len(rows) % 4] if day < '2026' else '反弹')
        rows.append(dict(day=day, picks=codes.copy()))
        info.append({c: dict(original=i+1, leader=rng.random(), persistence=rng.random(),
                             streak=i % 4, excess5=rng.normal(), excess20=rng.normal(),
                             strength=rng.random(), industry=str(i//4))
                     for i, c in enumerate(codes)})
    return p, rows, states, info


def test_independent_quarter_fits_and_fallback():
    p, rows, states, info = _panel()
    scores, log = predict(p, rows, states, info)
    json.dumps([scores, log], allow_nan=False)
    assert len(scores) == len(rows)
    assert [r['state'] for r in log] == list(STATES) * 3
    assert [r['predict_start'] for r in log[::4]] == ['2025-07-01', '2025-10-01', '2026-01-01']
    # 2026 测试期仅有反弹，四个状态仍在年初全部训练。
    assert [r['frozen'] for r in log] == [False] * 8 + [True] * 4
    for r in log:
        assert r['train_days'] >= 18 and r['samples'] == 12*r['train_days']
        assert p['days'].index(r['label_end']) - p['days'].index(r['train_end']) == 6
        assert r['label_end'] < r['predict_start']
        assert r['label_end'] < '2026'
        if r['frozen']:
            assert r['predict_end'] == rows[-1]['day']
    for row, result in zip(rows, scores, strict=True):
        assert list(result) == row['picks']
        np.testing.assert_allclose(sorted(result.values()), np.arange(12) / 11)
        if row['day'] < '2025-07':
            np.testing.assert_allclose(list(result.values()), np.arange(11, -1, -1) / 11)

    for row, state, factors in zip(rows, states, info, strict=True):
        if state == '上涨' and row['day'] < '2025-07':
            for r in factors.values():
                r['leader'] = 1. - r['leader']
    revised, _ = predict(p, rows, states, info)
    changed = {s for s, a, b in zip(states, scores, revised, strict=True) if a != b}
    assert changed == {'上涨'}


def test_prediction_prefix_and_frozen_boundary():
    p, rows, states, info = _panel()
    scores, log = predict(p, rows, states, info)
    for day in ('2025-12-31', '2026-06-30'):
        end = p['days'].index(day) + 1
        n = next(i for i, r in enumerate(rows) if r['day'] > day)
        part = {k: v if k == 'symbols' else v[:end] for k, v in p.items()}
        partial, audit = predict(part, rows[:n], states[:n], info[:n])
        assert scores[:n] == partial
        assert audit == [dict(r, predict_end=min(day, r['predict_end']))
                         for r in log if r['predict_start'] <= day]
    # 当年所有买入日都缺价，若偷用 2026 年标签，样本数会发生变化。
    p['close'][p['days'].index('2026-01-01'):] = np.nan
    assert (scores, log) == predict(p, rows, states, info)


def test_compounded_label_excludes_incomplete_quotes_and_entry_return():
    p, *_ = _panel()
    p['returns'][:] = 0.
    p['returns'][1] = np.nan
    p['returns'][2, 0], p['returns'][6, 0] = .2, -.2
    p['returns'][4, 1] = -.03
    p['returns'][5, 4] = np.nan
    p['close'][1, 5] = np.nan
    ok, values = _target(p, 0, np.arange(6))
    assert ok.tolist() == [True] * 4 + [False, False]
    np.testing.assert_allclose(values, [0., 1/3, 5/6, 5/6])


def test_no_board_and_misalignment():
    p, rows, states, info = _panel()
    rows[0]['picks'] = []
    info[0] = {}
    scores, _ = predict(p, rows, states, info)
    assert scores[0] == {}
    with pytest.raises(ValueError):
        predict(p, rows, states[:-1], info)
    with pytest.raises(ValueError):
        predict(p, rows, states, info[1:] + info[:1])
