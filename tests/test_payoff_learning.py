"""盈亏预测的合成路径测试，不依赖本地归档。"""

import json

import numpy as np
import pytest

from analysis.payoff_learning import _targets, predict


def _panel():
    rng = np.random.default_rng(62)
    dates = np.arange('2022-12-01', '2027-01-01', dtype='datetime64[D]')
    calendar = dates[np.is_busday(dates)].astype(str).tolist()
    codes = [f'{i:06d}' for i in range(12)]
    shape = (len(calendar), len(codes))
    p = dict(days=calendar, symbols=codes, amount=rng.uniform(100, 500, shape),
             close=np.full(shape, 10.), returns=rng.normal(0., .01, shape))
    # 前六只温和上涨，后六只波动且偏弱，方便验证胜率和条件幅度的学习方向。
    p['returns'][:, :6] += .005
    p['returns'][:, 6:] = p['returns'][:, 6:] * 3 - .009
    rows, info = [], []
    for day in calendar:
        if day < '2023' or '2023-07' <= day < '2025-10':
            continue
        rows.append(dict(day=day, picks=codes.copy()))
        info.append({c: dict(original=i+1, leader=rng.random(), persistence=rng.random(),
                             streak=i % 3, excess5=rng.normal(0., .05), excess20=rng.normal(0., .1),
                             strength=rng.random(), industry=str(i // 3))
                     for i, c in enumerate(codes)})
    return p, rows, info


def test_net_labels_and_adverse_path_require_complete_quotes():
    p = dict(close=np.ones((7, 5)), returns=np.zeros((7, 5)))
    p['returns'][1] = np.nan
    p['returns'][2, 0] = -.1
    p['returns'][6, 0] = .2
    p['returns'][3, 1] = np.nan
    p['close'][1, 2] = np.nan
    p['returns'][2, 3] = .01
    ok, net, mae = _targets(p, 0, np.arange(5))
    assert ok.tolist() == [True, False, False, True, True]
    np.testing.assert_allclose(net, [.077, .007, -.003])
    np.testing.assert_allclose(mae, [.103, 0., .003])
    with pytest.raises(ValueError):
        _targets(p, 1, np.arange(5))


def test_training_log_and_individual_payoff_identities():
    p, rows, info = _panel()
    scores, log = predict(p, rows, info)
    json.dumps([scores, log], allow_nan=False)
    assert [r['predict_start'] for r in log] == ['2023-04-03', '2025-10-01', '2026-01-01']
    assert [r['frozen'] for r in log] == [False, False, True]
    assert log[-1]['label_end'] == '2025-12-31'
    for record in log:
        assert record['state'] == '盈亏比'
        assert record['samples'] == record['train_days'] * 12
        assert record['train_start'] == rows[0]['day']
        assert record['label_end'] < record['predict_start']
        assert p['days'].index(record['label_end']) - p['days'].index(record['train_end']) == 6
    for row, result in zip(rows, scores, strict=True):
        assert list(result) == row['picks']
        for s in result.values():
            assert s['ready'] is (row['day'] >= '2023-04')
            assert all(type(v) is float for k, v in s.items() if k != 'ready')
            assert 0 < s['win'] < 1
            assert min(s['gain'], s['loss'], s['mae']) >= .001
            assert s['ratio'] == s['gain'] / s['loss']
            assert s['edge'] == s['win']*s['gain'] - (1.-s['win'])*s['loss']
            assert s['mae'] >= (1.-s['win'])*s['loss']
    for field in ('win', 'loss', 'mae'):
        values = np.array([[s[field] for s in result.values()] for result in scores[-100:]])
        diff = values[:, :6].mean() - values[:, 6:].mean()
        assert diff > 0 if field == 'win' else diff < 0


def test_frozen_year_and_quarter_prefix_do_not_depend_on_future_labels():
    p, rows, info = _panel()
    scores, log = predict(p, rows, info)
    for day in ('2023-06-30', '2025-12-31', '2026-06-30'):
        end = p['days'].index(day) + 1
        n = next(i for i, r in enumerate(rows) if r['day'] > day)
        cut = {k: v if k == 'symbols' else v[:end] for k, v in p.items()}
        partial, audit = predict(cut, rows[:n], info[:n])
        assert scores[:n] == partial
        assert audit == [dict(r, predict_end=min(day, r['predict_end']))
                         for r in log if r['predict_start'] <= day]
    # 收盘价只用于确认买入日可用，屏蔽留出年度的全部入场标签不应影响预测。
    p['close'][p['days'].index('2026-01-01'):] = np.nan
    assert (scores, log) == predict(p, rows, info)


def test_single_class_empty_board_and_bad_dates():
    p, rows, info = _panel()
    p['returns'][:] = .01
    rows[0]['picks'], info[0] = [], {}
    scores, log = predict(p, rows, info)
    assert scores[0] == {} and not log
    assert all(not s['ready'] and s['edge'] == 0 and s['ratio'] == 1
               for result in scores for s in result.values())
    with pytest.raises(ValueError):
        predict(p, rows[::-1], info)
    with pytest.raises(ValueError):
        predict(p, rows, info[1:])
