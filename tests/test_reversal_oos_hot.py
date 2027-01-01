"""早期样本缺口不可用当前成分或跨日快照填充。"""
import gzip
import json

import pytest

from scripts import reversal_oos_hot as oos
from scripts.validate_reversal import snapshots


def test_oos_build_distinguishes_unknown_and_concept_replacement(tmp_path, monkeypatch):
    days = ['20241218', '20241219', '20241220']
    monkeypatch.setattr(oos, 'trading_days', lambda: days)
    monkeypatch.setattr(oos, 'available', lambda cache, dates: dates[-1:])

    def query(api, **params):
        if api == 'moneyflow_ind_dc':
            return [dict(trade_date=d, ts_code=f'BK{i:04}.DC', name=f'行业{i}',
                         pct_change=i, content_type='行业', net_amount=100) for d in days[1:] for i in range(1, 11)]
        if api == 'dc_index':
            return [dict(trade_date=days[-1], ts_code=f'BK{i:04}.DC', name=f'概念{i}',
                         pct_change=i, idx_type='概念板块') for i in range(11, 21)]
        assert params['start_date'] == params['end_date'] == days[-1]
        code = params['ts_code']
        if int(code[2:6]) <= 10:
            return []
        return [dict(trade_date=days[-1], ts_code=code, con_code='60'+code[2:6]+'.SH')]

    monkeypatch.setattr(oos.hot, 'query', query)
    oos.build(tmp_path)
    dates = [oos.hot.iso(d) for d in days]
    before = snapshots(tmp_path/'hot_cache/original.jsonl.gz', dates)
    after = snapshots(tmp_path/'hot.jsonl.gz', dates)
    assert not any(r['complete'] for r in before.values())
    assert not after[dates[0]]['themes'] and not after[dates[1]]['themes']
    assert len(before[dates[-1]]['themes']) == 7
    assert after[dates[-1]]['complete'] and len(after[dates[-1]]['themes']) == 10
    with gzip.open(tmp_path/'hot.jsonl.gz') as f:
        missing, empty, available = map(json.loads, f)
    assert missing['boards'] == []
    assert len(empty['boards']) == 10 and all(b['stocks'] == [] for b in empty['boards'])
    assert all(b['net'] is None for b in available['boards'])
    assert not (tmp_path/'source').exists()


def test_oos_empty_market_uses_one_cached_probe(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(oos.hot, 'query', lambda *a, **kw: calls.append(kw) or [])
    days = [f'202411{n:02}' for n in range(1, 29)]
    assert oos.available(tmp_path, days) == []
    assert oos.available(tmp_path, days) == []
    assert len(calls) == 1 and calls[0]['limit'] == 1
    assert calls[0]['start_date'] == days[0] and calls[0]['end_date'] == days[-1]


def test_oos_refuses_off_date_members(tmp_path, monkeypatch):
    monkeypatch.setattr(oos.hot, 'query', lambda *a, **kw: [
        dict(trade_date='20250101', ts_code='BK0100.DC', con_code='600000.SH')])
    with pytest.raises(ValueError, match='越界'):
        oos.batch(tmp_path, 'dc_member', ['20241231'], 'BK0100')
