import asyncio
from types import SimpleNamespace

import pandas as pd
import pytest

from data_store import ohlcv_fetch
from data_store.price_provenance import price_basis_status,stamp_prices


def test_eastmoney_lots_normalize_to_shares(monkeypatch):
    monkeypatch.setattr(ohlcv_fetch,'_http_get_json',lambda _: {
        'data':{'klines':['2026-01-05,10,10,11,9,50,50000']}})
    result=ohlcv_fetch.fetch_daily_eastmoney('000001','20260101','20260105')
    assert result.volume.iloc[0] == 5000
    assert result.amount.iloc[0] == 50000
    assert price_basis_status(result)['verified']


def test_tushare_daily_converts_lots_and_thousand_yuan(monkeypatch):
    import tushare
    monkeypatch.setattr(ohlcv_fetch,'_tushare_token',lambda:'synthetic-test-token')
    monkeypatch.setattr(tushare,'pro_api',lambda token:object())
    monkeypatch.setattr(tushare,'set_token',lambda *a:pytest.fail('Must not write token to HOME'))
    monkeypatch.setattr(tushare,'pro_bar',lambda **kw:pd.DataFrame([{
        'trade_date':'20260105','open':10,'high':11,'low':9,'close':10,'vol':50,'amount':50}]))
    result=ohlcv_fetch.fetch_daily_tushare('000001','20260101','20260105')
    assert result.volume.iloc[0] == 5000
    assert result.amount.iloc[0] == 50000


def test_adjusted_tushare_error_never_retries_raw(monkeypatch):
    from scripts import fetch_data
    calls=[]
    def failed(**kw):
        calls.append(kw)
        raise UnboundLocalError('provider failure')
    monkeypatch.setattr(fetch_data.ts,'pro_bar',failed)
    source=fetch_data.TushareDataFetcher.__new__(fetch_data.TushareDataFetcher)
    source.pro=object()
    assert source._fetch_tushare_data('000001.SZ','2026-01-01','2026-01-05','1d','qfq') is None
    assert len(calls)==1 and calls[0]['adj']=='qfq' and calls[0]['freq']=='D'


def test_baostock_daily_uses_daily_fields_and_correct_adjustflag():
    from scripts.fetch_data import BaostockFetcher
    calls=[]
    class Result:
        error_code='0'
        fields=['date','open','high','low','close','volume','amount']
        read=False
        def next(self):
            if self.read: return False
            self.read=True
            return True
        def get_row_data(self):
            return ['2026-01-05','10','11','9','10','5000','50000']
    def query(*a,**kw):
        calls.append((a,kw))
        return Result()
    source=BaostockFetcher.__new__(BaostockFetcher)
    source._bs=SimpleNamespace(query_history_k_data_plus=query)
    result=source._fetch_baostock_data('sz.000001','2026-01-01','2026-01-05','daily','qfq')
    assert calls[0][1]['frequency']=='d'
    assert calls[0][1]['adjustflag']=='2'
    assert 'time' not in calls[0][0][1].split(',')
    assert result.volume.iloc[0]==5000


def test_auto_extension_replaces_complete_batch_without_future_bars(monkeypatch):
    from scripts.fetch_data import MultiSourceDataFetcher
    source=MultiSourceDataFetcher.__new__(MultiSourceDataFetcher)
    frame=pd.DataFrame({'timestamp':pd.date_range('2026-01-05',periods=3),
                        'open':10.,'high':11.,'low':9.,'close':10.})
    old=stamp_prices(frame,'eastmoney','qfq')
    fresh=stamp_prices(pd.concat([frame.assign(timestamp=pd.date_range('2025-12-01',periods=3)),frame]),'tushare','qfq')
    calls=[]
    async def fetch(*args):
        calls.append(args)
        return fresh
    monkeypatch.setattr(source,'_fetch_data_period',fetch)
    result=asyncio.run(source._auto_extend_data(old,'000001',None,'2026-01-07','daily','eastmoney','qfq',365))
    assert calls[0][2]=='2026-01-07'
    pd.testing.assert_frame_equal(result, fresh)
    assert result.attrs['price_provenance']['batch_id']!=old.attrs['price_provenance']['batch_id']


def test_tushare_minute_prices_are_never_certified_as_adjusted(monkeypatch):
    from scripts import fetch_data
    calls=[]
    def minute(**kw):
        calls.append(kw)
        return pd.DataFrame([{'trade_time':'2026-01-05 09:35:00','open':10.,'high':11.,
                              'low':9.,'close':10.,'vol':100.,'amount':1000.}])
    monkeypatch.setattr(fetch_data.ts,'pro_bar',minute)
    source=fetch_data.TushareDataFetcher.__new__(fetch_data.TushareDataFetcher)
    source.pro=object()
    result=source._fetch_tushare_data('000001.SZ','2026-01-05','2026-01-05','5min','qfq')
    assert calls[0]['adj'] is None
    assert result.attrs['price_provenance']['adjustment']=='raw'
    assert not price_basis_status(result)['verified']


@pytest.mark.parametrize('start_date',[None,'2026-01-05'])
def test_auto_extension_discards_provider_bars_after_cutoff(monkeypatch,start_date):
    from scripts.fetch_data import MultiSourceDataFetcher
    source=MultiSourceDataFetcher.__new__(MultiSourceDataFetcher)
    frame=pd.DataFrame({'timestamp':pd.date_range('2026-01-05',periods=3),
                        'open':10.,'high':11.,'low':9.,'close':10.})
    old=stamp_prices(frame,'eastmoney','qfq')
    fresh=stamp_prices(pd.DataFrame({'timestamp':pd.date_range('2025-12-01',periods=60),
                                     'open':10.,'high':11.,'low':9.,'close':10.}), 'eastmoney','qfq')
    async def ignores_end(*args):
        return fresh
    monkeypatch.setattr(source,'_fetch_data_period',ignores_end)
    result=asyncio.run(source._auto_extend_data(old,'000001',start_date,'2026-01-07','daily','eastmoney','qfq',365))
    assert result.timestamp.max()==pd.Timestamp('2026-01-07')
    assert result.timestamp.min()==pd.Timestamp('2025-12-01')
    assert result.attrs==fresh.attrs
    assert price_basis_status(result)['verified']


def test_main_fetch_caps_returned_dates_even_without_extension():
    from scripts.fetch_data import MultiSourceDataFetcher
    source=MultiSourceDataFetcher.__new__(MultiSourceDataFetcher)
    fresh=stamp_prices(pd.DataFrame({'timestamp':['2026-01-05 09:35:00','2026-01-05 15:00:00',
                                                '2026-01-06 09:35:00'],
                                     'open':10.,'high':11.,'low':9.,'close':10.}), 'tushare','raw')
    source.get_available_sources=lambda:['tushare']
    source.tushare_fetcher=SimpleNamespace(fetch_stock_data=lambda *args:fresh)
    source.technical_analyzer=None
    result=asyncio.run(source.fetch_stock_data('000001',start_date='2026-01-05',end_date='2026-01-05',
                                             freq='5min',source='tushare',auto_extend=False))
    assert result.timestamp.tolist()==fresh.timestamp.iloc[:2].tolist()
    assert result.attrs==fresh.attrs


def test_tushare_daily_direct_path_caps_returned_dates_and_keeps_units(monkeypatch):
    from scripts import fetch_data
    monkeypatch.setattr(fetch_data.ts,'pro_bar',lambda **kw:pd.DataFrame([
        {'trade_date':day,'open':10.,'high':11.,'low':9.,'close':10.,'vol':50.,'amount':50.}
        for day in ('20260105','20260106')]))
    source=fetch_data.TushareDataFetcher.__new__(fetch_data.TushareDataFetcher)
    source.pro=object()
    result=source._fetch_tushare_data('000001.SZ','2026-01-01','2026-01-05','1d','qfq')
    assert result.timestamp.tolist()==['2026-01-05 00:00:00']
    assert result.volume.tolist()==[5000.]
    assert result.amount.tolist()==[50000.]
    assert result.attrs['amount_unit']=='元' and result.attrs['volume_unit']=='股'
    assert price_basis_status(result)['verified']
