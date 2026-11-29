"""A qfq price request must never silently substitute raw corporate-action prices."""

import pandas as pd
import pytest

from data_store import ohlcv_fetch


def _bars():
    return pd.DataFrame([{
        'timestamps': '2026-03-03 00:00:00', 'open': 5.0, 'high': 5.5,
        'low': 4.9, 'close': 5.2, 'volume': 100.0, 'amount': 520.0,
    }])


def test_qfq_failure_never_uses_sina_or_caches_raw_prices(monkeypatch):
    monkeypatch.setattr(ohlcv_fetch, 'fetch_daily_eastmoney', lambda *a: pd.DataFrame())
    monkeypatch.setattr(ohlcv_fetch, 'fetch_daily_tushare', lambda *a: pd.DataFrame())
    sina_calls = []
    cache_calls = []

    def raw_sina(*args):
        sina_calls.append(args)
        return _bars()

    monkeypatch.setattr(ohlcv_fetch, 'fetch_daily_sina', raw_sina)
    monkeypatch.setattr(ohlcv_fetch.ohlcv_repo, 'upsert_df', lambda *a: cache_calls.append(a))

    assert ohlcv_fetch.fetch_daily('600001', '20260301', '20260303').empty
    assert ohlcv_fetch.ensure_daily('600001', '20260301', '20260303').empty
    assert sina_calls == []
    assert cache_calls == []


@pytest.mark.parametrize('source', ['eastmoney', 'tushare'])
def test_qfq_sources_still_populate_daily_cache(monkeypatch, source):
    bars = _bars()
    monkeypatch.setattr(ohlcv_fetch, 'fetch_daily_eastmoney',
                        lambda *a: bars if source == 'eastmoney' else pd.DataFrame())
    monkeypatch.setattr(ohlcv_fetch, 'fetch_daily_tushare', lambda *a: bars)
    calls = []
    monkeypatch.setattr(ohlcv_fetch.ohlcv_repo, 'upsert_df', lambda *a: calls.append(a))

    actual = ohlcv_fetch.ensure_daily('600001', '20260301', '20260303')

    pd.testing.assert_frame_equal(actual, bars)
    assert len(calls) == 1
    assert calls[0][:2] == ('600001', '1d')


def test_sina_remains_available_as_explicit_raw_fetch(monkeypatch):
    monkeypatch.setattr(ohlcv_fetch, '_http_get_sina_json', lambda params: [
        {'day': '2026-03-03', 'open': '5', 'high': '5.5', 'low': '4.9',
         'close': '5.2', 'volume': '100'},
    ])
    result = ohlcv_fetch.fetch_daily_sina('600001', '20260301', '20260303')
    assert len(result) == 1
    assert result.iloc[0]['close'] == 5.2
