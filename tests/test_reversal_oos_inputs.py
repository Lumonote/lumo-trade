"""留出数据的日期边界、资金净额、缺报与名单截断。"""
import pytest

from analysis.screener_portfolio import Quote
from scripts import reversal_oos_source as raw
from scripts.reversal_oos_inputs import historical_names, proxy_flow
from scripts.reversal_oos_report import paired
from scripts.validate_reversal import LEG, frames, read_tape


def test_no_future_name_and_no_missing_amount_substitution():
    names = [dict(ts_code='a', name='原名', start_date='20200102', end_date='20200105', ann_date=None),
             dict(ts_code='a', name='新名', start_date='20200104', end_date=None, ann_date='20200107')]
    assert historical_names(names, '20200101') == {}
    assert historical_names(names, '20200105') == {'a':'原名'}
    assert historical_names(names, '20200106') == {}
    assert historical_names(names, '20200107') == {'a':'新名'}
    bars = {key: dict(close=10, pct_chg=1.) for key in 'abc'}
    x = dict(buy_lg_amount=12.5, sell_lg_amount=1, buy_elg_amount=9., sell_elg_amount=14.)
    funds = proxy_flow(dict(a=x,b=x,c=dict(x,sell_lg_amount=None),d=x), bars,
                       {'a':'甲','b':'乙'}, {'b':dict(name='ST乙')})
    assert set(funds) == {'a','b'} and funds['a']['net_amount'] == 6.5
    assert funds['a']['name'] == '甲' and funds['b']['name'] == 'ST乙'


def test_truncated_st_batch_redownloads_each_day(monkeypatch, tmp_path):
    days = ['20240102','20240103']
    def request(method, fields, limit, **kwargs):
        if 'trade_date' not in kwargs:
            return [dict(trade_date=days[-1], ts_code=str(i)) for i in range(1000)]
        return [dict(trade_date=kwargs['trade_date'], ts_code=str(i)) for i in range(150)]
    monkeypatch.setattr(raw,'fetch',request)
    raw.st_batch(tmp_path, days)
    for day in days:
        rows = raw.load(tmp_path/'st_verified'/(day+'.json.gz'))
        assert len(rows) == 150 and all(x['trade_date']==day for x in rows)


def test_allow_only_explicit_pause_and_never_trade_missing_signals(tmp_path):
    day = '2023-11-22'
    coverage = dict(day=day, used=0, industry='SW2')
    raw.store(tmp_path/'manifest.json.gz',dict(quote_fields=list(Quote.__slots__),leg=LEG,days=[coverage]))
    item = dict(day=day,coverage=coverage,available=[False],signals=[{},{}],regime='halt',
                index=100,quotes={},sw={})
    path = tmp_path/'frames/20231122.json.gz'
    raw.store(path,item)
    with pytest.raises(ValueError):
        read_tape(tmp_path,[day])
    tape = read_tape(tmp_path,[day],paused={day})
    data = frames(tape,{day:dict(themes={})})
    assert data[0]['available'] == [False] and data[0]['signals'] == [{}]
    raw.store(path,dict(item,signals=[{'a':'信号'},{}]))
    with pytest.raises(ValueError):
        read_tape(tmp_path,[day],paused={day})


def test_paired_intervals_preserve_sign_and_zero_variance():
    def row(factor):
        return dict(report=dict(curve=[dict(day=i,nav=factor**i) for i in range(100)]))
    assert all(v[1:] == [0.,0.,0.] for v in paired([row(1),row(1)]))
    assert all(0 < low <= mean <= high for _,mean,low,high in paired([row(1.001),row(1.)]))
