"""历史补数的时间边界、覆盖和同条件复核。"""
import gzip
import json

import pytest

from analysis.screener_portfolio import Quote
from scripts import backfill_reversal as raw
from scripts import reversal_inputs as inputs
from scripts import validate_reversal as replay
from webui.services import screener_replay


def test_membership_intervals_and_conflicts():
    item = dict(ts_code='600000.SH', in_date='20250102', out_date='20250403', l2_name='银行')
    other = dict(item, in_date='20250403', out_date=None, l2_name='券商')
    assert inputs.classification([item, other], '20250101') == {}
    assert inputs.classification([item, other], '20250102')['600000'][1] == '银行'
    assert inputs.classification([item, other], '20250403')['600000'][1] == '券商'
    assert inputs.classification([dict(item, out_date=None), other], '20250403') == {}
    assert inputs.classification([dict(item, in_date=None)], '20250102') == {}


def test_price_reconciliation_is_nonmutating_and_checks_signed_move():
    row = dict(name='公司', close=11., pct_change=10., net_amount=9.)
    flows = {k: row for k in 'ABCD'}
    bars = dict(A=dict(close=13., pre_close=12.), B=dict(close=12., pre_close=13.),
                C=dict(close=13., pre_close=13.), D=dict(close=13., pre_close=12.1))
    updated, n = inputs.reconcile(flows, bars)
    assert n == 1 and updated['A']['close'] == 13 and flows['A']['close'] == 11
    assert all(updated[k] == flows[k] for k in 'BCD')


def test_wrong_day_rejected_before_replay(tmp_path):
    path = tmp_path/'x.json.gz'
    raw.store(path, [dict(ts_code='600000.SH', trade_date='20250103')])
    with pytest.raises(ValueError, match='日期'):
        inputs._downloaded(path, '20250102')


def test_duplicate_board_is_quarantined(tmp_path, monkeypatch):
    boards = [dict(ts_code=f'BK{i:04}.DC', trade_date='20260213') for i in range(11)]
    monkeypatch.setattr(raw, 'fetch', lambda *_a, **_kw: boards+[boards[0]])
    raw.daily(tmp_path, 'moneyflow_ind_dc', '20260213')
    assert raw.load(tmp_path/'moneyflow_ind_dc'/'20260213.json.gz') == boards[1:]
    assert raw.load(tmp_path/'conflicts'/'20260213.json.gz') == [boards[0], boards[0]]
    with pytest.raises(ValueError):
        raw.daily(tmp_path, 'daily', '20260213')


def test_hot_names_follow_positive_rank_and_reject_incomplete(tmp_path):
    day = '2025-01-02'
    path = tmp_path/'hot.jsonl.gz'
    boards = [dict(rank=i, name=f'板块{i}', code=f'BK{i:04}', pct=i-1, stocks=['000001'])
              for i in range(10, 0, -1)]
    record = dict(day=day, boards=boards, source='daily', complete=True)
    with gzip.open(path, 'wt') as f:
        f.write(json.dumps(record))
    assert replay.snapshots(path, [day])[day]['themes']['000001'] == '板块2'
    with pytest.raises(ValueError, match='日期不匹配'):
        replay.snapshots(path, [])
    boards[0]['stocks'] = []
    with gzip.open(path, 'wt') as f:
        f.write(json.dumps(record))
    with pytest.raises(ValueError, match='不完整'):
        replay.snapshots(path, [day])


def test_fixed_portfolio_archive_and_recovered_inputs(tmp_path):
    expected = next(p for p in screener_replay.builtins() if p['id']=='reversal')['legs'][0]
    assert replay.LEG == expected
    q = Quote('公司', 10, 0, 10, 11, 9, 5000, 1, True, open=10, volume=200)
    raw_quote = [getattr(q,k) for k in Quote.__slots__]
    times = [f'2025-01-{i:02}' for i in range(6, 11)] + ['2025-01-13', '2025-01-14','2025-01-15']
    tape = [dict(day=d, index=100, coverage=dict(industry='SW2'), quotes={'600000':raw_quote},
                 signals=[{'600000':'阳线'}, {'600000':'阳线'}], sw={'600000':'银行'}, regime='neutral')
            for d in times]
    hot = {day:dict(source='recovered', themes={'600000':'板块'}) for day in times}
    old = replay.frames(tape, hot, archive_only=True)
    fixed = replay.frames(tape, hot)
    assert not any(f['signals'][0] for f in old)
    assert old[-1]['quotes']['600000'].theme == ''
    assert fixed[-1]['quotes']['600000'].industry == '银行'
    assert fixed[-1]['quotes']['600000'].theme == '板块'
    case = replay.experiment('测试', fixed)
    checked = case['validated']
    assert checked['ten']['n'] == checked['five']['n'] == 1
    assert checked['delta']['account_return'] == 0.
    rows = [dict(day=d, market=1, funds=1, valid=1, original=0, sw=1, used=1, industry='SW2',
                 signals=1, uniform=1, hot='daily', complete=True, original_complete=False, hot_stocks=1,
                 aligned_valid=1, reconciled=0) for d in times]
    replay.export(tmp_path, [case], rows)
    assert '连续账户' in (tmp_path/'强势反转5日复核.md').read_text()
    assert '2025-01-06' in (tmp_path/'强势反转5日对比.html').read_text()
    assert raw.load(tmp_path/'results.json.gz')['results'][0]['validated']['passed']
