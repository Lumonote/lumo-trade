"""Audit failures must never discard the score that live analysis computed."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor

import pytest

from analysis import scoring_replay, scoring_runtime
from analysis.opportunity_scorer import OpportunityScorer
from data_store.scoring_snapshot_repo import load_for_run, snapshot_hash
from data_store.opportunity_repo import save_run
from tests.test_scoring_activation import score_runtime


def _scoring_fields(result):
    return {k: deepcopy(v) for k, v in result.items()
            if k not in {'input_snapshot', 'input_verification'}}


@pytest.mark.parametrize('failure_point', ['code_hash', 'snapshot_input', 'snapshot_output'])
def test_audit_failure_preserves_actual_score_and_marks_replay_unavailable(score_runtime, monkeypatch, failure_point):
    _, scorer, bars = score_runtime
    expected = scorer().calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    assert expected['total_score'] > 0

    def fail(*args, **kwargs):
        raise FileNotFoundError('frozen bundle has no source .py files')
    if failure_point == 'code_hash':
        monkeypatch.setattr(scoring_runtime, 'scoring_code_hash', fail)
    elif failure_point == 'snapshot_input':
        monkeypatch.setattr(scoring_replay, 'build_snapshot', fail)
    else:
        monkeypatch.setattr(scoring_replay, '_complete_snapshot', fail)

    result = scorer().calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    assert _scoring_fields(result) == _scoring_fields(expected)
    assert scoring_replay._STATE.get() is None
    snapshot = result['input_snapshot']
    assert snapshot['replayable'] is False
    assert result['input_verification']['inputs_complete'] is False
    assert snapshot_hash(snapshot) == snapshot['content_hash']
    with pytest.raises(ValueError, match='complete versioned'):
        scoring_replay.replay_snapshot(snapshot)
    run_id = save_run({'run_at': '2026-11-29T17:30:00'}, [{
        'code': '000001', 'total_score': result['total_score'], 'input_snapshot': snapshot,
    }])
    assert load_for_run(run_id)['000001']['replayable'] is False


def test_unsupported_input_metadata_does_not_skip_real_scoring(score_runtime):
    _, scorer, bars = score_runtime
    expected = scorer().calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    result = scorer().calculate_comprehensive_score('000001', historical_data=bars(),
                                                    fundamental_data={}, market_data={'extra': object()})
    assert _scoring_fields(result) == _scoring_fields(expected)
    assert result['input_snapshot']['replayable'] is False
    assert 'input_snapshot' in result['input_snapshot']['capture_errors']


def test_unsupported_component_metadata_keeps_component_score(score_runtime, monkeypatch):
    _, scorer, bars = score_runtime
    expected = scorer().calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    def _score_fundamental(*args, **kwargs):
        return 50, {'extra_metadata': object()}
    monkeypatch.setattr(OpportunityScorer, '_score_fundamental',
                        scoring_replay.record_component(_score_fundamental))
    result = scorer().calculate_comprehensive_score('000001', historical_data=bars(), fundamental_data={})
    assert result['total_score'] == expected['total_score']
    assert result['scores'] == expected['scores']
    assert result['rating'] == expected['rating']
    assert result['input_snapshot']['replayable'] is False
    assert '_score_fundamental' in result['input_snapshot']['capture_errors']


def test_parallel_audit_failures_preserve_scores_without_leaking_capture_state(score_runtime, monkeypatch):
    _, scorer, bars = score_runtime
    inputs = bars()
    expected = {code: scorer().calculate_comprehensive_score(code, historical_data=inputs,
                fundamental_data={})['total_score'] for code in ['000001', '000002', '000003']}
    def fail():
        raise FileNotFoundError('source absent')
    monkeypatch.setattr(scoring_runtime, 'scoring_code_hash', fail)
    def run(code):
        result = scorer().calculate_comprehensive_score(code, historical_data=inputs, fundamental_data={})
        assert scoring_replay._STATE.get() is None
        return result['stock_code'], result['total_score'], result['input_snapshot']['replayable']
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(run, list(expected) * 3))
    assert all(score == expected[code] and replayable is False for code, score, replayable in results)
