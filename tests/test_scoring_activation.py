"""The actual scorer, candidate replay, and activation share one weight schema."""
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from analysis.opportunity_scorer import OpportunityScorer
from analysis.scoring_replay import record_component
from analysis.scoring_replay import replay_snapshot
from analysis.scoring_rules import RULESET_VERSION
from analysis.scoring_runtime import VALIDATION_METHOD, candidate_hash, scoring_code_hash, validate_candidate
from analysis.scoring_validation import validate_scoring_candidate
from data_store.scoring_snapshot_repo import snapshot_hash
from scripts.auto_backtest import activate_scoring_candidate


def _write(path, value):
    path.write_text(json.dumps(value), encoding='utf-8')
    return path


def _candidate():
    baseline = OpportunityScorer.__new__(OpportunityScorer).scoring_parameters()
    candidate = {
        'schema_version': 2, 'version': 'test-candidate-v1', 'status': 'candidate',
        'ruleset_version': RULESET_VERSION, 'training_labels_end': '2025-01-01',
        'scoring_code_hash': scoring_code_hash(),
        'baseline_parameters': deepcopy(baseline), **deepcopy(baseline),
    }
    for weights in candidate['dynamic_weight_profiles'].values():
        weights['quantitative'] -= .10
        weights['position_timing'] += .10
    candidate['candidate_hash'] = candidate_hash(candidate)
    return candidate


@pytest.fixture
def score_runtime(tmp_path, monkeypatch, isolated_price_db):
    cfg = tmp_path / 'active.json'
    monkeypatch.setenv('KRONOS_SCORING_CONFIG', str(cfg))
    monkeypatch.setattr('analysis.factor_history.live_extra_factors', lambda code: {})

    scores = {
        '_score_fundamental': (50, {}), '_score_liquidity': (50, {}),
        '_score_technical_analysis': (50, {'RSI': 50, 'MA_status': '中性'}),
        '_score_volume_health': (50, {'volume_health': '一般'}),
        '_score_investor_sentiment': (50, {}), '_score_sector_sentiment': (50, {}),
        '_score_events': (50, {}), '_score_dragon_tiger': (50, {}),
        '_check_low_position_start': (0, {}),
    }
    def patch_component(name, fn):
        fn.__name__ = name
        monkeypatch.setattr(OpportunityScorer, name, record_component(fn))
    for name, value in scores.items():
        patch_component(name, lambda *args, value=value, **kwargs: deepcopy(value))
    patch_component('_score_quantitative_models',
                    lambda self, code, *args, **kwargs:
                    (89 if code == '000001' else 50, {'buy_count': 2, 'sell_count': 2}))
    patch_component('_score_momentum',
                    lambda self, code, *args, **kwargs:
                    ({'000001': 10, '000002': 50, '000003': 20}[code],
                     {'position_pct': .5, 'signals': []}))
    monkeypatch.setattr(OpportunityScorer, '_check_exclusion_rules', lambda *a: [])

    def scorer():
        value = OpportunityScorer.__new__(OpportunityScorer)
        value._load_runtime_config()
        value.advanced_analyzer = None
        value._data_fetcher = None
        return value

    def bars(day='2025-02-03'):
        values = pd.DataFrame({'timestamps': pd.bdate_range(end=day, periods=80),
                               'open': 10., 'high': 11., 'low': 9., 'close': 10.,
                               'volume': 100000., 'amount': 1000000.})
        values.attrs['price_provenance'] = {
            'source': 'test-fixture', 'adjustment': 'qfq', 'batch_id': 'synthetic',
            'fetched_at': day + 'T07:00:00+00:00',
        }
        values.attrs.update(amount_unit='元', volume_unit='股')
        return values
    return cfg, scorer, bars


def _holdout(score_runtime, tmp_path):
    _, scorer, bars = score_runtime
    cases = []
    for day in pd.bdate_range('2025-02-03', periods=10):
        for code, realized in [('000001', 0.), ('000002', 5.), ('000003', -5.)]:
            result = scorer().calculate_comprehensive_score(code, historical_data=bars(day.date().isoformat()),
                                                             fundamental_data={})
            snapshot = result['input_snapshot']
            # Synthetic historical clock for a deterministic offline integration fixture.
            snapshot['captured_at'] = day.date().isoformat() + 'T08:00:00+00:00'
            snapshot['content_hash'] = snapshot_hash(snapshot)
            assert snapshot['replayable'], snapshot
            cases.append({
                'stock_code': code, 'report_date': day.date().isoformat(),
                'entry_date': (day + pd.offsets.BDay()).date().isoformat(),
                'return_5d_exit_date': (day + pd.offsets.BDay(5)).date().isoformat(),
                'return_5d_verified': True, 'price_basis_5d': 'verified_qfq',
                'execution_status_5d': 'verified', 'return_5d': realized,
                'round_trip_cost_pct': .2, 'snapshot': snapshot,
            })
    from data_store.opportunity_repo import save_run
    manifests = {}
    for day in sorted({case['report_date'] for case in cases}):
        pool = [case for case in cases if case['report_date'] == day]
        run_id = save_run({'run_at': day + 'T16:00:00', 'run_date': day,
                           'candidates': len(pool), 'analyzed': len(pool)},
                          [{'code': case['stock_code'], 'input_snapshot': case['snapshot']} for case in pool])
        manifests[day] = {'source_run_id': run_id, 'stock_codes': [case['stock_code'] for case in pool]}
    return _write(tmp_path / 'cases.json', {'complete_decision_pools': True, 'cases': cases,
                                          'decision_pool_manifest': manifests})


def test_old_optimizer_config_does_not_change_live_parameters(score_runtime):
    cfg, scorer, _ = score_runtime
    defaults = scorer().scoring_parameters()
    _write(cfg, {'generated_at': '2026-06-02', 'sample_count': 502,
                 'dimension_weights': {'quantitative': .01},
                 'rating_thresholds': {'S': 99}, 'exclusion_rules': {'max_change_20d': 5}})
    actual = scorer()
    assert actual.scoring_parameters() == defaults
    assert actual.runtime_config_metadata['status'] == 'rejected'


def test_candidate_file_never_activates_without_holdout(score_runtime):
    cfg, scorer, _ = score_runtime
    _write(cfg, _candidate())
    actual = scorer()
    assert actual.DYNAMIC_WEIGHT_PROFILES == OpportunityScorer.DYNAMIC_WEIGHT_PROFILES
    assert actual.runtime_config_metadata['status'] == 'rejected'


def test_validate_activate_reload_changes_actual_score(score_runtime, tmp_path):
    cfg, scorer, bars = score_runtime
    before = scorer().calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    candidate_path = _write(tmp_path / 'candidate.json', _candidate())
    validated = validate_scoring_candidate(str(candidate_path), str(_holdout(score_runtime, tmp_path)), top_k=1)
    assert validated['passed'] is True
    assert validated['evidence']['mean_daily_net_return_delta'] == pytest.approx(5.0)
    assert not cfg.exists()  # Validation itself is read-only with respect to active config.
    activation = activate_scoring_candidate(str(candidate_path), validated['validation_path'], str(cfg))
    loaded = scorer()
    after = loaded.calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    assert activation['applied'] is True
    assert after['weight_mode'] == 'base'
    assert after['weights_used'] == _candidate()['dynamic_weight_profiles']['base']
    assert after['base_weighted_score'] == pytest.approx(before['base_weighted_score'] - 7.9)
    assert after['total_score'] == pytest.approx(before['total_score'] - 7.9)
    assert after['scoring_config']['version'] == 'test-candidate-v1'
    assert after['scoring_config']['candidate_hash'] == activation['candidate_hash']
    assert OpportunityScorer.DYNAMIC_WEIGHT_PROFILES['base']['quantitative'] == .25
    loaded.DYNAMIC_WEIGHT_PROFILES['base']['quantitative'] = .9
    assert scorer().DYNAMIC_WEIGHT_PROFILES['base']['quantitative'] == pytest.approx(.15)


@pytest.mark.parametrize('mutation', ['hash', 'negative_weight', 'nan_weight', 'overlap', 'unvalidated',
                                    'execution', 'ci', 'ruleset', 'missing_mode', 'code_changed',
                                    'invalid_sample_count', 'future_validation', 'flat_wins', 'loss', 'tail', 'old_schema'])
def test_activation_rejects_invalid_or_unproven_candidate(score_runtime, tmp_path, mutation):
    cfg, _, _ = score_runtime
    original = {'rating_thresholds': {'S': 91}}
    _write(cfg, original)
    candidate = _candidate()
    evidence = {
        'method': VALIDATION_METHOD, 'candidate_hash': candidate['candidate_hash'],
        'ruleset_version': RULESET_VERSION, 'passed': True, 'sample_count': 30, 'decision_days': 10,
        'snapshot_coverage': 1., 'verified_outcome_coverage': 1., 'verified_execution_coverage': 1.,
        'validation_start': '2025-02-01', 'validation_end': '2025-03-01',
        'validation_labels_end': '2025-03-08', 'validated_at': '2025-03-09',
        'mean_daily_net_return_delta': 1., 'delta_ci95_lower': .5, 'dataset_hash': 'synthetic',
        'baseline_win_rate': .4, 'candidate_win_rate': .6, 'candidate_mean_net_return': .5,
        'baseline_tail_mean': -4., 'candidate_tail_mean': -3.,
    }
    if mutation == 'hash':
        candidate['version'] = 'edited-after-validation'
    elif mutation in ('negative_weight', 'nan_weight', 'missing_mode'):
        if mutation == 'missing_mode':
            del candidate['dynamic_weight_profiles']['news_driven']
        else:
            candidate['dynamic_weight_profiles']['base']['quantitative'] = -1 if mutation == 'negative_weight' else float('nan')
        if mutation != 'nan_weight':
            candidate['candidate_hash'] = candidate_hash(candidate)
            evidence['candidate_hash'] = candidate['candidate_hash']
    elif mutation == 'overlap':
        evidence['validation_start'] = candidate['training_labels_end']
    elif mutation == 'unvalidated':
        evidence['passed'] = False
    elif mutation == 'execution':
        evidence['verified_execution_coverage'] = .99
    elif mutation == 'ci':
        evidence['delta_ci95_lower'] = -.1
    elif mutation == 'ruleset':
        evidence['ruleset_version'] = 'old'
    elif mutation == 'code_changed':
        candidate['scoring_code_hash'] = 'old-code'
        candidate['candidate_hash'] = candidate_hash(candidate)
        evidence['candidate_hash'] = candidate['candidate_hash']
    elif mutation == 'invalid_sample_count':
        evidence['sample_count'] = float('nan')
    elif mutation == 'future_validation':
        evidence['validated_at'] = '2099-01-01'
    elif mutation == 'flat_wins':
        evidence['candidate_win_rate'] = .4
    elif mutation == 'loss':
        evidence['candidate_mean_net_return'] = -.5
    elif mutation == 'tail':
        evidence['candidate_tail_mean'] = -5.
    elif mutation == 'old_schema':
        evidence['method'] = 'point_in_time_full_scorer_holdout_v1'
    candidate_path = _write(tmp_path / 'candidate.json', candidate)
    evidence_path = _write(tmp_path / 'validation.json', evidence)
    with pytest.raises(ValueError):
        activate_scoring_candidate(str(candidate_path), str(evidence_path), str(cfg))
    assert json.loads(cfg.read_text()) == original


@pytest.mark.parametrize('mutation', ['unverified_prices', 'future_capture', 'wrong_symbol', 'late_prices',
                                    'unverified_execution', 'incomplete_pool', 'duplicate', 'omitted_stock',
                                    'future_bar', 'unclosed_bar', 'stale_formula', 'component_error',
                                    'raw_price_mismatch'])
def test_holdout_rejects_invalid_history(score_runtime, tmp_path, mutation):
    candidate_path = _write(tmp_path / 'candidate.json', _candidate())
    cases_path = _holdout(score_runtime, tmp_path)
    dataset = json.loads(cases_path.read_text())
    case = dataset['cases'][0]
    if mutation == 'unverified_prices':
        case['snapshot']['price_basis']['verified'] = False
    elif mutation == 'future_capture':
        case['snapshot']['captured_at'] = '2026-11-29T08:00:00+00:00'
    elif mutation == 'wrong_symbol':
        case['snapshot']['stock_code'] = '600000'
    elif mutation == 'late_prices':
        case['snapshot']['price_basis']['fetched_at'] = '2026-11-29T08:00:00+00:00'
    elif mutation == 'unverified_execution':
        case['execution_status_5d'] = 'daily_bar_fill_unverified'
    elif mutation == 'incomplete_pool':
        dataset['complete_decision_pools'] = False
    elif mutation == 'duplicate':
        dataset['cases'].append(deepcopy(case))
    elif mutation == 'omitted_stock':
        dataset['decision_pool_manifest'][case['report_date']]['stock_codes'].append('600001')
    elif mutation == 'future_bar':
        case['snapshot']['inputs']['historical_data']['records'][-1]['timestamps'] = '2026-11-29'
    elif mutation == 'unclosed_bar':
        case['snapshot']['captured_at'] = case['report_date'] + 'T06:00:00+00:00'
        case['snapshot']['price_basis']['fetched_at'] = case['report_date'] + 'T05:00:00+00:00'
        case['snapshot']['inputs']['historical_data']['attrs']['price_provenance']['fetched_at'] = case['snapshot']['price_basis']['fetched_at']
    elif mutation == 'stale_formula':
        case['snapshot']['scoring_code_hash'] = 'old-code'
    elif mutation == 'component_error':
        case['snapshot']['components']['_score_technical_analysis'][1]['error'] = 'provider failed'
    elif mutation == 'raw_price_mismatch':
        case['snapshot']['inputs']['historical_data']['attrs']['price_provenance']['adjustment'] = 'raw'
    case['snapshot']['content_hash'] = snapshot_hash(case['snapshot'])
    _write(cases_path, dataset)
    with pytest.raises(ValueError):
        validate_scoring_candidate(str(candidate_path), str(cases_path), top_k=1)


def test_zero_position_selects_bottom_profile(score_runtime):
    _, scorer, _ = score_runtime
    weights, mode = scorer()._select_dynamic_weights(
        {'details': {'momentum': {'position_pct': 0., 'signals': ['底部启动']}}})
    assert mode == 'bottom_start'
    assert weights == OpportunityScorer.DYNAMIC_WEIGHT_PROFILES[mode]


def test_capture_persist_load_and_replay_preserves_total_and_combined_score(score_runtime, isolated_price_db):
    from data_store import opportunity_repo, scoring_snapshot_repo
    _, scorer, bars = score_runtime

    class Analyzer:
        calls = 0
        def full_analysis(self, **kwargs):
            self.calls += 1
            return {'overall_score': {'final_score': 72.5}, 'note': 'synthetic captured external input'}

    original = scorer()
    analyzer = Analyzer()
    original.advanced_analyzer = analyzer
    result = original.calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    snapshot = json.loads(json.dumps(result['input_snapshot'], allow_nan=False))
    assert snapshot['replayable'] is True
    assert 'advanced_analysis' in snapshot['components']
    assert result['combined_score'] != result['total_score']
    run = opportunity_repo.save_run({'run_at': '2025-02-03T16:00:00', 'run_date': '2025-02-03'},
                                   [{'code': '000001', 'total_score': result['combined_score'],
                                     'input_snapshot': snapshot}])
    restored = scoring_snapshot_repo.load_for_run(run)['000001']
    replayed = replay_snapshot(restored)
    for key in ('total_score', 'combined_score', 'rating', 'combined_rating', 'weights_used', 'weight_mode'):
        assert replayed[key] == result[key]
    assert analyzer.calls == 1


@pytest.mark.parametrize('component', ['_score_quantitative_models', 'live_extra_factors', 'advanced_analysis'])
def test_missing_replay_component_cannot_be_silently_scored_as_zero(score_runtime, component):
    from types import SimpleNamespace
    _, scorer, bars = score_runtime
    original = scorer()
    original.advanced_analyzer = SimpleNamespace(full_analysis=lambda **kw: {'overall_score': {'final_score': 72.5}})
    snapshot = original.calculate_comprehensive_score('000001', historical_data=bars(),
                                                       fundamental_data={})['input_snapshot']
    del snapshot['components'][component]
    snapshot['content_hash'] = snapshot_hash(snapshot)
    with pytest.raises(ValueError, match='Missing archived scoring component'):
        replay_snapshot(snapshot)


def test_capture_exposes_unverified_price_basis(score_runtime):
    _, scorer, bars = score_runtime
    history = bars()
    history.attrs.clear()
    result = scorer().calculate_comprehensive_score('000001', historical_data=history, fundamental_data={})
    assert result['input_snapshot']['price_basis']['verified'] is False
    assert result['input_verification']['adjustment_verified'] is False
    assert result['input_verification']['historical_strategy_validated'] is False


def test_failed_advanced_analysis_is_not_a_complete_replay(score_runtime):
    from types import SimpleNamespace
    _, scorer, bars = score_runtime
    def failure(**kwargs):
        raise ValueError('synthetic upstream failure')
    original = scorer()
    original.advanced_analyzer = SimpleNamespace(full_analysis=failure)
    result = original.calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    assert result['input_snapshot']['replayable'] is False
    assert 'advanced_analysis' in result['input_snapshot']['missing_components']
    with pytest.raises(ValueError, match='complete versioned'):
        replay_snapshot(result['input_snapshot'])


@pytest.mark.parametrize('component', ['_score_quantitative_models', '_score_technical_analysis'])
def test_component_error_fallback_is_not_a_complete_replay(score_runtime, monkeypatch, component):
    _, scorer, bars = score_runtime
    def failed_component(*args, **kwargs):
        return 50., {'error': 'synthetic swallowed component failure'}
    failed_component.__name__ = component
    monkeypatch.setattr(OpportunityScorer, component, record_component(failed_component))
    result = scorer().calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    assert result['input_snapshot']['replayable'] is False
    with pytest.raises(ValueError):
        replay_snapshot(result['input_snapshot'])


def test_late_scoring_exception_cannot_be_replayed(score_runtime, monkeypatch):
    _, scorer, bars = score_runtime
    def failed_rating(*args):
        raise RuntimeError('synthetic final-stage exception')
    monkeypatch.setattr(OpportunityScorer, '_get_rating', failed_rating)
    result = scorer().calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    assert result['error'] == 'synthetic final-stage exception'
    assert result['input_snapshot']['replayable'] is False
    with pytest.raises(ValueError):
        replay_snapshot(result['input_snapshot'])


@pytest.mark.parametrize('dependency', ['analysis/factor_history.py', 'analysis/advanced_analysis.py',
                                      'data_store/price_provenance.py', 'data_store/scoring_snapshot_repo.py',
                                      'data_store/opportunity_repo.py'])
def test_changed_indirect_dependency_invalidates_candidate(monkeypatch, dependency):
    candidate = _candidate()
    original_read = Path.read_bytes
    def changed_read(path):
        content = original_read(path)
        return content + b'\n# changed semantic dependency\n' if str(path).endswith(dependency) else content
    monkeypatch.setattr(Path, 'read_bytes', changed_read)
    assert scoring_code_hash() != candidate['scoring_code_hash']
    with pytest.raises(ValueError, match='implementation changed'):
        validate_candidate(candidate, OpportunityScorer.__new__(OpportunityScorer).scoring_parameters())


def test_manifest_cannot_omit_stock_even_when_cases_and_declaration_agree(score_runtime, tmp_path):
    candidate_path = _write(tmp_path / 'candidate.json', _candidate())
    cases_path = _holdout(score_runtime, tmp_path)
    dataset = json.loads(cases_path.read_text())
    dataset['cases'] = [case for case in dataset['cases'] if case['stock_code'] != '000003']
    for manifest in dataset['decision_pool_manifest'].values():
        manifest['stock_codes'].remove('000003')
    _write(cases_path, dataset)
    with pytest.raises(ValueError, match='complete archived candidate pool'):
        validate_scoring_candidate(str(candidate_path), str(cases_path), top_k=1)


@pytest.mark.parametrize('unit', ['amount_unit', 'volume_unit'])
def test_validator_rejects_archived_unknown_raw_units(score_runtime, tmp_path, unit):
    cfg, scorer, bars = score_runtime
    def unknown_units(day='2025-02-03'):
        value = bars(day)
        value.attrs[unit] = 'unknown'
        return value
    candidate_path = _write(tmp_path / 'candidate.json', _candidate())
    cases_path = _holdout((cfg, scorer, unknown_units), tmp_path)
    with pytest.raises(ValueError, match='explicit canonical'):
        validate_scoring_candidate(str(candidate_path), str(cases_path), top_k=1)


def test_validation_cannot_relabel_archived_snapshot_units(score_runtime, tmp_path):
    candidate_path = _write(tmp_path / 'candidate.json', _candidate())
    cases_path = _holdout(score_runtime, tmp_path)
    dataset = json.loads(cases_path.read_text())
    snapshot = dataset['cases'][0]['snapshot']
    snapshot['inputs']['historical_data']['attrs']['amount_unit'] = '万元'
    snapshot['content_hash'] = snapshot_hash(snapshot)
    _write(cases_path, dataset)
    with pytest.raises(ValueError, match='original archived run'):
        validate_scoring_candidate(str(candidate_path), str(cases_path), top_k=1)
