"""Create an immutable return correction bundle; apply only with an explicit --apply-to.

Legacy records and reports are preserved. The published sidecar contains strict
price-basis returns plus separate raw marks and execution/coverage diagnostics.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analysis.recommendation_decisions import select_latest_decisions
from data_store.backtest_recommendation_repo import decision_calendar
from data_store.price_provenance import price_basis_status
from scripts.analyze_installed_opportunities import entry_untradeable, price_path, ts_code


VERSION = 'decision-price-audit-v2'
HORIZONS = (1, 3, 5, 10)


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def _exit_blocked(bar) -> bool:
    previous = bar.get('pre_close')
    locked = (previous is not None and np.isfinite(previous) and
              bar['high'] == bar['low'] and bar['open'] < previous)
    volume = bar.get('vol', bar.get('volume'))
    return bool(locked or volume is None or not np.isfinite(volume) or volume <= 0)


def build_bundle(source: Path, output: Path, as_of: str) -> Path:
    requested_day = datetime.strptime(as_of, '%Y-%m-%d').date()
    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    completed_day = now.date() if now.hour >= 15 else now.date() - timedelta(days=1)
    price_as_of = min(requested_day, completed_day).isoformat()
    source = source.resolve()
    with sqlite3.connect(source.as_uri() + '?mode=ro', uri=True) as conn:
        conn.execute('BEGIN')
        recommendations = pd.read_sql_query('SELECT * FROM backtest_recommendation ORDER BY report_date,item_rank,code', conn)
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        reports = ([r[0] for r in conn.execute('SELECT report_date FROM backtest_report ORDER BY report_date')]
                   if 'backtest_report' in tables else [])
        calendar = decision_calendar(conn)
        raw = pd.read_sql_query('SELECT * FROM market_daily WHERE trade_date<=?', conn,
                                params=(price_as_of.replace('-', ''),)) if 'market_daily' in tables else pd.DataFrame()
        cached = pd.read_sql_query("SELECT * FROM ohlcv WHERE frequency='1d' AND substr(ts,1,10)<=?", conn,
                                   params=(price_as_of,)) if 'ohlcv' in tables else pd.DataFrame()
    recommendations = recommendations[recommendations.report_date <= as_of].copy()
    reports = [day for day in reports if day <= as_of]
    selected = select_latest_decisions(recommendations, calendar, reports)
    normalized_calendar = sorted({str(day).replace('-', '') for day in calendar})
    raw_prices = {(row.ts_code, str(row.trade_date).replace('-', '')): row._asdict()
                  for row in raw.itertuples(index=False)}
    cache_prices = {}
    if not cached.empty:
        cached['day'] = cached.ts.str[:10]
        duplicates = cached.duplicated(['code', 'day'], keep=False)
        for code, group in cached[~duplicates].groupby('code'):
            previous = None
            for row in group.sort_values('ts').itertuples(index=False):
                bar = row._asdict()
                bar['pre_close'] = previous
                previous = row.close
                cache_prices[(ts_code(code), row.day.replace('-', ''))] = bar
    rows = []
    for row in selected.itertuples(index=False):
        entry = row.entry_date.replace('-', '') if isinstance(row.entry_date, str) else None
        for horizon in HORIZONS:
            cached_path, _ = price_path(row.code, entry, horizon, normalized_calendar, as_of,
                                        [('cache', cache_prices)])
            raw_path, _ = price_path(row.code, entry, horizon, normalized_calendar, as_of,
                                     [('market_daily_raw', raw_prices)])
            strict = False
            basis = 'missing_path'
            if cached_path:
                identities = {(bar.get('source'), bar.get('adjustment'), bar.get('batch_id'), bar.get('fetched_at'))
                              for bar in cached_path}
                if len(identities) == 1:
                    provider, adjustment, batch, fetched_at = next(iter(identities))
                    path_frame = pd.DataFrame(cached_path)
                    path_frame.attrs['price_provenance'] = dict(source=provider, adjustment=adjustment,
                                                                batch_id=batch, fetched_at=fetched_at)
                    strict = price_basis_status(path_frame)['verified'] and provider != 'unknown'
                basis = 'verified_' + adjustment if strict else 'unknown_adjustment'
            bars = cached_path if strict else raw_path or cached_path
            if not strict and raw_path:
                basis = 'raw_unadjusted'
            mark = (bars[-1]['close'] / bars[0]['open'] - 1) * 100 if bars else None
            entry_blocked = entry_untradeable(bars) if bars else False
            exit_blocked = _exit_blocked(bars[-1]) if bars else False
            execution = ('missing_path' if not bars else 'entry_untradeable' if entry_blocked else
                         't_plus_one_mark_only' if horizon == 1 else 'exit_unresolved' if exit_blocked else
                         'daily_bar_fill_unverified')
            validated = mark if strict and not entry_blocked else None
            rows.append({'report_date': row.report_date, 'code': row.code, 'entry_date': row.entry_date,
                         'horizon': horizon, 'archived_return': getattr(row, f'return_{horizon}d'),
                         'diagnostic_mark': mark, 'validated_return': validated,
                         'price_basis_status': basis, 'execution_status': execution,
                         'entry_untradeable': entry_blocked, 'exit_unresolved': exit_blocked,
                         'realized_return': None})
    rows = json.loads(pd.DataFrame(rows).to_json(orient='records')) if rows else []
    source_rows = json.loads(recommendations.to_json(orient='records'))
    source_signature = _digest({'recommendations': source_rows, 'completed_report_dates': reports})
    payload = {'version': VERSION, 'source_signature': source_signature, 'as_of': as_of,
               'completed_price_day': price_as_of,
               'rows': rows, 'selection_coverage': selected.attrs.get('decision_coverage', {})}
    audit_id = _digest(payload)
    bundle = output.resolve() / audit_id
    if bundle.exists():
        manifest, _ = _read_bundle(bundle)
        if manifest['audit_id'] != audit_id:
            raise ValueError('Existing bundle identity mismatch')
        return bundle
    bundle.mkdir(parents=True)
    recommendations.to_csv(bundle / 'original_recommendations.csv', index=False)
    frame = pd.DataFrame(rows)
    frame.to_csv(bundle / 'corrected_return_audit.csv', index=False)
    coverage = {
        'selected_recommendations': len(selected), 'horizon_rows': len(rows),
        'strict_price_basis_rows': int(frame.validated_return.notna().sum()) if rows else 0,
        'legacy_or_missing_rows': int(frame.validated_return.isna().sum()) if rows else 0,
        'entry_untradeable_rows': int(frame.entry_untradeable.sum()) if rows else 0,
        'exit_unresolved_rows': int(frame.exit_unresolved.sum()) if rows else 0,
        'verified_realized_trades': 0,
    }
    manifest = {'audit_id': audit_id, 'version': VERSION, 'source': str(source),
                'source_signature': source_signature, 'as_of': as_of,
                'created_at': datetime.now(timezone.utc).isoformat(),
                'selection_coverage': payload['selection_coverage'], 'coverage': coverage,
                'limitations': [
                    'Daily closes are valuation marks, never proof of fills or realized profit.',
                    'Locked exits stay unresolved; missing/delisted paths are not zero-return trades.',
                    'Raw/unknown-adjustment diagnostics are excluded from validated returns.',
                    'Coverage may be selective; archived universes do not reconstruct delisted/unselected securities.',
                ]}
    (bundle / 'payload.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    lines = ['# 历史回测纠偏审计版', '', f'截至 {as_of}；审计编号 {audit_id}', '',
             '每个下一入场日仅保留最后完整报告。报告选择先于收益覆盖检查。', '',
             f'入选推荐 {len(selected)} 条；已验证价格口径的周期估值 {coverage["strict_price_basis_rows"]} 条；'
             f'未知或缺失 {coverage["legacy_or_missing_rows"]} 条。', '',
             '本报告不声称成交收益。停牌、封板、退市与价格缺失均单列；未知复权数据不进入严格统计。', '',
             '| 周期 | 已验证估值样本 | 平均估值变化 | 未验证或缺失 |', '|---|---:|---:|---:|']
    for horizon in HORIZONS:
        sub = frame[frame.horizon == horizon] if rows else frame
        values = sub.validated_return.dropna() if rows else pd.Series(dtype=float)
        average = f'{values.mean():+.4f}%' if len(values) else '不可用'
        lines.append(f'| {horizon}日 | {len(values)} | {average} | {len(sub) - len(values)} |')
    (bundle / 'corrected_report.md').write_text('\n'.join(lines), encoding='utf-8')
    manifest['files_sha256'] = {name: hashlib.sha256((bundle / name).read_bytes()).hexdigest()
                                for name in ('payload.json', 'original_recommendations.csv',
                                             'corrected_return_audit.csv', 'corrected_report.md')}
    (bundle / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False))
    return bundle


def _read_bundle(bundle: Path) -> tuple[dict, dict]:
    manifest = json.loads((bundle / 'manifest.json').read_text())
    for name, digest in manifest['files_sha256'].items():
        if hashlib.sha256((bundle / name).read_bytes()).hexdigest() != digest:
            raise ValueError('Audit bundle content changed: ' + name)
    payload = json.loads((bundle / 'payload.json').read_text())
    if _digest(payload) != manifest['audit_id']:
        raise ValueError('Audit payload identity mismatch')
    if any(manifest[key] != payload[key] for key in ('source_signature', 'as_of', 'version')):
        raise ValueError('Audit manifest differs from signed payload')
    return manifest, payload


def _history_signature(conn, as_of: str) -> str:
    originals = pd.read_sql_query('SELECT * FROM backtest_recommendation WHERE report_date<=? ORDER BY report_date,item_rank,code',
                                  conn, params=(as_of,))
    has_reports = conn.execute("SELECT 1 FROM sqlite_master WHERE name='backtest_report'").fetchone()
    reports = ([r[0] for r in conn.execute('SELECT report_date FROM backtest_report WHERE report_date<=? ORDER BY report_date',
                                          (as_of,))] if has_reports else [])
    return _digest({'recommendations': json.loads(originals.to_json(orient='records')),
                    'completed_report_dates': reports})


def apply_bundle(bundle: Path, target: Path) -> dict:
    manifest, payload = _read_bundle(bundle)
    target = target.resolve()
    if not target.is_file():
        raise ValueError('Apply target must be an existing database copy')
    conn = sqlite3.connect(target, isolation_level=None)
    try:
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE name='backtest_audit_run'").fetchone()
        if exists and conn.execute('SELECT 1 FROM backtest_audit_run WHERE audit_id=?', (manifest['audit_id'],)).fetchone():
            return {'applied': False, 'reason': 'already_applied', 'audit_id': manifest['audit_id']}
        signature = _history_signature(conn, manifest['as_of'])
        if signature != manifest['source_signature']:
            raise ValueError('Target recommendation history differs from audited source; rebuild bundle first')
        backup = target.with_name(target.name + '.' + manifest['audit_id'][:12] + '.before-audit.sqlite')
        if backup.exists():
            raise ValueError('Backup already exists; inspect it before retrying an interrupted apply')
        with sqlite3.connect(backup) as backup_conn:
            conn.backup(backup_conn)
        conn.execute('BEGIN IMMEDIATE')
        if _history_signature(conn, manifest['as_of']) != signature:
            raise ValueError('Target recommendation history changed during backup; rebuild bundle first')
        conn.execute('CREATE TABLE IF NOT EXISTS backtest_audit_run ('
                     'audit_id TEXT PRIMARY KEY,as_of TEXT NOT NULL,applied_at TEXT NOT NULL,manifest_json TEXT NOT NULL)')
        conn.execute('CREATE TABLE IF NOT EXISTS backtest_return_audit ('
                     'audit_id TEXT NOT NULL,report_date TEXT NOT NULL,code TEXT NOT NULL,horizon INTEGER NOT NULL,'
                     'validated_return REAL,diagnostic_mark REAL,price_basis_status TEXT NOT NULL,'
                     'execution_status TEXT NOT NULL,PRIMARY KEY(audit_id,report_date,code,horizon))')
        conn.executemany('INSERT INTO backtest_return_audit VALUES(?,?,?,?,?,?,?,?)', [
            (manifest['audit_id'], row['report_date'], row['code'], row['horizon'], row['validated_return'],
             row['diagnostic_mark'], row['price_basis_status'], row['execution_status']) for row in payload['rows']])
        conn.execute('INSERT INTO backtest_audit_run VALUES(?,?,?,?)',
                     (manifest['audit_id'], manifest['as_of'], datetime.now(timezone.utc).isoformat(), json.dumps(manifest)))
        conn.execute('COMMIT')
        return {'applied': True, 'audit_id': manifest['audit_id'], 'backup': str(backup), 'rows': len(payload['rows'])}
    except Exception:
        if conn.in_transaction:
            conn.execute('ROLLBACK')
        raise
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path)
    parser.add_argument('--as-of')
    parser.add_argument('--output-dir', type=Path, default=Path('results/backtest_corrections'))
    parser.add_argument('--bundle', type=Path)
    parser.add_argument('--apply-to', type=Path)
    args = parser.parse_args()
    bundle = args.bundle
    if bundle is None:
        if args.db is None or args.as_of is None:
            parser.error('provide --db and --as-of, or an existing --bundle')
        bundle = build_bundle(args.db, args.output_dir, args.as_of)
    result = {'bundle': str(bundle)}
    if args.apply_to:
        result.update(apply_bundle(bundle, args.apply_to))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
