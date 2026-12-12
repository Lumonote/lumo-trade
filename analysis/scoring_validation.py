"""Independent holdout evaluation of actual scorer configurations.

Cases contain the complete point-in-time candidate pool for each decision day,
captured scorer snapshots and verified subsequent outcomes. Do not pass only a
winning subset or the optimizer's training samples. All selected outcomes must be
mature before evaluation; missing data causes rejection, never survivor filtering.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date, datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from analysis.scoring_rules import RULESET_VERSION
from analysis.scoring_runtime import (
    MIN_VALIDATION_DAYS, MIN_VALIDATION_SAMPLES, VALIDATION_METHOD,
    validate_candidate, validate_holdout, validate_parameters, write_json_atomic,
)


def _scorer(parameters: dict):
    from analysis.opportunity_scorer import OpportunityScorer
    scorer = OpportunityScorer.__new__(OpportunityScorer)
    scorer.DYNAMIC_WEIGHT_PROFILES = {k: dict(v) for k, v in parameters['dynamic_weight_profiles'].items()}
    scorer.DIMENSION_WEIGHTS = dict(scorer.DYNAMIC_WEIGHT_PROFILES['base'])
    scorer.RATING_THRESHOLDS = dict(parameters['rating_thresholds'])
    scorer.EXCLUSION_RULES = dict(parameters['exclusion_rules'])
    scorer.runtime_config_metadata = {'version': 'holdout', 'status': 'validation'}
    scorer.advanced_analyzer = None
    scorer._data_fetcher = None
    return scorer


def _archived_pool(report: str, manifest: dict) -> dict:
    """Resolve pool membership and snapshot identities from the actual run store."""
    from data_store.connection import get_conn
    from data_store.scoring_snapshot_repo import load_for_run, snapshot_hash
    run_id = manifest.get('source_run_id')
    if type(run_id) is not int or run_id <= 0:
        raise ValueError('manifest must reference a persisted source run')
    conn = get_conn()
    run = conn.execute('SELECT run_date,candidates,analyzed FROM opportunity_run WHERE id=?',
                       (run_id,)).fetchone()
    if run is None or run['run_date'] != report:
        raise ValueError('manifest source run does not match the report date')
    codes = {row[0] for row in conn.execute('SELECT code FROM opportunity_item WHERE run_id=?', (run_id,))}
    declared = manifest.get('stock_codes')
    if (not codes or not isinstance(declared, list) or len(set(declared)) != len(declared)
            or set(declared) != codes or run['analyzed'] != len(codes)
            or run['candidates'] != len(codes)):
        raise ValueError('manifest does not cover the complete archived candidate pool')
    snapshots = load_for_run(run_id)
    if set(snapshots) != codes or any(value.get('content_hash') != snapshot_hash(value)
                                     for value in snapshots.values()):
        raise ValueError('archived candidate pool lacks intact original input snapshots')
    return snapshots


def validate_scoring_candidate(candidate_path: str, cases_path: str, *, top_k: int = 10,
                              validation_path: str | None = None) -> dict:
    """Replay a frozen candidate once on later full pools and write gate evidence.

    ``cases_path`` is an object with ``complete_decision_pools: true``, a list of
    ``cases``, and ``decision_pool_manifest`` mapping each report_date to its
    source_run_id and full stock_codes, checked against the configured SQLite archive.
    No (entry_date, stock_code) may repeat. Each case
    includes report_date, entry_date, return_5d_exit_date, return_5d (percent),
    return_5d_verified, price_basis_5d='verified_qfq', execution_status_5d='verified',
    round_trip_cost_pct and snapshot. Archived snapshots lacking
    raw inputs are rejected by replay_snapshot; scores are never fabricated.
    """
    from analysis.opportunity_scorer import OpportunityScorer
    from analysis.scoring_replay import replay_snapshot
    with open(candidate_path, encoding='utf-8') as stream:
        candidate = json.load(stream)
    defaults = OpportunityScorer.__new__(OpportunityScorer).scoring_parameters()
    proposed = validate_candidate(candidate, defaults)
    baseline = validate_parameters(candidate['baseline_parameters'], defaults)
    with open(cases_path, encoding='utf-8') as stream:
        dataset = json.load(stream)
    if dataset.get('complete_decision_pools') is not True:
        raise ValueError('complete decision pools are required')
    manifests = dataset.get('decision_pool_manifest')
    if not isinstance(manifests, dict) or not manifests:
        raise ValueError('archived full-pool membership manifest is required')
    archives = {report: _archived_pool(report, manifest) for report, manifest in manifests.items()}
    cases = dataset.get('cases', [])
    if not isinstance(cases, list) or len(cases) < MIN_VALIDATION_SAMPLES:
        raise ValueError('insufficient holdout cases')
    if isinstance(top_k, bool) or not isinstance(top_k, int) or top_k < 1:
        raise ValueError('top_k must be positive')
    train_end = date.fromisoformat(candidate['training_labels_end'])
    seen = set()
    pools = {}
    latest_outcome = train_end
    for case in cases:
        report = date.fromisoformat(case['report_date'])
        entry = date.fromisoformat(case['entry_date'])
        exit_day = date.fromisoformat(case['return_5d_exit_date'])
        if not train_end < report < entry <= exit_day <= date.today():
            raise ValueError('holdout overlaps training or contains immature/invalid dates')
        if case.get('return_5d_verified') is not True:
            raise ValueError('unverified holdout outcome')
        if case.get('price_basis_5d') != 'verified_qfq' or case.get('execution_status_5d') != 'verified':
            raise ValueError('verified adjustment basis and execution evidence are required')
        realized = case.get('return_5d')
        costs = case.get('round_trip_cost_pct')
        if (isinstance(realized, bool) or not isinstance(realized, (int, float))
                or not math.isfinite(realized) or isinstance(costs, bool)
                or not isinstance(costs, (int, float)) or not math.isfinite(costs) or costs < 0):
            raise ValueError('finite returns and explicit nonnegative costs are required')
        snapshot = case.get('snapshot')
        if not isinstance(snapshot, dict) or snapshot.get('replayable') is not True:
            raise ValueError('complete replayable point-in-time snapshot is required')
        code = str(case['stock_code'])
        archived = archives.get(report.isoformat(), {}).get(code)
        if archived is None or archived != snapshot:
            raise ValueError('holdout snapshot differs from the original archived run')
        if snapshot.get('scoring_code_hash') != candidate['scoring_code_hash']:
            raise ValueError('snapshot components were produced by a different scoring implementation')
        if str(snapshot.get('stock_code')) != code:
            raise ValueError('snapshot symbol does not match holdout outcome')
        captured = datetime.fromisoformat(snapshot['captured_at'])
        if captured.tzinfo is None or captured.astimezone(ZoneInfo('Asia/Shanghai')).date() != report:
            raise ValueError('snapshot must have been captured on the actual report date')
        basis = snapshot.get('price_basis') or {}
        if (basis.get('verified') is not True or basis.get('adjustment') != 'qfq'
                or not basis.get('source') or not basis.get('batch_id') or basis.get('mixed')):
            raise ValueError('snapshot requires a single verified adjusted price batch')
        fetched = datetime.fromisoformat(basis['fetched_at'])
        if fetched.tzinfo is None or fetched > captured:
            raise ValueError('snapshot prices were not available at decision time')
        from data_store.scoring_snapshot_repo import decode
        from data_store.price_provenance import price_basis_status
        historical = decode(snapshot.get('inputs', {}).get('historical_data'))
        if not isinstance(historical, pd.DataFrame) or historical.empty or 'timestamps' not in historical:
            raise ValueError('raw historical bars are required for point-in-time validation')
        if price_basis_status(historical) != basis:
            raise ValueError('snapshot price basis differs from the captured raw bars')
        if historical.attrs.get('volume_unit') not in ('股', 'share', 'shares'):
            raise ValueError('snapshot volume must have explicit canonical share units')
        if ('amount' in historical and
                historical.attrs.get('amount_unit') not in ('元', 'CNY', 'yuan')):
            raise ValueError('snapshot amount must have explicit canonical yuan units')
        timestamps = pd.to_datetime(historical.timestamps, errors='coerce')
        if timestamps.isna().any() or not timestamps.is_monotonic_increasing or timestamps.duplicated().any():
            raise ValueError('historical bar timestamps are invalid or duplicated')
        if timestamps.dt.tz is not None:
            timestamps = timestamps.dt.tz_convert('Asia/Shanghai')
        last_day = timestamps.iloc[-1].date()
        captured_local = captured.astimezone(ZoneInfo('Asia/Shanghai'))
        if last_day > report or (last_day == report and captured_local.hour < 15):
            raise ValueError('future or unclosed bars in historical scoring inputs')
        for component in snapshot.get('components', {}).values():
            value = decode(component)
            detail = value[1] if isinstance(value, (list, tuple)) and len(value) == 2 else value
            if isinstance(detail, dict) and (detail.get('error') or detail.get('degraded')):
                raise ValueError('errored or degraded captured scoring component')
        identity = (entry, code)
        if identity in seen:
            raise ValueError('duplicate stock in a decision session')
        seen.add(identity)
        pool = pools.setdefault(entry, {'report': report, 'rows': []})
        if pool['report'] != report:
            raise ValueError('multiple competing reports for one execution session')
        scores = []
        for parameters in (baseline, proposed):
            result = replay_snapshot(snapshot, scorer=_scorer(parameters))
            if result.get('error') or result.get('replay_error'):
                raise ValueError('full scorer replay failed')
            if result.get('skip_reason') != 'quant_buy_lt_sell':
                mode = result.get('weight_mode')
                if (mode not in parameters['dynamic_weight_profiles']
                        or result.get('weights_used') != parameters['dynamic_weight_profiles'][mode]
                        or result.get('base_weighted_score') is None):
                    raise ValueError('full scorer did not complete using the proposed weights')
            score = result.get('combined_score', result.get('total_score'))
            if not isinstance(score, (int, float)) or not math.isfinite(score):
                raise ValueError('full scorer replay produced no finite score')
            scores.append(float(score))
        pool['rows'].append((code, scores, float(realized - costs)))
        latest_outcome = max(latest_outcome, exit_day)
    if len(pools) < MIN_VALIDATION_DAYS:
        raise ValueError('insufficient independent decision sessions')
    if set(manifests) != {pool['report'].isoformat() for pool in pools.values()}:
        raise ValueError('holdout cases do not cover the declared decision pools')
    for pool in pools.values():
        manifest = manifests[pool['report'].isoformat()]
        declared = manifest.get('stock_codes', [])
        if (not manifest.get('source_run_id') or not isinstance(declared, list)
                or len(set(declared)) != len(declared)
                or set(declared) != {row[0] for row in pool['rows']}):
            raise ValueError('holdout cases omit or alter archived full-pool membership')
        if len(pool['rows']) < top_k:
            raise ValueError('decision pool cannot fill the configured selection size')
    daily = []
    trades = [[], []]
    for day, pool in sorted(pools.items()):
        # Deterministic symbol tie-break; no realized return enters selection.
        selections = [sorted(pool['rows'], key=lambda row: (-row[1][i], row[0]))[:top_k]
                      for i in range(2)]
        means = [float(np.mean([row[2] for row in rows])) for rows in selections]
        for series, selected in zip(trades, selections):
            series.extend(row[2] for row in selected)
        daily.append({'entry_date': day.isoformat(), 'baseline_net_return': means[0],
                      'candidate_net_return': means[1], 'delta': means[1] - means[0],
                      'baseline_codes': [row[0] for row in selections[0]],
                      'candidate_codes': [row[0] for row in selections[1]]})
    deltas = np.array([row['delta'] for row in daily])
    # Five-session blocks preserve overlap between neighboring five-day holdings.
    # IID trade-row confidence intervals materially overstate this evidence.
    rng = np.random.default_rng(42)
    draws = []
    for _ in range(2000):
        starts = rng.integers(0, len(deltas), size=math.ceil(len(deltas) / 5))
        indices = np.concatenate([(start + np.arange(5)) % len(deltas) for start in starts])[:len(deltas)]
        draws.append(float(deltas[indices].mean()))
    lower = float(np.quantile(draws, 0.025))
    base_win, candidate_win = [float(np.mean(np.array(values) > 0)) for values in trades]
    base_tail, candidate_tail = [float(np.mean(sorted(values)[:math.ceil(len(values)*.1)]))
                                 for values in trades]
    net = float(np.mean(trades[1]))
    evidence = {
        'method': VALIDATION_METHOD, 'candidate_hash': candidate['candidate_hash'],
        'ruleset_version': RULESET_VERSION, 'validated_at': date.today().isoformat(),
        'validation_start': min(pool['report'] for pool in pools.values()).isoformat(),
        'validation_end': max(pool['report'] for pool in pools.values()).isoformat(),
        'validation_labels_end': latest_outcome.isoformat(), 'sample_count': len(cases),
        'decision_days': len(pools), 'snapshot_coverage': 1.0, 'verified_outcome_coverage': 1.0,
        'verified_execution_coverage': 1.0,
        'top_k': top_k, 'mean_daily_net_return_delta': float(deltas.mean()),
        'baseline_win_rate': base_win, 'candidate_win_rate': candidate_win,
        'candidate_mean_net_return': net, 'baseline_tail_mean': base_tail,
        'candidate_tail_mean': candidate_tail,
        'delta_ci95_lower': lower, 'confidence_method': 'circular_block_bootstrap_5_sessions_2000',
        'dataset_hash': hashlib.sha256(json.dumps(dataset, sort_keys=True, allow_nan=False,
                                                 separators=(',', ':')).encode()).hexdigest(),
        'daily_comparisons': daily,
        'passed': bool(deltas.mean() > 0 and lower > 0 and net > 0
                       and candidate_win > base_win and candidate_tail >= base_tail),
        'limitation': '固定候选单次时间外比较；重复试验同一验证集会使样本外证据失效。',
    }
    if evidence['passed']:
        validate_holdout(candidate, evidence)
    destination = validation_path or candidate_path + '.validation.json'
    write_json_atomic(destination, evidence)
    return {'passed': evidence['passed'], 'validation_path': destination, 'evidence': evidence}
