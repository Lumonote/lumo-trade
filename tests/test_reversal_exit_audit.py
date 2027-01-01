"""固定原买入和费用，独立复核连续账户早退配对。"""
from copy import deepcopy
import csv
from datetime import date, timedelta

import pytest

from analysis.screener_portfolio import Quote
from scripts import reversal_exit_audit as audit


def _fixture(period=6):
    data = []
    for i in range(16):
        # D+2 早退亏损，若继续持仓次日参考价减半，原到期日可盈利。
        ref = 10 if i <= 3 else 4.75 if i == 4 else 5
        px = 10 if i < 3 else 9.5 if i == 3 else 5
        q = Quote('样本', px, 0, ref, ref*1.1, ref*.9, 0, 0, True, open=px, volume=1000)
        data.append(dict(day=(date(2024, 12, 27)+timedelta(days=i)).isoformat(), quotes={'a': q}))
    setattr(data[1+period]['quotes']['a'], 'open' if period == 6 else 'close', 5.25)
    # 900 股，买入费 11.25，原卖出费 14.96。
    trade = dict(code='a', buy=data[1]['day'], entry=10, qty=900, basis=9011.25, fees=26.21,
                 sell=data[3]['day'], exit=9.5, pnl=-476.21, net=round(-476.21/9011.25, 12),
                 delayed=0, trigger_day=data[2]['day'], exit_reason='行业转弱')
    report = dict(curve=[dict(day=f['day']) for f in data], branches=[dict(period=period)], trades=[trade])
    return report, data


@pytest.mark.parametrize('period', [6, 10])
def test_fixed_basis_adjusted_units_and_exit_across_year_end(period):
    report, data = _fixture(period)
    original = deepcopy((report, data))
    row, total = audit.audit_exits(report, data, period)
    assert (report, data) == original
    assert row['reason'] == '行业转弱' and total == dict(row, reason='全部早退')
    assert row['n'] == row['losses'] == row['recovered'] == 1
    assert row['improvement_rate'] == row['early_win_rate'] == 0
    assert row['recovery_rate'] == row['expiry_win_rate'] == 1
    # 除权调整为 1800 股，卖出 9450 元，原到期费用 16.54。
    assert row['expiry_mean'] == pytest.approx(422.21/9011.25)
    assert row['delta'] == row['loss_delta'] == pytest.approx(-898.42/9011.25)
    assert row['pnl_delta'] == pytest.approx(-898.42)
    assert row['win_delta'] is None


def test_limit_down_then_suspension_and_first_available_open():
    report, data = _fixture()
    data[7]['quotes']['a'].open = 4.5
    data[8]['quotes']['a'].volume = 0
    data[9]['quotes'] = {}
    data[10]['quotes']['a'].open = 5.25
    row = audit.audit_exits(report, data, 6)[0]
    assert row['delayed'] == 1 and row['expiry_mean'] == pytest.approx(422.21/9011.25)


@pytest.mark.parametrize('end', [7, 8])
def test_end_of_study_excludes_unresolved_pairs_even_when_extra_quotes_available(end):
    report, data = _fixture()
    report['curve'] = report['curve'][:end]
    data[7]['quotes']['a'].open = 4.5
    row = audit.audit_exits(report, data, 6)[0]
    assert row['pending'] == row['total'] == 1 and row['n'] == 0
    for metric in ('early_mean', 'expiry_mean', 'delta', 'improvement_rate', 'pnl_delta'):
        assert row[metric] is None


@pytest.mark.parametrize('key,val', [('qty', 1000), ('basis', 9000), ('fees', 25),
                                     ('delayed', 2), ('trigger_day', '2024-12-30'), ('net', 0)])
def test_fail_closed_if_recorded_trade_cannot_be_reproduced(key, val):
    report, data = _fixture()
    report['trades'][0][key] = val
    with pytest.raises(ValueError):
        audit.audit_exits(report, data, 6)


def test_original_maturity_is_verified_but_excluded_from_early_groups():
    report, data = _fixture()
    old = report['trades'][0]
    old.update(sell=data[7]['day'], exit=5.25, exit_reason='到期', fees=27.79,
               pnl=422.21, net=round(422.21/9011.25, 12))
    del old['trigger_day']
    total, = audit.audit_exits(report, data, 6)
    assert total['total'] == total['n'] == 0


def test_export_uses_continuous_after_only_and_percentage_points(tmp_path, monkeypatch):
    report, data = _fixture()
    studies = [dict(label='模拟', plans=[dict(name='6日', period=6, after=report)])]
    monkeypatch.setattr(audit, 'SOURCES', {'sim': ('模拟', '')})
    monkeypatch.setattr(audit, 'OUTPUT', tmp_path)
    monkeypatch.setattr(audit, 'read', lambda source: (data, []))
    rows = audit.export(studies)
    with (tmp_path/'提前退出对照.csv').open(encoding='utf-8-sig') as f:
        row, total = csv.DictReader(f)
    assert total['退出原因'] == '全部早退' and row['退出原因'] == '行业转弱'
    assert float(row['早退减原到期均值差(百分点)']) == pytest.approx(rows[0]['delta']*100)
    assert float(row['早退减原到期净损益合计(元)']) == -898.42
