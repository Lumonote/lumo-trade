"""滚动复利只读接口的隔离归档测试。"""
import gzip
import json

import pytest

from webui.services import reversal_compound as service


@pytest.fixture
def archive(tmp_path, monkeypatch):
    path = tmp_path.resolve() / 'result.json.gz'
    monkeypatch.setattr(service, '_ARCHIVE', path)
    monkeypatch.setattr(service, '_ROTATION', path.with_name('rotation.json.gz'))
    monkeypatch.setattr(service, '_REGIME', path.with_name('regime.json.gz'))
    monkeypatch.setattr(service, '_LEADER', path.with_name('leader.json.gz'))
    monkeypatch.setattr(service, '_WEAK', path.with_name('weak.json.gz'))
    monkeypatch.setattr(service, '_REBOUND', path.with_name('rebound.json.gz'))
    monkeypatch.setattr(service, '_PAYOFF', path.with_name('payoff.json.gz'))
    yield path
    service._read.cache_clear()
    service._read_rotation.cache_clear()
    service._read_market_check.cache_clear()
    service._read_daily.cache_clear()


def _write(path, data):
    with gzip.open(path, 'wt', encoding='utf-8') as stream:
        json.dump(data, stream, ensure_ascii=False)


def _report(years, rate):
    equity = 100000.
    annual = []
    for year in years:
        start = equity
        ret = rate if year != '2023' else 0.
        equity *= 1 + ret
        annual.append(dict(year=year, start_value=start, end_value=equity, account_return=ret,
                           n=10 if ret else 0, win_rate=.6 if ret else None, max_dd=-.05 if ret else 0.,
                           trades=['不应返回交易']))
    summary = dict(n=sum(row['n'] for row in annual), win_rate=.6, max_dd=-.05,
                   end_value=equity, account_return=equity/100000 - 1, mean=.03, trades=['不应返回交易'])
    return dict(summary=summary, annual=annual[::-1], trades=['不应返回交易'])


def sample():
    years = ['2023', '2024', '2025', '2026']
    return dict(base=dict(period=10, window=120, weights=[20]*5, metadata='不应返回交易'),
                opt=dict(period=8, window=90, weights=[35, 10, 10, 35, 10]),
                continuous=dict(base=_report(years, .1), opt=_report(years, .12)),
                test=dict(base=_report(['2026'], .02), opt=_report(['2026'], -.04)))


def rotation_sample():
    years = ['2023', '2024', '2025', '2026']
    return dict(selected='样本配置 · 15 日 · 基础风控', controls=['对照大字段'], training=['训练大字段'],
                carry=dict(base=_report(years, .01), opt=_report(years, .07)),
                test=dict(base=_report(['2026'], -.01), opt=_report(['2026'], .06)))


def test_rotation_compact_and_independent_of_main_cache(archive):
    _write(archive, sample())
    previous = service.review()
    assert 'rotation' not in previous
    data = rotation_sample()
    _write(service._ROTATION, data)
    result = service.review()
    rotation = result.pop('rotation')
    assert result == previous
    assert set(rotation) == {'carry', 'test', 'selected'}
    assert rotation['selected'] == data['selected']
    for mode in ('carry', 'test'):
        for key in ('base', 'opt'):
            row = rotation[mode][key]
            assert set(row) == {'start_value', 'end_value', 'n', 'win_rate', 'max_dd', 'account_return'}
            assert row['start_value'] == 100000
            assert row['end_value'] == data[mode][key]['summary']['end_value']
    assert rotation['test']['opt'] != result['test']['opt']['summary']
    assert '不应返回交易' not in json.dumps(rotation, ensure_ascii=False)
    service._ROTATION.write_bytes(b'broken')
    assert service.review() == previous


def test_market_check_is_an_optional_separate_comparison(archive):
    _write(archive, sample())
    _write(service._ROTATION, rotation_sample())
    original = service.review()
    path = service._ROTATION.with_name('market_check.json.gz')
    case = dict(carry=_report(['2023', '2024', '2025', '2026'], .02), test=_report(['2026'], -.03),
                extra=['不应返回交易'])
    checks = {'cases': {'大盘过滤': case, '其他试验': ['不应返回交易']}}
    _write(path, checks)
    result = service.review()
    market = result['rotation'].pop('market')
    assert result == original
    assert set(market) == {'carry', 'test'}
    assert market['test']['end_value'] == pytest.approx(97000)
    assert market['carry']['end_value'] == pytest.approx(106120.8)
    assert '不应返回交易' not in json.dumps(market, ensure_ascii=False)
    case['test']['annual'][0]['year'] = '2025'
    _write(path, checks)
    assert service.review() == original
    path.write_bytes(b'broken')
    assert service.review() == original


def test_rotation_available_without_older_research(archive):
    _write(service._ROTATION, rotation_sample())
    result = service.review()
    assert not result['available']
    assert result['rotation']['test']['opt']['end_value'] == 106000


@pytest.mark.parametrize('mutate', [
    lambda d: d.update(selected={'controls': []}),
    lambda d: d['test']['opt']['annual'][0].update(year='2025'),
    lambda d: d['carry']['base']['summary'].update(end_value=float('inf')),
    lambda d: d['carry'].pop('opt'),
])
def test_malformed_rotation_keeps_original_available(archive, mutate):
    _write(archive, sample())
    previous = service.review()
    data = rotation_sample()
    mutate(data)
    _write(service._ROTATION, data)
    assert previous['available'] and service.review() == previous


def test_compound_separate_capital_and_summary_only(archive):
    _write(archive, sample())
    result = service.review()
    assert result['available']
    assert 'carry' not in result
    assert result['opt']['weights'] == [35, 10, 10, 35, 10]
    assert '不应返回交易' not in json.dumps(result, ensure_ascii=False)
    report = result['continuous']['base']
    assert [row['year'] for row in report['annual']] == ['2023', '2024', '2025', '2026']
    assert report['annual'][0]['win_rate'] is None
    assert report['annual'][-1]['start_value'] == pytest.approx(121000)
    assert report['summary']['account_return'] == pytest.approx(.331)
    assert report['summary']['end_value'] == pytest.approx(133100)
    assert 'mean' not in report['summary']
    assert result['test']['base']['summary']['start_value'] == 100000
    assert result['test']['opt']['summary']['account_return'] == pytest.approx(-.04)


def test_quarterly_roll_remains_distinct_from_fixed_replay(archive):
    data = sample()
    data['carry'] = dict(base=data['continuous']['base'], opt=_report(['2023', '2024', '2025', '2026'], .05))
    _write(archive, data)
    result = service.review()
    assert result['available']
    assert result['carry']['base'] == result['continuous']['base']
    assert result['carry']['opt']['summary']['end_value'] == pytest.approx(115762.5)
    assert result['continuous']['opt']['summary']['end_value'] == pytest.approx(140492.8)
    assert result['test']['opt']['summary']['end_value'] == pytest.approx(96000)
    assert '不应返回交易' not in json.dumps(result, ensure_ascii=False)
    data['carry']['opt']['annual'].pop()
    _write(archive, data)
    assert not service.review()['available']


def test_archive_unavailable_and_atomic_refresh(archive):
    assert 'scripts.reversal_compound' in service.review()['message']
    archive.write_bytes(b'not-gzip')
    assert service.review()['available'] is False
    data = sample()
    _write(archive, data)
    assert service.review()['opt']['period'] == 8
    replacement = archive.with_name('new.json.gz')
    data['opt']['period'] = 9
    _write(replacement, data)
    replacement.replace(archive)
    assert service.review()['opt']['period'] == 9


@pytest.mark.parametrize('mutate', [
    lambda data: data['base']['weights'].pop(),
    lambda data: data['opt'].update(weights=[20, 20, 20, 20, 30]),
    lambda data: data['continuous']['base']['annual'].pop(),
    lambda data: data['continuous']['opt']['annual'][0].update(year='2023'),
    lambda data: data['continuous']['opt']['annual'][0].update(start_value=100000),
    lambda data: data['test']['base']['annual'][0].update(year='2024'),
    lambda data: data['test']['base']['annual'][0].update(start_value=121000),
    lambda data: data['test']['opt']['summary'].update(account_return=float('nan')),
    lambda data: data['test']['opt']['summary'].update(win_rate=60),
    lambda data: data['continuous']['opt']['summary'].update(end_value=['不应返回交易']),
])
def test_incomplete_or_malformed_report_not_displayed(archive, mutate):
    data = sample()
    mutate(data)
    _write(archive, data)
    assert service.review()['available'] is False


def test_symlink_cannot_redirect_compound_archive(archive):
    elsewhere = archive.with_name('other.json.gz')
    _write(elsewhere, sample())
    try:
        archive.symlink_to(elsewhere)
    except OSError:
        pytest.skip('文件系统不支持符号链接')
    assert not service.review()['available']


def regime_sample():
    data = rotation_sample()
    row = dict(day='2026-12-31', state='修复', style='低波动稳健', target=65, period=10,
               exposure=.412, index=3900, ma60=3888, breadth=.61, limit_up=18, limit_down=3,
               turnover=1.06, flow=-.018, concentration=.57, leaders=['电池', '汽车零部件'],
               candidates=[dict(code='600001', industry='电池', amount=0, extra='无关字段'),
                           dict(code='000002', industry='汽车零部件', amount=6189.21)],
               trades=['不应返回交易'])
    data['days'] = [dict(row, day='2024-11-06', state='偏弱', target=0, period=0, candidates=[]),
                    row, dict(row, day='2026-01-05', state='强势', target=90, flow=None,
                              policy='均衡仓位', paused=True, candidates=row['candidates'][:1])]
    return data


def test_regime_day_keeps_archive_order_and_excludes_unrelated_details(archive):
    data = regime_sample()
    _write(service._REGIME, data)
    result = service.regime_review()
    assert result['available'] and result['day'] == '2026-12-31'
    assert result['dates'] == ['2026-12-31', '2026-01-05', '2024-11-06']
    assert result['state'] == '修复' and result['flow'] == -.018
    assert result['candidates'] == [dict(code='600001', industry='电池', amount=0),
                                    dict(code='000002', industry='汽车零部件', amount=6189.21)]
    assert set(result).isdisjoint({'days', 'training', 'controls', 'trades'})
    assert '不应返回交易' not in json.dumps(result, ensure_ascii=False)
    assert len(result['carry']['base']['annual']) == 4
    assert result['test']['opt']['summary']['end_value'] == 106000
    paused = service.regime_review('2026-01-05')
    assert paused['flow'] is None and paused['policy'] == '均衡仓位' and paused['paused']
    old = service.regime_review('2024-11-06')
    assert old['state'] == '偏弱' and old['candidates'] == [] and old['target'] == 0
    assert not service.review()['available']


@pytest.mark.parametrize('day', ['20261231', '2026-01-01', '2025-02-29', '../other', '2026-12-31T10:00'])
def test_regime_does_not_silently_switch_to_latest(archive, day):
    _write(service._REGIME, regime_sample())
    with pytest.raises(ValueError):
        service.regime_review(day)


@pytest.mark.parametrize('mutate', [
    lambda d: d['days'].append(d['days'][1]),
    lambda d: d['days'][1].update(target=101),
    lambda d: d['days'][1].update(paused=True),
    lambda d: d['days'][1].update(breadth=float('nan')),
    lambda d: d['days'][1]['candidates'][0].update(amount=-1),
    lambda d: d['days'][1]['candidates'][0].update(code='000002'),
    lambda d: d['days'][1]['candidates'][0].update(code='000002,600001'),
    lambda d: d['days'][1].update(leaders=[dict(trades='不可见')]),
    lambda d: d['carry']['base']['annual'].pop(),
])
def test_regime_incomplete_records_do_not_affect_compound(archive, mutate):
    _write(archive, sample())
    data = regime_sample()
    mutate(data)
    _write(service._REGIME, data)
    assert not service.regime_review()['available']
    assert service.review()['available']


def test_regime_missing_corrupt_refresh_and_redirect(archive):
    path = service._REGIME
    assert not service.regime_review()['available']
    path.write_bytes(b'broken')
    assert not service.regime_review()['available']
    data = regime_sample()
    _write(path, data)
    assert service.regime_review()['state'] == '修复'
    data['days'][1]['state'] = '震荡'
    _write(archive, data)
    archive.replace(path)
    assert service.regime_review()['state'] == '震荡'
    path.replace(archive)
    path.symlink_to(archive)
    assert not service.regime_review()['available']


def leader_sample():
    data = rotation_sample()
    data['selected'] = '轻度加权 · 最多延持 5 日 · 跟踪回撤 8%'
    events = [dict(code='600111', action='延持', reason='盈利延持', extra='不可见'),
              dict(code='000222', action='卖出', reason='到期')]
    row = dict(day='2026-11-09', index=4321., ma60=4230., paused=False, exposure=.28,
               policy=data['selected'], period=10, events=events, trades=['不应返回交易'],
               candidates=[dict(code='600001', industry='电池', original=2, leader=.824,
                                persistence=.655, streak=7, amount=10888.46, secret='不可见'),
                           dict(code='000002', industry='软件', original=1, leader=.562,
                                persistence=.535, streak=0, amount=0)])
    data['days'] = [dict(row, day='2026-12-31', paused=True, candidates=[], events=[]),
                    row, dict(row, day='2026-12-15', paused=True, candidates=row['candidates'][1:])]
    return data


def test_leader_day_events_and_budget_shortcuts(archive):
    _write(service._REGIME, regime_sample())
    assert 'scripts.leader_review all' in service.leader_review()['message']
    data = leader_sample()
    _write(service._LEADER, data)
    latest = service.leader_review()
    assert latest['available'] and latest['day'] == '2026-12-31' and latest['paused']
    assert latest['previous_buy'] == '2026-11-09' and latest['previous_event'] == '2026-12-15'
    assert latest['events'] == latest['candidates'] == []
    on_hold = service.leader_review(latest['previous_event'])
    assert on_hold['paused'] and on_hold['events'][1]['action'] == '卖出'
    assert on_hold['candidates'][0]['amount'] == 0
    order = service.leader_review(latest['previous_buy'])
    assert order['previous_buy'] is None and order['previous_event'] is None
    assert [stock['original'] for stock in order['candidates']] == [2, 1]
    assert order['candidates'][0] == dict(code='600001', industry='电池', original=2,
                                          leader=.824, persistence=.655, streak=7, amount=10888.46)
    assert order['events'][0] == dict(code='600111', action='延持', reason='盈利延持')
    assert set(order).isdisjoint({'days', 'controls', 'training', 'trades'})
    assert '不可见' not in json.dumps(order, ensure_ascii=False)
    assert len(order['carry']['base']['annual']) == 4 and order['test']['opt']['summary']['start_value'] == 100000
    assert service.regime_review()['state'] == '修复'
    for day in ('../../outside', '2026-02-29', '2025-01-01'):
        with pytest.raises(ValueError):
            service.leader_review(day)


@pytest.mark.parametrize('mutate', [
    lambda row: row.update(paused=True),
    lambda row: row['candidates'][0].update(original=1),
    lambda row: row['candidates'][0].update(persistence=float('nan')),
    lambda row: row['candidates'][0].update(leader=82),
    lambda row: row['candidates'][0].update(streak=21),
    lambda row: row['events'][0].update(action='执行买入'),
    lambda row: row['events'][0].update(reason=['假记录']),
    lambda row: row['events'][1].update(code='600111,000222'),
])
def test_bad_leader_decision_hidden(archive, mutate):
    data = leader_sample()
    mutate(data['days'][1])
    _write(service._LEADER, data)
    assert not service.leader_review('2026-11-09')['available']


def test_leader_versions_have_independent_dates_and_paths(archive):
    _write(service._LEADER, leader_sample())
    default = service.leader_review()
    assert default['version'] == 'default'
    for version, folder, command in [('profit10', '高盈利延持探索', 'all --strict'),
                                     ('rank_only', '仅排序探索', 'leader_review rank')]:
        assert command in service.leader_review(version=version)['message']
        path = service._LEADER.parent / folder / 'review.json.gz'
        path.parent.mkdir()
        other = leader_sample()
        other['selected'] = folder
        other['days'] = other['days'][1:]
        _write(path, other)
        result = service.leader_review(version=version)
        assert result['selected'] == folder and result['version'] == version
        assert result['day'] == '2026-12-15' and result['previous_buy'] == '2026-11-09'
        with pytest.raises(ValueError):
            service.leader_review(default['day'], version)
    assert service.leader_review() == default
    for invalid in ('', '../other', '高盈利延持探索', 'profit10/../rank_only', '/tmp/other.gz', []):
        with pytest.raises(ValueError):
            service.leader_review(version=invalid)


def weak_sample():
    data = leader_sample()
    data['selected'] = '弱市防守模拟'
    data['weak'] = dict(carry=dict(base=-.025, opt=.011), test=dict(base=-.01, opt=.002))
    for row in data['days']:
        row.update(state='弱势' if row['paused'] else '常态', target=25 if row['paused'] else 75,
                   ma60=4500 if row['paused'] else 4200, stop=.08 if row['paused'] else 0.,
                   policy=data['selected'], events=[dict(code='600001', action='卖出', reason='主动降仓')])
        for candidate in row['candidates']:
            candidate.update(excess5=.032, excess20=-.052)
    return data


def test_weak_version_has_its_own_baseline_metrics_and_events(archive):
    _write(service._LEADER, leader_sample())
    default = service.leader_review()
    assert 'scripts.weak_review all' in service.leader_review(version='weak')['message']
    data = weak_sample()
    data['days'][0]['prior_state'] = '预警'
    data['carry']['base'] = _report(['2023', '2024', '2025', '2026'], .18)
    _write(service._WEAK, data)
    weak = service.leader_review(version='weak')
    assert weak['version'] == 'weak' and weak['weak'] == data['weak']
    assert weak['carry']['base']['summary'] != default['carry']['base']['summary']
    assert weak['state'] == '弱势' and weak['target'] == 25 and weak['stop'] == .08
    assert weak['prior_state'] == '预警'
    assert weak['events'][0]['reason'] == '主动降仓'
    buy = service.leader_review(weak['previous_buy'], 'weak')
    assert buy['stop'] == 0 and buy['state'] == '常态'
    assert buy['candidates'][0]['excess5'] == .032 and buy['candidates'][0]['excess20'] == -.052
    assert service.leader_review() == default and 'weak' not in default
    data.pop('weak')
    _write(service._WEAK, data)
    assert service.leader_review(version='weak')['available']


@pytest.mark.parametrize('mutate', [
    lambda row: row.update(state='强势'),
    lambda row: row.update(prior_state='不明'),
    lambda row: row.update(stop=8),
    lambda row: row.update(target=91),
    lambda row: row['events'][0].update(action='延持'),
    lambda row: row['events'][0].update(reason='未知原因'),
    lambda row: row['candidates'][0].update(excess5=float('nan')),
])
def test_invalid_weak_market_record_not_displayed(archive, mutate):
    data = weak_sample()
    mutate(data['days'][1])
    _write(service._WEAK, data)
    assert not service.leader_review('2026-11-09', 'weak')['available']


def rebound_sample():
    data = weak_sample()
    data['selected'] = '分市场模型样本'
    for row in data['days']:
        row.update(phase='反弹' if row['paused'] else '上涨', rebound=3, model_ready=not row['paused'],
                   stop=.06 if row['paused'] else 0, prior_state='弱势', risk_limit=.72 if row['paused'] else 0,
                   policy=data['selected'], events=[dict(code='000001', action='卖出', reason='个股独立风险')])
        for item in row['candidates']:
            item.update(model=.84, risk=.36, unused='不应返回')
    return data


def test_rebound_model_and_risk_have_independent_archive_and_attribution(archive):
    _write(service._WEAK, weak_sample())
    old = service.leader_review(version='weak')
    assert 'scripts.rebound_review all' in service.leader_review(version='rebound')['message']
    data = rebound_sample()
    _write(service._REBOUND, data)
    latest = service.leader_review(version='rebound')
    assert latest['available'] and latest['version'] == 'rebound'
    assert latest['state'] == '弱势' and latest['phase'] == '反弹'
    assert latest['rebound'] == 3 and latest['risk_limit'] == .72 and latest['model_ready'] is False
    assert latest['stop'] == .06
    assert latest['events'][0]['reason'] == '个股独立风险'
    assert latest['weak'] == data['weak']
    buy = service.leader_review(latest['previous_buy'], 'rebound')
    assert buy['model_ready'] and buy['risk_limit'] == 0
    assert buy['phase'] == '上涨' and buy['prior_state'] == '弱势'
    assert buy['candidates'][0]['model'] == .84 and buy['candidates'][0]['risk'] == .36
    assert 'unused' not in buy['candidates'][0]
    assert service.leader_review(version='weak') == old


@pytest.mark.parametrize('mutate', [
    lambda row: row.update(phase='不明'),
    lambda row: row.update(phase='反弹', state='常态'),
    lambda row: row.update(phase='反弹', state='弱势', rebound=2),
    lambda row: row.update(rebound=5),
    lambda row: row.update(model_ready='false'),
    lambda row: row.update(risk_limit=72),
    lambda row: row['events'][0].update(reason='亏损退出'),
    lambda row: row['events'][0].update(reason='主动降仓'),
    lambda row: row['candidates'][0].update(model=86),
    lambda row: row['candidates'][0].update(risk=float('nan')),
])
def test_invalid_rebound_decision_hidden(archive, mutate):
    data = rebound_sample()
    mutate(data['days'][1])
    _write(service._REBOUND, data)
    assert not service.leader_review('2026-11-09', 'rebound')['available']


def payoff_sample():
    data = weak_sample()
    data.update(payoff=True, selected='反弹试仓 · 盈亏比均衡 · 预算缓调')
    for row in data['days']:
        paused = row['paused']
        row.update(phase='反弹' if paused else '上涨', rebound=3, stop=0, prior_state='弱势',
                   policy=data['selected'], events=[dict(code='000001', action='卖出', reason='到期')],
                   volatility=.015, recovery=dict(prob=.58, ready=not paused, diffusion=.64, confirm=not paused),
                   budget=dict(target=row['target'], stock=13.5, risk=1.125, dd=-.06, cut=False))
        row['candidates'] = [dict(item, eligible=bool(item['amount']) or paused,
                                  payoff=dict(win=.6, gain=.04, loss=.02 if item['amount'] else .08,
                                              ratio=2 if item['amount'] else .5, edge=.016 if item['amount'] else -.008,
                                              mae=.033, ready=not paused, extra='不可见'))
                             for item in row['candidates']]
    data['days'].append(dict(data['days'][0], day='2025-12-31'))
    data['days'].append(dict(data['days'][1], day='2026-12-14', events=[],
                             candidates=[dict(item, amount=0) for item in data['days'][1]['candidates']]))
    data['test']['opt'].update(
        curve=[dict(day=day, exposure=.16) for day in ('2026-11-09', '2026-12-14', '2026-12-15', '2026-12-31')],
        daily_orders=[[dict(code='600001', amount=8000)], [dict(code='600001', amount=6000)], [], []],
        daily_events=[[], [dict(code='000001', action='卖出', reason='到期')], [], []],
        budgets=[dict(target=12, stock=8., risk=.75, dd=-.11, cut=True) for _ in range(4)])
    return data


def test_payoff_shortcuts_respect_the_active_account(archive):
    _write(service._PAYOFF, payoff_sample())
    latest = service.leader_review(version='payoff')
    assert latest['previous_buy'] == '2026-11-09' and latest['previous_event'] == '2026-12-15'
    independent = latest['independent']
    assert independent['previous_buy'] == independent['previous_event'] == '2026-12-14'
    previous = service.leader_review(independent['previous_event'], 'payoff')
    assert previous['independent']['events'] and previous['independent']['amounts'] == {'600001': 6000}
    assert previous['independent']['previous_event'] is None
    assert previous['previous_event'] == '2026-11-09' and not previous['events']
    first = service.leader_review('2026-11-09', 'payoff')
    assert first['independent']['previous_buy'] is None and first['independent']['previous_event'] is None


def test_payoff_projects_each_accounts_own_daily_signals(archive):
    _write(service._LEADER, leader_sample())
    default = service.leader_review()
    assert 'scripts.payoff_review all' in service.leader_review(version='payoff')['message']
    data = payoff_sample()
    _write(service._PAYOFF, data)
    latest = service.leader_review(version='payoff')
    assert latest['version'] == 'payoff' and latest['weak'] == data['weak']
    assert latest['volatility'] == .015 and not latest['recovery']['ready']
    assert latest['recovery']['diffusion'] == .64 and not latest['recovery']['confirm']
    assert latest['independent_dates'] == latest['dates'][:-1]
    assert 'independent' not in service.leader_review('2025-12-31', 'payoff')
    day = service.leader_review(latest['previous_buy'], 'payoff')
    assert day['recovery']['prob'] == .58 and day['recovery']['ready']
    assert day['events'][0]['reason'] == '到期' and day['independent']['events'] == []
    assert day['independent']['amounts'] == {'600001': 8000} and day['independent']['exposure'] == .16
    assert day['independent']['target'] == 12 and day['independent']['budget']['cut']
    assert day['target'] == 75 and day['budget']['stock'] == 13.5 and not day['budget']['cut']
    assert day['candidates'][0]['amount'] == 10888.46 and day['candidates'][0]['eligible']
    assert day['candidates'][0]['payoff']['ratio'] == 2 and day['candidates'][1]['payoff']['edge'] < 0
    assert not day['candidates'][1]['eligible'] and '不可见' not in str(day)
    assert not {'daily_orders', 'daily_events', 'curve', 'budgets', 'trades', 'controls'} & set(day)
    assert service.leader_review() == default
    data['test']['opt'].pop('budgets')
    data['days'][0]['independent'] = {'amounts': {'000001': 1000}}
    _write(service._PAYOFF, data)
    summary = service.leader_review(version='payoff')
    assert summary['available'] and not summary['independent_dates'] and 'independent' not in summary


@pytest.mark.parametrize('mutate', [
    lambda d: d.update(payoff=False),
    lambda d: d['days'][1].update(volatility=-1),
    lambda d: d['days'][1]['events'][0].update(reason='个股独立风险'),
    lambda d: d['days'][1]['recovery'].update(prob=58),
    lambda d: d['days'][1]['recovery'].update(diffusion=-.01),
    lambda d: d['days'][1]['recovery'].update(confirm='false'),
    lambda d: d['days'][1]['budget'].update(stock=-1),
    lambda d: d['days'][1]['budget'].update(target=42),
    lambda d: d['days'][1]['budget'].update(dd=.01),
    lambda d: d['days'][1]['budget'].update(cut=1),
    lambda d: d['days'][1]['candidates'][0].update(eligible=False),
    lambda d: d['days'][1]['candidates'][0]['payoff'].update(win=60),
    lambda d: d['days'][1]['candidates'][0]['payoff'].update(edge=float('nan')),
    lambda d: d['days'][1]['candidates'][0]['payoff'].update(ratio=-1),
    lambda d: d['test']['opt']['curve'][0].update(day='2025-12-31'),
    lambda d: d['test']['opt']['daily_orders'][0][0].update(code='000002'),
    lambda d: d['test']['opt']['budgets'].pop(),
])
def test_invalid_payoff_record_not_shown(archive, mutate):
    data = payoff_sample()
    mutate(data)
    _write(service._PAYOFF, data)
    assert not service.leader_review('2026-11-09', 'payoff')['available']
