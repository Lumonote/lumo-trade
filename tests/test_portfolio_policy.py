"""组合预算只使用当期快照，不通过准备好的测试数据库取行情。"""
from types import SimpleNamespace

import pytest

from analysis.portfolio_policy import allocate, correlation, normalize, weights


def legs(*sizes):
    return [dict(name=str(i), weight=w, period=i+2) for i, w in enumerate(sizes)]


def quote(price=10, industry='软件', theme='云', **kw):
    return SimpleNamespace(close=price, industry=industry, theme=theme, **kw)


def choose(signals, quotes, *, sizes=(100,), held=(), cash=100000, regime='neutral',
           skips=None, health=None, **cfg):
    return allocate(legs(*sizes), normalize(cfg), signals, quotes, held, equity=100000,
                    cash=cash, regime=regime, health=health, skips=skips)


@pytest.mark.parametrize('raw', [
    {'cash_pct': -1}, {'daily_limit': 2.0}, {'max_positions': True}, {'correlation': 1.01},
    {'take_profit': float('inf')}, {'stop_loss': float('nan')}, {'stamp_tax': '2'},
    {'allocation': 'oracle'}, {'sector_cap': 25}, {'price_type': 'noon'}, {'risk_gate': 1}, [],
])
def test_invalid_policy(raw):
    with pytest.raises(ValueError):
        normalize(raw)


def test_normalize_has_no_shared_mutation():
    a = normalize()
    a.update(daily_limit=20)
    assert normalize()['daily_limit'] == 5
    assert normalize(a) == a


def test_regime_and_health_caps():
    rules = legs(70, 30)
    assert weights(rules, normalize(), 'neutral') == [63, 27]
    assert weights(rules, normalize(), 'risk_off') == [21, 9]
    assert weights(rules, normalize(), 'halt') == [0, 0]
    assert weights(rules, normalize(), None) == [0, 0]
    assert weights(rules, normalize({'allocation': 'equal'}), 'neutral') == [45, 45]
    cfg = normalize({'risk_gate': False, 'health_gate': True})
    assert weights(rules, cfg, 'halt', ['watch','paused']) == [31.5, 0]
    assert weights(rules, cfg, 'neutral', ['active','testing']) == [63, 27]
    with pytest.raises(ValueError):
        weights(rules, cfg, 'neutral', ['active'])


def test_dynamic_weights_preserve_cash_and_split_repeated_styles():
    styles = ('low_vol', 'rebound', 'reversal', 'trend', 'accum', 'leader')
    rules = [dict(leg, style=s) for leg, s in zip(legs(16, 16, 17, 17, 17, 17), styles)]
    cfg = normalize({'allocation': 'dynamic'})
    assert weights(rules, cfg, 'risk_on') == pytest.approx([10, 0, 15, 30, 10, 25])
    assert weights(rules, cfg, 'neutral') == pytest.approx([25, 10, 15, 10, 10, 10])
    assert weights(rules, cfg, 'risk_off') == pytest.approx([20, 0, 5, 0, 5, 0])
    assert weights(rules, cfg, 'recovery') == pytest.approx([10, 20, 20, 5, 10, 5])
    assert sum(weights(rules, dict(cfg, cash_pct=45), 'risk_on')) == pytest.approx(55)
    assert not any(weights(rules, cfg, 'halt'))
    repeated = [dict(leg, style='trend') for leg in legs(30, 70)]
    assert weights(repeated, cfg, 'risk_on') == [27, 63]
    assert weights(repeated, cfg, 'risk_off') == [0, 0]
    repeated[1].pop('style')
    assert weights(repeated, cfg, 'risk_off') == [0, 21]


def test_inverse_volatility_and_paired_correlation():
    rules = legs(50, 50)
    cfg = normalize({'allocation': 'risk'})
    values = [-2., 2.] * 5
    quotes = {'a': quote(returns=values), 'b': quote(returns=[v * 2 for v in values])}
    assert weights(rules, cfg, 'neutral', signals=[{'a': ''}, {'b': ''}], quotes=quotes) == pytest.approx([60, 30])
    assert correlation([1] + values, values) == pytest.approx(1)
    assert correlation(values, values[::-1]) == pytest.approx(-1)
    assert correlation(values, [1.] * 10) is None
    assert correlation(values, values[:9]) is None
    assert correlation(values, [None] * 10) is None


def test_one_issuer_across_strategies_and_deterministic_ordering():
    signals = [dict(b='首选', a='次选'), dict(b='重复', c='第二组')]
    quotes = {k: quote() for k in 'abc'}
    skips = {}
    orders = choose(signals, quotes, sizes=(70, 30), skips=skips, risk_pct=0, cash_pct=0,
                    stock_cap=100, industry_cap=100, theme_cap=100)
    assert orders == [dict(code='b', leg=0, amount=70000., reason='首选'),
                      dict(code='c', leg=1, amount=30000., reason='第二组')]
    assert skips['overlap'] == 1
    assert skips['leg_budget'] == 1
    assert signals[1]['b'] == '重复'


def test_exposure_caps_include_other_plans_and_frozen_orders():
    held = [dict(code='a', value=22000, leg=-1, industry='软件', theme='云')]
    signals = [dict(a='在途', b='同行业', c='同题材', d='其他', e='超过持仓上限')]
    quotes = {'b': quote(theme='安全'), 'c': quote(industry='元件'),
              'd': quote(industry='装备', theme='机器人'), 'e': quote()}
    skips = {}
    orders = choose(signals, quotes, held=held, skips=skips, cash=30000, max_positions=4)
    assert [(o['code'], o['amount']) for o in orders] == [('b', 3000), ('c', 8000), ('d', 9000)]
    assert skips == {'overlap': 1, 'position_limit': 1}
    assert not choose(signals, quotes, held=held, cash=10000)


def test_linked_stocks_limits_and_missing_classifications():
    series = [-1., 1.] * 5
    signals = [dict(a='1', b='2', c='3', d='4')]
    quotes = {c: dict(price=10., returns=series if c in 'ab' else ()) for c in 'abcd'}
    skips = {}
    orders = choose(signals, quotes, skips=skips, daily_limit=2)
    assert [o['code'] for o in orders] == ['a', 'c']
    assert skips == {'correlation': 1, 'daily_limit': 1}
    orders = choose(signals, quotes, correlation=1)
    assert [o['amount'] for o in orders] == [10000., 10000., 5000.]
    assert not choose(signals, quotes, health=['paused'], health_gate=True)


def test_atr_and_stop_risk_sizing_and_round_lot_check():
    signals = [dict(a='价格无效', b='买不起', c='选中')]
    quotes = dict(a={'price': 0}, b=quote(50, atr=5), c=quote(25, atr=2.5))
    skips = {}
    orders = choose(signals, quotes, atr_stop=2, trailing=1, skips=skips)
    assert skips == dict(invalid_quote=1, below_lot=1)
    assert orders == [dict(code='c', leg=0, amount=5000., reason='选中')]
    orders = choose(signals, quotes, atr_stop=2, stop_loss=10)
    assert orders[0]['code'] == 'b' and orders[0]['amount'] == 10000
