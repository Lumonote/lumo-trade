"""独立验收正式归档。仅读取冻结记录和账本，未生成报告时跳过。"""
from collections import defaultdict
import gzip
import json
from math import prod
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]/'results'
REVIEW = ROOT/'payoff_review_20270101'
CAPITAL = 100000


def read(path):
    with gzip.open(path, 'rt', encoding='utf8') as stream:
        return json.load(stream)


@pytest.fixture(scope='module')
def archive():
    path = REVIEW/'review.json.gz'
    if not path.is_file():
        pytest.skip('盈亏比复核尚未正式归档')
    return read(path)


def test_frozen_selection_and_training_boundaries(archive):
    lock = read(REVIEW/'frozen.json.gz')
    days = archive['days']
    dates = [d['day'] for d in days]
    assert archive['payoff'] is True
    assert dates == sorted(set(dates))
    assert (dates[-243], dates[-242], dates[-1]) == ('2025-12-31', '2026-01-05', '2026-12-31')
    assert days[:-242] == lock['days']
    assert [d['prior_state'] for d in days[1:]] == [d['state'] for d in days[:-1]]
    assert archive['steps'] == lock['steps']
    ends = {}
    for day in dates[:-242]:
        ends[f'{day[:4]}Q{(int(day[5:7])-1)//3+1}'] = day
    assert list(ends) == [f'{y}Q{q}' for y in range(2023, 2026) for q in range(1, 5)]
    assert lock['trials']
    for trial in lock['trials']:
        for key in ('main', 'stress'):
            assert [p['end'] for p in trial[key]] == list(ends.values())
    expected = list(zip(list(ends.values())[3:], list(ends)[4:] + ['2026Q1'], strict=True))
    assert [(s['train_end'], s['effective']) for s in archive['steps']] == expected
    assert [m for m in archive['models'] if not m['frozen']] == lock['models']
    frozen = [m for m in archive['models'] if m['frozen']]
    assert len(frozen) == len({m['state'] for m in frozen}) == 2
    for model in archive['models']:
        assert model['label_end'] < min(model['predict_start'], '2026')
        assert model['frozen'] == (model['predict_start'] >= '2026')


def test_original_books_are_unchanged(archive):
    original = read(ROOT/'leader_trend_20270101/仅排序探索/review.json.gz')
    for key in ('carry', 'test'):
        assert archive[key]['base'] == original[key]['opt']


@pytest.mark.parametrize('key', ['carry', 'test'])
@pytest.mark.parametrize('variant', ['base', 'opt'])
def test_rebuild_cash_positions_and_returns(archive, key, variant):
    book = archive[key][variant]
    days = archive['days'] if key == 'carry' else archive['days'][-242:]
    curve, summary = book['curve'], book['summary']
    dates = [d['day'] for d in days]
    index = {day:i for i, day in enumerate(dates)}
    assert [p['day'] for p in curve] == dates
    assert (curve[0]['cash'], curve[0]['nav'], curve[0]['positions']) == (CAPITAL, 1, 0)
    assert len(book['daily_orders']) == len(dates)
    entries, exits = defaultdict(list), defaultdict(list)
    for lot in book['trades'] + book['holdings']:
        i = index[lot['buy']]
        assert i > 0 and lot['qty'] > 0 and lot['qty'] % 100 == 0
        assert lot['code'] in {o['code'] for o in book['daily_orders'][i-1]}
        entries[i].append(lot)
        if 'sell' in lot:
            assert lot['signal'] == dates[i-1] < lot['buy'] < lot['sell']
            exits[index[lot['sell']]].append(lot)

    cash, nav, peak, drawdown = CAPITAL, 1., 1., 0.
    held = set()
    factors, weak = defaultdict(list), defaultdict(list)
    for i, (point, day) in enumerate(zip(curve, days, strict=True)):
        for lot in entries[i]:
            assert lot['code'] not in held
            held.add(lot['code'])
            cash -= lot['basis'] if 'sell' in lot else lot['value']-lot['pnl']
        assert cash >= -1e-5
        for lot in exits[i]:
            held.remove(lot['code'])
            cash += lot['basis']+lot['pnl']
        assert len(held) == point['positions'] <= 5
        assert point['cash'] == pytest.approx(cash, abs=1e-5)
        assert point['nav']*CAPITAL*(1-point['exposure']) == pytest.approx(cash, abs=1e-5)
        for period in ('合计', day['day'][:4]):
            factors[period].append(point['nav']/nav)
            if day['prior_state'] == '弱势':
                weak[period].append(point['nav']/nav)
        nav = point['nav']
        peak = max(peak, nav)
        drawdown = min(drawdown, nav/peak-1)
    assert held == {h['code'] for h in book['holdings']}
    assert nav*CAPITAL == pytest.approx(cash + sum(h['value'] for h in book['holdings']), abs=1e-5)
    assert summary['end_value'] == round(nav*CAPITAL, 2)
    assert summary['max_dd'] == pytest.approx(drawdown)
    assert summary['n'] == len(book['trades'])
    assert summary['wins'] == sum(t['pnl'] > 0 for t in book['trades'])
    assert summary['realized_pnl'] == pytest.approx(sum(t['pnl'] for t in book['trades']))
    assert summary['unrealized_pnl'] == pytest.approx(sum(h['pnl'] for h in book['holdings']))
    assert [p['year'] for p in book['annual']] == list(factors)[1:]
    for stats in [summary, *book['annual']]:
        period = stats.get('year', '合计')
        assert stats['account_return'] == pytest.approx(prod(factors[period])-1)
        state = archive['states'][key][variant][period].get('弱势', dict(days=0, factor=1.))
        assert state['days'] == len(weak[period])
        assert state['factor'] == pytest.approx(prod(weak[period]))
    assert archive['weak'][key][variant] == pytest.approx(prod(weak['合计'])-1)
