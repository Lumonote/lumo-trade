"""横截面选股的合成样本，不依赖本地行情和回测结果。"""
import numpy as np
import pytest

from analysis.cycle_ranking import describe_ranking, factor_matrix, score_styles
from analysis.portfolio_signals import match_style


def sample(n):
    return dict(changes=np.zeros((n, 20)), amount=np.full(n, 5000.), flow=np.full(n, 100.),
                peer=np.full(n, .6), eligible=np.ones(n, bool), reversal=np.ones(n, bool))


def leader(gain=.12, pullback=.05, today=0.):
    last = 1 + gain
    path = np.array([1.] * 18 + [last / (1 - pullback), last / (1 + today), last])
    return path[1:] / path[:-1] - 1


def test_empty_and_tied_ranks():
    for n in (0, 1, 8):
        result = score_styles(**sample(n))
        batch = sample(n)
        batch.pop('reversal')
        np.testing.assert_array_equal(factor_matrix(**batch), np.full((n, 5), 50.))
        assert set(result) == {'low_vol', 'reversal', 'leader'}
        for key, (mask, values) in result.items():
            assert mask.shape == values.shape == (n,)
            assert mask.dtype == bool
            assert (mask == (key != 'leader')).all()
            assert (values == (0. if key == 'leader' else 50.)).all()
    assert '等权' in describe_ranking()


def test_invalid_rows_do_not_distort_valid_scores():
    batch = sample(13)
    batch['eligible'] = np.ones(13)
    batch['eligible'][1] = np.nan
    batch['eligible'][2] = 0
    batch['amount'][3:6] = [0., -1., np.nan]
    batch['flow'][6] = np.inf
    batch['peer'][7:10] = [-.001, 1.001, None]
    batch['changes'][10:, 12] = [np.nan, -1., np.inf]
    with np.errstate(all='raise'):
        result = score_styles(**batch)
        batch.pop('reversal')
        matrix = factor_matrix(**batch)
    np.testing.assert_array_equal(matrix[0], np.full(5, 50.))
    np.testing.assert_array_equal(matrix[1:], np.zeros((12, 5)))
    for key, (mask, values) in result.items():
        assert np.isfinite(values).all()
        assert not mask[1:].any() and not values[1:].any()
        assert values[0] == (0. if key == 'leader' else 50.)


def test_original_reversal_includes_small_and_negative_flow_stocks():
    batch = sample(5)
    batch['amount'][1] = 4999.99
    batch['flow'][2:4] = [0., -20.]
    batch['reversal'][4] = False
    out = score_styles(**batch)
    assert out['reversal'][0].tolist() == [True, True, True, True, False]
    assert out['low_vol'][0].tolist() == [True, False, False, False, True]
    assert out['reversal'][1][0] == out['low_vol'][1][0] == out['low_vol'][1][4]


def test_low_volatility_return_and_std_boundaries():
    batch = sample(6)
    batch['changes'][:4, -1] = [-.02, .02, -.02001, .02001]
    batch['changes'][4] = [-.015, .015] * 10
    batch['changes'][5] = [-.01501, .01501] * 10
    assert score_styles(**batch)['low_vol'][0].tolist() == [True, True, False, False, True, False]


def test_leader_price_and_turnover_boundaries():
    batch = sample(10)
    batch['changes'][:] = [leader(gain=.10), leader(gain=.09999), leader(pullback=.02),
                           leader(pullback=.01999), leader(pullback=.10), leader(pullback=.10001),
                           leader(today=.01), leader(today=-.04), leader(today=.0101), leader(today=-.0401)]
    assert score_styles(**batch)['leader'][0].tolist() == [
        True, False, True, False, True, False, True, True, False, False]
    batch['flow'][0] = 0.
    batch['amount'][2] = 4999.
    assert not score_styles(**batch)['leader'][0][:4].any()


def test_ranks_are_cross_sectional_order_invariant_and_tied():
    batch = sample(4)
    batch['peer'][:] = [.2, .9, .9, .9]
    batch['flow'][:] = [100., 100., 200., 300.]
    batch['amount'][:] = [5000., 5000., 10000., 10000.]
    scores = score_styles(**batch)['reversal'][1]
    assert np.all(np.diff(scores) > 0)
    assert scores[1] - scores[0] == pytest.approx(10.)
    assert scores[2] - scores[1] == pytest.approx(10.)
    assert scores[3] - scores[2] == pytest.approx(10.)
    reverse = score_styles(**{name: array[::-1] for name, array in batch.items()})['reversal'][1]
    np.testing.assert_allclose(scores, reverse[::-1])


def test_trend_caps_extreme_readings():
    batch = sample(20)
    batch['changes'][:, -1] = np.arange(1, 21) * .001
    batch['changes'][:, 0] = -.01
    scores = score_styles(**batch)['reversal'][1]
    # 风险调整趋势在高分段封顶，最后两只中波动更大的一只不再享受更高趋势分。
    assert scores[-1] < scores[-2]
    batch.pop('reversal')
    matrix = factor_matrix(**batch)
    assert matrix[-1, 0] < matrix[-2, 0]
    assert matrix[-1, 1] == matrix[-2, 1] == 90.


def test_factor_column_order_and_equal_weight_reference():
    batch = sample(4)
    batch['changes'][:, -1] = [0., .1, -.1, 0.]
    batch['peer'][:] = [.5, .9, .5, .1]
    batch['amount'][:] = [10000., 5000., 20000., 5000.]
    batch['flow'][:] = [100., -100., 400., 50.]
    scores = score_styles(**batch)['reversal'][1]
    batch.pop('reversal')
    matrix = factor_matrix(**batch)
    np.testing.assert_array_equal(matrix, [
        [75., 50., 50., 50., 62.5],
        [25., 87.5, 12.5, 87.5, 25.],
        [25., 12.5, 87.5, 50., 87.5],
        [75., 50., 50., 12.5, 25.],
    ])
    np.testing.assert_array_equal(scores, [57.5, 47.5, 52.5, 42.5])
    np.testing.assert_array_equal(matrix.mean(axis=1), scores)


def test_matrix_mean_exactly_reproduces_style_scores():
    rng = np.random.default_rng(39)
    batch = sample(357)
    batch['changes'][:] = rng.normal(.003, .015, (357, 20))
    batch['changes'][0] = leader()
    batch['changes'][1] = 0
    batch['amount'] += rng.uniform(0., 10000., 357)
    batch['flow'][2:] = rng.normal(0., 300., 355)
    batch['peer'][:] = rng.uniform(0., 1., 357)
    batch['eligible'][4::17] = False
    batch['reversal'][2::4] = False
    styles = score_styles(**batch)
    batch.pop('reversal')
    matrix = factor_matrix(**batch)
    assert np.isfinite(matrix).all() and (matrix >= 0.).all() and (matrix <= 100.).all()
    for mask, scores in styles.values():
        assert mask.any()
        np.testing.assert_array_equal(np.where(mask, matrix.mean(axis=1), 0.), scores)
    assert matrix[2].any() and not styles['reversal'][0][2]


@pytest.mark.parametrize('shape', [(1, 21), (1, 19), (20,), (1, 20, 1)])
def test_bad_input_shapes_fail_loudly(shape):
    with pytest.raises(ValueError):
        score_styles(**dict(sample(1), changes=np.zeros(shape)))
    with pytest.raises(ValueError):
        score_styles(**dict(sample(1), peer=np.zeros((1, 1))))


def test_mask_consistent_with_portfolio_signal_templates():
    batch = sample(200)
    rng = np.random.default_rng(42)
    batch['changes'][:] = rng.normal(.003, .015, size=(200, 20))
    result = score_styles(**batch)
    for i, history in enumerate(batch['changes']):
        bars = [dict(close=float(price)) for price in np.cumprod(np.r_[1., 1 + history])]
        for style, minimum, maximum in [('leader', -.04, .01), ('low_vol', -.02, .02)]:
            expected = minimum <= history[-1] <= maximum and match_style(style, bars, None)
            assert result[style][0][i] == expected
