"""Offline executable probe for the actual scorer and its capture decorator.

Build this entry with PyInstaller and the generated scoring_code_manifest.json.
The scoring components are fixed synthetic facts; the real comprehensive scorer,
rules, capture, fingerprint loading and snapshot serialization run unchanged.
No network or database access is permitted, in source or in a frozen process.
"""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import socket
import sqlite3
import sys


def forbidden(*args, **kwargs):
    raise AssertionError('Frozen scoring probe cannot access network or databases')


socket.getaddrinfo = forbidden
socket.socket.connect = forbidden
sqlite3.connect = forbidden

import pandas as pd

from analysis import factor_history
from analysis.opportunity_scorer import OpportunityScorer
from analysis.scoring_replay import record_component, replay_snapshot
from analysis.scoring_runtime import scoring_code_hash


def score():
    components = {
        '_score_fundamental': (70., {}), '_score_liquidity': (70., {}),
        '_score_quantitative_models': (70., {'buy_count': 2, 'sell_count': 2}),
        '_score_technical_analysis': (70., {'RSI': 50, 'MA_status': '中性'}),
        '_score_momentum': (70., {'position_pct': .5, 'signals': []}),
        '_score_volume_health': (70., {'volume_health': '一般'}),
        '_score_investor_sentiment': (70., {}), '_score_sector_sentiment': (70., {}),
        '_score_events': (70., {}), '_score_dragon_tiger': (70., {}),
        '_check_low_position_start': (0., {}),
    }
    for name, value in components.items():
        def fixed_component(*args, value=value, **kwargs):
            return deepcopy(value)
        fixed_component.__name__ = name
        setattr(OpportunityScorer, name, record_component(fixed_component))
    factor_history.live_extra_factors = lambda code: {}
    scorer = OpportunityScorer.__new__(OpportunityScorer)
    for key in ('RATING_THRESHOLDS', 'DIMENSION_WEIGHTS', 'EXCLUSION_RULES', 'DYNAMIC_WEIGHT_PROFILES'):
        setattr(scorer, key, deepcopy(getattr(OpportunityScorer, key)))
    scorer.runtime_config_metadata = {'version': 'builtin', 'status': 'builtin'}
    scorer.advanced_analyzer = None
    scorer._data_fetcher = None
    bars = pd.DataFrame({'timestamps': pd.bdate_range(end='2025-02-03', periods=80),
                         'open': 10., 'high': 11., 'low': 9., 'close': 10.,
                         'volume': 100000., 'amount': 1000000.})
    bars.attrs.update(amount_unit='元', volume_unit='股', price_provenance={
        'source': 'synthetic-frozen-test', 'adjustment': 'qfq',
        'batch_id': 'synthetic', 'fetched_at': '2025-02-03T07:00:00+00:00',
    })
    return scorer.calculate_comprehensive_score('000001', historical_data=bars, fundamental_data={})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--expected-hash')
    parser.add_argument('--expected-score', type=float)
    parser.add_argument('--expect-audit-unavailable', action='store_true')
    args = parser.parse_args()
    if getattr(sys, 'frozen', False):
        assert not (Path(sys._MEIPASS) / 'analysis/opportunity_scorer.py').exists()
        assert not (Path(sys._MEIPASS) / 'analysis/scoring_runtime.py').exists()
    if args.expect_audit_unavailable:
        try:
            scoring_code_hash()
        except ValueError:
            pass
        else:
            raise AssertionError('Missing audit evidence must reject code validation')
    else:
        digest = scoring_code_hash()
        if args.expected_hash:
            assert digest == args.expected_hash
    result = score()
    assert not result.get('error'), result
    assert result['total_score'] > 0, result
    assert result['rating'] in ('S', 'A+', 'A', 'B', 'C'), result
    if args.expected_score is not None:
        assert result['total_score'] == args.expected_score
    snapshot = result.get('input_snapshot') or {}
    if args.expect_audit_unavailable:
        assert not snapshot.get('replayable'), snapshot
    else:
        assert snapshot['scoring_code_hash'] == digest
        assert snapshot['replayable'], snapshot
        assert replay_snapshot(snapshot)['total_score'] == result['total_score']
    print(json.dumps({'frozen': bool(getattr(sys, 'frozen', False)),
                      'total_score': result['total_score'], 'rating': result['rating'],
                      'replayable': bool(snapshot.get('replayable')),
                      'scoring_code_hash': snapshot.get('scoring_code_hash')}, sort_keys=True))


if __name__ == '__main__':
    main()
