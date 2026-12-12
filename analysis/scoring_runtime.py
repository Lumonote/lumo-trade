"""Versioned scoring proposals; only explicitly activated holdout evidence is live.

The optimizer's correlations are discovery evidence, not validation.  This module
does not turn a legacy ``dimension_weights`` file into an active configuration.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

from analysis.scoring_rules import RULESET_VERSION

SCHEMA_VERSION = 2
VALIDATION_METHOD = "point_in_time_full_scorer_holdout_v2"
MIN_VALIDATION_SAMPLES = 30
MIN_VALIDATION_DAYS = 10
SCORING_CODE_FILES = (
    'analysis/opportunity_scorer.py', 'analysis/technical_analysis.py',
    'analysis/scoring_rules.py', 'analysis/scoring_replay.py',
    'analysis/scoring_validation.py', 'analysis/scoring_runtime.py',
    'analysis/factor_history.py', 'analysis/advanced_analysis.py',
    'analysis/investor_sentiment.py', 'analysis/event_analyzer.py',
    'analysis/fundamental_data_collector.py', 'analysis/news_sentiment_collector.py',
    'data_store/price_provenance.py', 'data_store/scoring_snapshot_repo.py',
    'data_store/opportunity_repo.py',
)
SCORING_MANIFEST_FILENAME = 'scoring_code_manifest.json'
SCORING_MANIFEST_SCHEMA = 1
SCORING_HASH_ALGORITHM = 'sha256_file_manifest_v1'


def _manifest_code_hash(file_hashes: dict) -> str:
    payload = {'algorithm': SCORING_HASH_ALGORITHM, 'files': file_hashes}
    encoded = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def build_scoring_code_manifest(source_root=None) -> dict:
    """Fingerprint source at build time without distributing plaintext code."""
    root = Path(source_root) if source_root is not None else Path(__file__).resolve().parent.parent
    files = {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
             for name in SCORING_CODE_FILES}
    return {'schema_version': SCORING_MANIFEST_SCHEMA,
            'algorithm': SCORING_HASH_ALGORITHM, 'ruleset_version': RULESET_VERSION,
            'files': files, 'scoring_code_hash': _manifest_code_hash(files)}


def _validated_manifest_hash(manifest) -> str:
    if (not isinstance(manifest, dict)
            or type(manifest.get('schema_version')) is not int
            or manifest['schema_version'] != SCORING_MANIFEST_SCHEMA
            or manifest.get('algorithm') != SCORING_HASH_ALGORITHM
            or manifest.get('ruleset_version') != RULESET_VERSION):
        raise ValueError('Invalid bundled scoring code manifest version')
    files = manifest.get('files')
    if not isinstance(files, dict) or set(files) != set(SCORING_CODE_FILES):
        raise ValueError('Incomplete bundled scoring code manifest')
    if any(not isinstance(value, str) or len(value) != 64
           or any(char not in '0123456789abcdef' for char in value)
           for value in files.values()):
        raise ValueError('Invalid bundled scoring code file digest')
    digest = _manifest_code_hash(files)
    if manifest.get('scoring_code_hash') != digest:
        raise ValueError('Bundled scoring code manifest integrity mismatch')
    return digest


def scoring_code_hash() -> str:
    """Use fresh source hashes in development and build evidence in frozen apps.

    PyInstaller's ``__file__`` names a virtual .py path inside the bundle even
    when the module exists only in PYZ. Never read that path as source. Missing
    or corrupt build evidence must reject validation, not invent a code hash.
    """
    if getattr(sys, 'frozen', False):
        root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent.parent))
        try:
            manifest = json.loads((root / SCORING_MANIFEST_FILENAME).read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise ValueError('Bundled scoring code manifest is missing or unreadable') from exc
        return _validated_manifest_hash(manifest)
    return build_scoring_code_manifest()['scoring_code_hash']


def candidate_hash(config: dict) -> str:
    """Bind validation to all proposal content, excluding activation bookkeeping."""
    payload = {k: v for k, v in config.items()
               if k not in {"candidate_hash", "validation", "activation", "status"}}
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False, allow_nan=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_parameters(config: dict, defaults: dict) -> dict:
    profiles = config.get("dynamic_weight_profiles")
    if not isinstance(profiles, dict) or set(profiles) != set(defaults["dynamic_weight_profiles"]):
        raise ValueError("dynamic_weight_profiles must contain every scoring mode")
    clean = {}
    for mode, reference in defaults["dynamic_weight_profiles"].items():
        weights = profiles[mode]
        if not isinstance(weights, dict) or set(weights) != set(reference):
            raise ValueError(f"incomplete weight dimensions: {mode}")
        if any(isinstance(v, bool) or not isinstance(v, (int, float))
               or not math.isfinite(v) or v < 0 for v in weights.values()):
            raise ValueError(f"invalid weight: {mode}")
        if not math.isclose(sum(weights.values()), 1.0, abs_tol=1e-8):
            raise ValueError(f"weights must sum to one: {mode}")
        clean[mode] = dict(weights)
    thresholds = config.get("rating_thresholds")
    reference = defaults["rating_thresholds"]
    if not isinstance(thresholds, dict) or set(thresholds) != set(reference):
        raise ValueError("incomplete rating_thresholds")
    values = [thresholds[k] for k in reference]
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not math.isfinite(v) or not 0 <= v <= 100 for v in values):
        raise ValueError("invalid rating_thresholds")
    if any(thresholds[a] <= thresholds[b]
           for a, b in zip(("S", "A+", "A", "B"), ("A+", "A", "B", "C"))
           if a in thresholds and b in thresholds):
        raise ValueError("rating_thresholds must descend")
    exclusions = config.get("exclusion_rules")
    if not isinstance(exclusions, dict) or set(exclusions) != set(defaults["exclusion_rules"]):
        raise ValueError("incomplete exclusion_rules")
    if any(isinstance(v, bool) or not isinstance(v, (int, float))
           or not math.isfinite(v) for v in exclusions.values()):
        raise ValueError("invalid exclusion_rules")
    return {"dynamic_weight_profiles": clean, "rating_thresholds": dict(thresholds),
            "exclusion_rules": dict(exclusions)}


def validate_candidate(config: dict, defaults: dict) -> dict:
    if config.get("schema_version") != SCHEMA_VERSION or not config.get("version"):
        raise ValueError("unsupported scoring configuration version")
    if config.get("ruleset_version") != RULESET_VERSION:
        raise ValueError("scoring rules changed; revalidate candidate")
    if config.get("scoring_code_hash") != scoring_code_hash():
        raise ValueError("scoring implementation changed; revalidate candidate")
    if config.get("candidate_hash") != candidate_hash(config):
        raise ValueError("candidate hash mismatch")
    return validate_parameters(config, defaults)


def validate_holdout(config: dict, evidence: dict) -> None:
    if (not isinstance(evidence, dict) or evidence.get("method") != VALIDATION_METHOD
            or evidence.get("candidate_hash") != config["candidate_hash"]
            or evidence.get("ruleset_version") != RULESET_VERSION
            or evidence.get("passed") is not True):
        raise ValueError("missing, failed or mismatched holdout validation")
    sample_count, decision_days = evidence.get('sample_count'), evidence.get('decision_days')
    if (type(sample_count) is not int or sample_count < MIN_VALIDATION_SAMPLES
            or type(decision_days) is not int or decision_days < MIN_VALIDATION_DAYS
            or evidence.get("snapshot_coverage") != 1.0
            or evidence.get("verified_outcome_coverage") != 1.0
            or evidence.get("verified_execution_coverage") != 1.0):
        raise ValueError("insufficient complete point-in-time validation coverage")
    try:
        fit_end = date.fromisoformat(config["training_labels_end"])
        start = date.fromisoformat(evidence["validation_start"])
        end = date.fromisoformat(evidence["validation_end"])
        outcomes_end = date.fromisoformat(evidence["validation_labels_end"])
        validated_at = date.fromisoformat(evidence["validated_at"][:10])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("missing training/validation label maturity dates") from exc
    if not fit_end < start <= end <= outcomes_end <= validated_at <= date.today():
        raise ValueError("holdout overlaps training labels or has immature outcomes")
    delta = evidence.get("mean_daily_net_return_delta")
    lower = evidence.get("delta_ci95_lower")
    if (not isinstance(delta, (int, float)) or not math.isfinite(delta) or delta <= 0
            or not isinstance(lower, (int, float)) or not math.isfinite(lower) or lower <= 0):
        raise ValueError("holdout does not demonstrate a positive improvement")
    metrics = [evidence.get(key) for key in ('baseline_win_rate', 'candidate_win_rate',
               'candidate_mean_net_return', 'baseline_tail_mean', 'candidate_tail_mean')]
    if not all(type(v) in (float, int) and math.isfinite(v) for v in metrics):
        raise ValueError("missing net return, win rate or downside evidence")
    original, improved, net, base_tail, tail = metrics
    if not (0 <= original < improved <= 1 and net > 0 and tail >= base_tail):
        raise ValueError("holdout must improve wins and profitability without worsening downside")
    if not evidence.get("dataset_hash"):
        raise ValueError("holdout dataset fingerprint is required")


def active_parameters(config: dict, defaults: dict) -> dict:
    params = validate_candidate(config, defaults)
    if config.get("status") != "active" or config.get("activation", {}).get("explicit") is not True:
        raise ValueError("candidate was not explicitly activated")
    validate_holdout(config, config.get("validation"))
    return params


def write_json_atomic(path: str, payload: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=target.name + ".", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
