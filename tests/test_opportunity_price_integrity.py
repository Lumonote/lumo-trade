import sqlite3

import pytest

from data_store import connection, opportunity_prices
from data_store.schema import migrate


@pytest.fixture
def prices(tmp_path, monkeypatch):
    conn = sqlite3.connect(tmp_path / 'prices.sqlite', isolation_level=None)
    migrate(conn)
    monkeypatch.setattr(connection, 'get_conn', lambda: conn)
    conn.executemany('INSERT INTO trade_calendar(cal_date,is_open) VALUES(?,1)',
                     [(day,) for day in ('20260612', '20260615', '20260616')])
    for day, op, close in [('2026-06-12', 10, 10), ('2026-06-15', 10, 10.5), ('2026-06-16', 10.5, 11)]:
        conn.execute("INSERT INTO ohlcv(code,frequency,ts,open,high,low,close,volume,source,adjustment,batch_id,fetched_at) "
                     "VALUES('600001','1d',?,?,12,9,?,100,'eastmoney','qfq','batch','2026-06-17')",
                     (day + ' 00:00:00', op, close))
    yield conn
    conn.close()


def test_pool_uses_verified_contiguous_adjusted_path(prices):
    row = opportunity_prices.post_selection_returns({'600001': '2026-06-12'})['600001']
    assert row['post_select_return_pct'] == 10
    assert row['price_basis_status'] == 'verified_qfq'


@pytest.mark.parametrize('mutation', [
    "DELETE FROM ohlcv WHERE substr(ts,1,10)='2026-06-15'",
    "UPDATE ohlcv SET batch_id='other' WHERE substr(ts,1,10)='2026-06-16'",
    "UPDATE ohlcv SET adjustment='unknown'",
    "UPDATE ohlcv SET volume=0 WHERE substr(ts,1,10)='2026-06-15'",
])
def test_pool_does_not_certify_missing_entry_mixed_prices_or_suspension(prices, mutation):
    prices.execute(mutation)
    row = opportunity_prices.post_selection_returns({'600001': '2026-06-12'})['600001']
    assert row['post_select_return_pct'] is None


@pytest.mark.parametrize('value', [float('inf'), float('nan'), 0, -1])
def test_pool_rejects_invalid_prices(value):
    assert opportunity_prices._pct(10, value) is None
