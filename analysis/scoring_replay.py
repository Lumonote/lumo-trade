"""Capture external score components and replay the actual scoring method offline.

Snapshots preserve the facts consumed by a run, not reconstructed historical facts.
Context-local state allows simultaneous workers without mutating shared scorers.
"""
from contextvars import ContextVar
from functools import wraps
import inspect
import logging
from datetime import datetime, timezone
import pandas as pd

from data_store.scoring_snapshot_repo import build_snapshot, encode, decode, snapshot_hash

_STATE = ContextVar("opportunity_score_capture", default=None)
logger = logging.getLogger(__name__)
_CONFIG = ("RATING_THRESHOLDS", "DIMENSION_WEIGHTS", "EXCLUSION_RULES", "DYNAMIC_WEIGHT_PROFILES")
_PRICE_COMPONENTS = {
    "_score_liquidity", "_score_quantitative_models", "_score_technical_analysis",
    "_score_momentum", "_score_volume_health", "_check_low_position_start",
}


def _unavailable_snapshot(stock_code, error):
    """A failed audit must not replace a successfully computed live score."""
    snapshot = {
        'schema_version': 1, 'stock_code': str(stock_code),
        'captured_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'inputs': {}, 'components': {}, 'replayable': False,
        'reason': 'audit_capture_failed', 'capture_errors': [type(error).__name__],
        'verification': {
            'inputs_complete': False, 'price_time_valid': False,
            'adjustment_verified': False, 'execution_verified': False,
            'historical_strategy_validated': False,
        },
    }
    snapshot['content_hash'] = snapshot_hash(snapshot)
    return snapshot


def capture_snapshot(stock_code, historical_data, fundamental_data, market_data, global_hot_news):
    try:
        return build_snapshot(stock_code, historical_data, fundamental_data, market_data, global_hot_news)
    except Exception as exc:
        state = _STATE.get()
        if state is not None:
            state.setdefault('capture_errors', []).append('input_snapshot')
        logger.warning('%s 评分输入归档失败，保留实时评分，历史回放不可用: %s', stock_code, exc)
        return _unavailable_snapshot(stock_code, exc)


def validate_snapshot_time(snapshot):
    """Reject future or still-open daily bars in historical score replay."""
    captured = pd.Timestamp(snapshot['captured_at'])
    captured = (captured.tz_localize('UTC') if captured.tzinfo is None
                else captured).tz_convert('Asia/Shanghai')
    history = decode(snapshot.get('inputs', {})).get('historical_data')
    if history is None or history.empty:
        raise ValueError('Historical price inputs are missing')
    column = next((c for c in ('timestamps', 'timestamp', 'date', 'trade_date')
                   if c in history), None)
    if column is None:
        raise ValueError('Historical price timestamps are missing')
    stamps = pd.to_datetime(history[column], errors='coerce')
    if stamps.isna().any():
        raise ValueError('Historical price timestamps are invalid')
    if stamps.dt.tz is None:
        stamps = stamps.dt.tz_localize('Asia/Shanghai')
    else:
        stamps = stamps.dt.tz_convert('Asia/Shanghai')
    if (stamps > captured).any() or (
            (stamps.dt.date == captured.date()).any() and captured.hour < 15):
        raise ValueError('Historical price inputs contain future or incomplete daily bars')


def _component_failed(value):
    detail = value[1] if isinstance(value, (tuple, list)) and len(value) > 1 else value
    return isinstance(detail, dict) and bool(detail.get('error') or detail.get('degraded'))


def replay_component(name, calculate):
    state = _STATE.get()
    if state is None:
        return calculate()
    if state["mode"] == "replay" and name not in state["recompute"]:
        if name not in state["components"]:
            state.setdefault("missing", []).append(name)
            raise ValueError(f"Missing archived scoring component: {name}")
        value = decode(state["components"][name])
        if _component_failed(value):
            state.setdefault('failed', []).append(name)
            raise ValueError(f'Archived scoring component failed: {name}')
        return value
    try:
        value = calculate()
    except Exception:
        state.setdefault('failed', []).append(name)
        raise
    if _component_failed(value):
        state.setdefault('failed', []).append(name)
    try:
        state["components"][name] = encode(value)
    except Exception as exc:
        if state['mode'] == 'replay':
            state.setdefault('failed', []).append(name)
            raise
        state.setdefault('capture_errors', []).append(name)
        logger.warning('评分组件 %s 归档失败，保留已计算结果: %s', name, exc)
    return value


def record_component(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        return replay_component(fn.__name__, lambda: fn(*args, **kwargs))
    return wrapper


def capture_scoring_inputs(fn):
    @wraps(fn)
    def wrapper(self, *args, **kwargs):
        if _STATE.get() is not None:
            return fn(self, *args, **kwargs)
        arguments = inspect.signature(fn).bind(self, *args, **kwargs)
        arguments.apply_defaults()
        inputs = {k: arguments.arguments[k] for k in (
            "historical_data", "fundamental_data", "market_data", "global_hot_news")}
        state = {"mode": "capture", "components": {}, "recompute": set()}
        token = _STATE.set(state)
        try:
            snapshot = capture_snapshot(arguments.arguments["stock_code"], **inputs)
            result = fn(self, *args, **kwargs)
        finally:
            _STATE.reset(token)
        try:
            snapshot = _complete_snapshot(self, result.get('input_snapshot') or snapshot, state, result)
        except Exception as exc:
            logger.warning('%s 评分审计失败，保留已计算分数，历史回放不可用: %s',
                           arguments.arguments['stock_code'], exc)
            snapshot = _unavailable_snapshot(arguments.arguments['stock_code'], exc)
        result['input_snapshot'] = snapshot
        result['input_verification'] = dict(snapshot['verification'])
        return result
    return wrapper


def _complete_snapshot(scorer, snapshot, state, result):
    if snapshot["inputs"].get("historical_data") is None and "_fetch_historical_data" in state["components"]:
        snapshot["inputs"]["historical_data"] = state["components"]["_fetch_historical_data"]
        from data_store.price_provenance import price_basis_status
        snapshot['price_basis'] = price_basis_status(decode(snapshot['inputs']['historical_data']))
    from analysis.scoring_runtime import scoring_code_hash
    snapshot['scoring_code_hash'] = scoring_code_hash()
    snapshot.update(components=state["components"],
                    configuration=encode({k: getattr(scorer, k) for k in _CONFIG}),
                    runtime_metadata=encode(getattr(scorer, 'runtime_config_metadata', {})),
                    advanced_enabled=getattr(scorer, "advanced_analyzer", None) is not None,
                    outputs=encode({k: result.get(k) for k in (
                        "total_score", "rating", "combined_score", "combined_rating", "weights_used", "weight_mode")}),
                    scope="archived_input_score_replay")
    required = {"_score_fundamental", "_score_liquidity", "_score_quantitative_models"}
    if result.get("skip_reason") != "quant_buy_lt_sell":
        required.update({"_score_technical_analysis", "_score_momentum", "_score_volume_health",
                         "_score_sector_sentiment", "_score_events", "_score_dragon_tiger",
                         "_check_low_position_start", "live_extra_factors"})
    if snapshot["advanced_enabled"] and result.get("skip_reason") != "quant_buy_lt_sell":
        required.add("advanced_analysis")
    missing = sorted(required - state["components"].keys())
    failed = sorted(set(state.get('failed', [])))
    capture_errors = sorted(set(state.get('capture_errors', []) + snapshot.get('capture_errors', [])))
    if result.get('error') or result.get('degraded'):
        failed.append('comprehensive_score')
    try:
        validate_snapshot_time(snapshot)
        time_valid = True
    except (ValueError, TypeError, KeyError, AttributeError):
        time_valid = False
    complete = not missing and not failed and not capture_errors and time_valid
    snapshot.update(replayable=complete, reason="captured" if complete else "incomplete_inputs",
                    missing_components=missing, failed_components=failed, capture_errors=capture_errors)
    snapshot['verification'] = {
        'inputs_complete': not missing and not failed and not capture_errors,
        'price_time_valid': time_valid,
        'adjustment_verified': snapshot.get('price_basis', {}).get('verified') is True,
        'execution_verified': False,
        'historical_strategy_validated': False,
    }
    snapshot["content_hash"] = snapshot_hash(snapshot)
    return snapshot


def replay_snapshot(snapshot, *, scorer=None, recompute_price_factors=False):
    from analysis.opportunity_scorer import OpportunityScorer
    if snapshot.get("schema_version") != 1 or not snapshot.get("replayable"):
        raise ValueError("A complete versioned scoring input snapshot is required")
    if snapshot.get("content_hash") != snapshot_hash(snapshot):
        raise ValueError("Score snapshot integrity mismatch")
    validate_snapshot_time(snapshot)
    if scorer is None:
        scorer = OpportunityScorer.__new__(OpportunityScorer)
        for key, value in decode(snapshot["configuration"]).items():
            setattr(scorer, key, value)
        scorer._data_fetcher = None
        scorer.runtime_config_metadata = decode(snapshot.get('runtime_metadata') or {})
    scorer.advanced_analyzer = object() if snapshot.get("advanced_enabled") else None
    state = {"mode": "replay", "components": dict(snapshot["components"]),
             "recompute": _PRICE_COMPONENTS if recompute_price_factors else set()}
    token = _STATE.set(state)
    try:
        inputs = decode(snapshot["inputs"])
        if inputs.get("fundamental_data") is None:
            inputs["fundamental_data"] = {}
        result = scorer.calculate_comprehensive_score(snapshot["stock_code"], **inputs)
    finally:
        _STATE.reset(token)
    if state.get("missing"):
        raise ValueError(f"Missing archived scoring components: {state['missing']}")
    if state.get('failed') or result.get('error') or result.get('degraded'):
        raise ValueError(f"Scoring replay failed: {state.get('failed', [])}")
    result.pop("input_snapshot", None)
    return result
