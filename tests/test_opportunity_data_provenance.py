import sqlite3
from copy import deepcopy
from datetime import date, timedelta

import pandas as pd
import pytest

from data_store import connection, financial_statements_repo as financial, ohlcv_repo
from data_store.price_provenance import stamp_prices, price_basis_status
from data_store.schema import migrate


@pytest.fixture
def db(tmp_path, monkeypatch):
    conn = sqlite3.connect(tmp_path/'test.sqlite', isolation_level=None)
    conn.row_factory = sqlite3.Row
    migrate(conn)
    for module in (connection, financial, ohlcv_repo):
        monkeypatch.setattr(module,'get_conn',lambda:conn)
    yield conn
    conn.close()


def bars():
    return pd.DataFrame({'timestamps':pd.date_range('2026-01-05',periods=3),
                         'open':[10.,11.,12.], 'high':[11.,12.,13.], 'low':[9.,10.,11.],
                         'close':[10.,11.,12.], 'volume':[100.,100.,100.]})


def test_legacy_prices_cannot_be_used_as_verified_adjusted_returns(db):
    ohlcv_repo.upsert_df('000001','1d',bars())
    assert not price_basis_status(ohlcv_repo.load_dataframe('000001','1d'))['verified']
    assert ohlcv_repo.load_dataframe('000001','1d',require_verified=True).empty


def test_partial_refetch_does_not_certify_a_mixed_adjustment_vintage(db):
    ohlcv_repo.upsert_df('000001','1d',stamp_prices(bars(),'eastmoney','qfq'))
    assert price_basis_status(ohlcv_repo.load_dataframe('000001','1d'))['verified']
    tail=bars().iloc[-1:].copy()
    tail[['open','high','low','close']] = tail[['open','high','low','close']] / 2.
    ohlcv_repo.upsert_df('000001','1d',stamp_prices(tail,'eastmoney','qfq'))
    assert not price_basis_status(ohlcv_repo.load_dataframe('000001','1d'))['verified']
    assert price_basis_status(ohlcv_repo.load_dataframe('000001','1d',limit=1))['verified']


def test_invalid_prices_cannot_be_certified_by_provenance_alone():
    value=bars()
    value.loc[0,'close']=float('inf')
    assert not price_basis_status(stamp_prices(value,'eastmoney','qfq'))['verified']


@pytest.mark.parametrize('source', ['unknown', ' UNKNOWN ', 'legacy', ''])
def test_unknown_provider_cannot_certify_adjustment(source):
    assert not price_basis_status(stamp_prices(bars(), source, 'qfq'))['verified']


def test_invalid_fetch_timestamp_cannot_certify_adjustment():
    value = stamp_prices(bars(), 'eastmoney', 'qfq')
    value.attrs['price_provenance']['fetched_at'] = 'unrecorded'
    assert not price_basis_status(value)['verified']


def test_unknown_overwrite_clears_existing_certification(db):
    ohlcv_repo.upsert_df('000001','1d',stamp_prices(bars(),'eastmoney','qfq'))
    ohlcv_repo.upsert_df('000001','1d',bars())
    assert not price_basis_status(ohlcv_repo.load_dataframe('000001','1d'))['verified']


def test_financial_report_period_is_not_announcement_date(db):
    financial.save_statements('000001','income',[{'report_date':'2025-12-31','items':{'收入':1.}}])
    assert financial.statements_for('000001',as_of='2026-11-29') == []
    financial.save_statements('000001','income',[{'report_date':'2025-12-31',
                              'available_date':'2026-04-20','items':{'收入':2.}}],source='provider')
    # The provider version was actually captured on the announcement date.
    db.execute("UPDATE financial_statement_version SET observed_at='2026-04-20T20:00:00'")
    assert financial.statements_for('000001',as_of='2026-04-20') == []
    assert financial.statements_for('000001',as_of='2026-04-21')[0]['items']['收入'] == 2.


def test_revision_never_rewrites_earlier_financial_snapshot(db):
    row={'report_date':'2025-12-31','available_date':'2026-04-20','items':{'收入':1.}}
    financial.save_statements('000001','income',[row],source='provider')
    db.execute("UPDATE financial_statement_version SET observed_at='2026-04-20T20:00:00'")
    row['items']['收入']=2.
    row['available_date']='2026-05-20'
    financial.save_statements('000001','income',[row],source='provider')
    db.execute("UPDATE financial_statement_version SET observed_at='2026-05-20T20:00:00' WHERE available_date='2026-05-20'")
    assert financial.statements_for('000001',as_of='2026-04-30')[0]['items']['收入'] == 1.
    assert financial.statements_for('000001',as_of='2026-05-21')[0]['items']['收入'] == 2.


def test_unannounced_revision_only_available_after_observation(db):
    row={'report_date':'2025-12-31','available_date':'2026-04-20','items':{'收入':1.}}
    financial.save_statements('000001','income',[row],source='provider')
    db.execute("UPDATE financial_statement_version SET observed_at='2026-04-20T20:00:00'")
    row['items']['收入']=2.
    financial.save_statements('000001','income',[row],source='provider')
    assert financial.statements_for('000001',as_of='2026-04-30')[0]['items']['收入'] == 1.
    tomorrow=(date.today()+timedelta(days=1)).isoformat()
    assert financial.statements_for('000001',as_of=tomorrow)[0]['items']['收入'] == 2.


def test_new_provider_cannot_backdate_a_changed_financial_version(db):
    row = {'report_date': '2025-12-31', 'available_date': '2026-04-20', 'items': {'收入': 1.}}
    financial.save_statements('000001', 'income', [row], source='akshare')
    db.execute("UPDATE financial_statement_version SET observed_at='2026-04-20T20:00:00'")
    row['items']['收入'] = 2.
    financial.save_statements('000001', 'income', [row], source='tushare')
    assert financial.statements_for('000001', as_of='2026-04-30')[0]['items']['收入'] == 1.


def test_backfilled_notice_date_does_not_prove_original_payload(db):
    financial.save_statements('000001', 'income', [{'report_date': '2025-12-31',
        'available_date': '2026-04-20', 'items': {'收入': 2.}}], source='provider')
    assert financial.statements_for('000001', as_of='2026-04-30') == []


def test_provider_keeps_revision_dates_and_rejects_nan():
    from analysis.financial_statements_provider import _normalize_em,_normalize_ts
    em=_normalize_em(pd.DataFrame([{'REPORT_DATE':'2025-12-31','NOTICE_DATE':'2026-04-20',
                                    'UPDATE_DATE':'2026-05-20','x':float('nan'),'y':2.}]), {'x':'x','y':'y'})
    assert em[0]['available_date']=='2026-05-20'
    assert em[0]['items']=={'y':2.}
    ts=_normalize_ts(pd.DataFrame([{'end_date':'20251231','ann_date':'20260420','f_ann_date':'20260421','x':1.}]),{'x':'x'})
    assert ts[0]['report_date']=='2025-12-31'
    assert ts[0]['available_date']=='2026-04-21'


def test_recovery_never_invents_missing_pe_or_uses_wrong_cache_date(db,tmp_path):
    import json
    from scripts.recover_opportunity_inputs import recover
    db.execute("INSERT INTO kv_cache(namespace,key,payload,updated_at) VALUES(?,?,?,?)",
               ('market_capital','raw:daily_basic:2026-10-29',json.dumps([
                   {'ts_code':'000001.SZ','trade_date':'20261029','circ_mv':100.,'turnover_rate':2.},
                   {'ts_code':'000002.SZ','trade_date':'20261030','circ_mv':200.}]),'2026-10-29'))
    source=Path_from_db(db)
    result=recover(source,tmp_path/'recovered.sqlite')
    assert result['daily_basic_rows']==1
    assert result['pe_rows']==0
    assert not result['full_strategy_replay_ready']
    with pytest.raises(ValueError):
        recover(source,tmp_path/'recovered.sqlite')


def Path_from_db(db):
    return db.execute('PRAGMA database_list').fetchone()[2]
