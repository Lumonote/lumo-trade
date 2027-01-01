"""手工账单覆盖跨年、参考价变化、限价顺延和期末留仓。"""
import gzip
import json

import pytest

from scripts.reversal_cost_audit import fee, ledger, summarize, verify_source


RULES = dict(price_type='close', min_fee=5, stamp_tax=.05, impact=0, slippage=.05)


def fixture(sell='open'):
    def quote(close, reference, opening=None, lower=1):
        return dict(close=close, reference=reference, open=opening or close, volume=100, upper=11, lower=lower)

    dates = ['2023-12-27', '2023-12-28', '2023-12-29', '2024-01-02', '2024-01-03']
    prices = [
        {'a':quote(10, 10)}, {'a':quote(10, 10, 9.95)},
        {'a':quote(5.5, 5), 'b':quote(10, 10)},
        {'a':quote(5, 5.5, lower=5), 'b':quote(10, 10)},
        {'a':quote(5.4, 5, 5.5), 'b':quote(10.2, 10)},
    ]
    frames = [dict(day=d, signals={0:{'a'}, 2:{'b'}}.get(i, set()), quotes=prices[i])
              for i, d in enumerate(dates)]
    exit_px, paid = (5.5, 6.10) if sell == 'open' else (5.4, 6.08)
    pnl = 200*exit_px-paid-1005.5
    cash = 10000-2*1005.5+200*exit_px-paid
    values = [10000, 9994.5, 10094.5, 9989, cash+1020]
    curve = [dict(day=d, cash=[10000, 8994.5, 8994.5, 7989, cash][i], nav=values[i]/10000,
                  dd=values[i]/max(values[:i+1])-1, positions=[0, 1, 1, 2, 1][i])
             for i, d in enumerate(dates)]
    trade = dict(code='a', qty=100, signal=dates[0], buy=dates[1], sell=dates[4], entry=10, exit=exit_px,
                 fees=5.5+paid, pnl=pnl, net=pnl/1005.5, basis=1005.5, delayed=1)
    holding = dict(code='b', qty=100, buy=dates[3], entry=10, value=1020, pnl=14.5)
    summary = dict(pending=1, cash=cash, end_value=values[-1], fees=11+paid, realized_pnl=pnl,
                   unrealized_pnl=14.5, counts={'exit_blocked':1})
    plan = dict(period=2, buy='close', sell=sell, report=dict(
        trades=[trade], holdings=[holding], curve=curve, summary=summary))
    return plan, frames


@pytest.mark.parametrize('sell,gross,cost,adjustment', [('open', 120, 17.10, 550), ('close', 100, 17.08, 540)])
def test_reconstruct_gross_and_fees_across_years(sell, gross, cost, adjustment):
    plan, frames = fixture(sell)
    days = ledger(plan, frames, 10000, RULES, .2)
    total, first, second = summarize(days), summarize(days[:3]), summarize(days[3:])
    assert total['原成交扣费前损益元'] == pytest.approx(gross)
    assert total['参考价调整贡献元'] == pytest.approx(adjustment)
    assert total['账单费用元'] == pytest.approx(cost)
    assert total['净损益元'] == pytest.approx(gross-cost)
    assert total['浮动净损益变动元'] == pytest.approx(14.5)
    assert total['净损益元'] == pytest.approx(first['净损益元'] + second['净损益元'])
    assert first['盈利胜率'] is None and first['账单费用元'] == 5.5
    assert second['盈利胜率'] == 1 and second['金额盈亏平衡胜率'] is None
    assert second['到期受阻股日数'] == 1 and second['期末持仓数'] == 1
    assert second['浮动净损益变动元'] == pytest.approx(14.5-94.5)


@pytest.mark.parametrize('target,key,value,match', [
    ('entry', 'upper', 10, '无法买入'), ('entry', 'volume', 0, '无法买入'),
    ('due', 'lower', 4.9, '顺延'), ('exit', 'volume', 0, '顺延'),
    ('trade', 'qty', 105, '非整手'), ('trade', 'signal', '2023-12-28', '信号'),
    ('trade', 'entry', 9.95, '买价'), ('trade', 'exit', 5.4, '卖价'),
    ('trade', 'fees', 5.5, '费用'), ('curve', 'cash', 9000, '现金'),
    ('curve', 'nav', 1, '权益'), ('curve', 'dd', 0, '回撤'),
])
def test_invalid_fills_and_tampered_reports_rejected(target, key, value, match):
    plan, frames = fixture()
    sources = dict(entry=frames[1]['quotes']['a'], due=frames[3]['quotes']['a'],
                   exit=frames[4]['quotes']['a'], trade=plan['report']['trades'][0],
                   curve=plan['report']['curve'][1])
    sources[target][key] = value
    with pytest.raises(ValueError, match=match):
        ledger(plan, frames, 10000, RULES, .2)


def test_amount_threshold_and_minimum_commission():
    plan, frames = fixture()
    days = ledger(plan, frames, 10000, RULES, .2)
    days[-1]['closed'] = [dict(pnl=v, net=v/1000) for v in (150, 50, -50, -50)]
    result = summarize(days)
    assert result['盈利胜率'] == .5 and result['金额盈亏平衡胜率'] == pytest.approx(1/3)
    assert result['平均净盈利元'] == 100 and result['平均净亏损元'] == -50
    assert fee(1000, RULES, .2, False) == 5.5
    assert fee(10000, RULES, .2, True) == 17.5


def test_raw_bar_or_limit_change_fails_audit(tmp_path):
    plan, frames = fixture()
    days = ledger(plan, frames, 10000, RULES, .2)
    for method, row in [('daily', dict(open=9.95, close=10, pre_close=10, vol=100)),
                        ('stk_limit', dict(up_limit=11, down_limit=1))]:
        (tmp_path/method).mkdir()
        with gzip.open(tmp_path/method/'20231228.json.gz', 'wt') as stream:
            json.dump([dict(row, ts_code='a12345.SZ', trade_date='20231228')], stream)
    frame = dict(frames[1], quotes={'a12345':frames[1]['quotes']['a']})
    day = dict(days[1], held={'a12345'})
    verify_source([frame], [[day]], tmp_path, complete=True)
    assert day['daily'] == day['stk_limit'] == 1
    for field, key in [('upper', 'up_limit'), ('reference', 'pre_close')]:
        frame['quotes']['a12345'][field] += 1
        with pytest.raises(ValueError, match=key):
            verify_source([frame], [[day]], tmp_path, complete=True)
        frame['quotes']['a12345'][field] -= 1
