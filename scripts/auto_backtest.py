#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动回测模块 v8.0
==================
在每日投资机会挖掘完成后自动运行回测验证，
追踪历史推荐的实际收益表现。

功能:
1. 记录每次推荐的股票信息
2. 自动获取推荐股票的后续收益（1d/3d/5d/10d）
3. 生成回测统计报告
4. 与历史回测基线对比，监控算法退化

使用方式:
  python scripts/auto_backtest.py                    # 回测所有历史推荐
  python scripts/auto_backtest.py --days 7            # 回测最近7天的推荐
  python scripts/auto_backtest.py --report-only        # 仅生成报告（不更新收益数据）
"""

import os
import sys
import json
import logging
import math
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from zoneinfo import ZoneInfo

project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, project_root)

logger = logging.getLogger(__name__)

# 回测数据存储路径
# 统一走 webui.services.paths(KRONOS_RESULTS_DIR / user 目录),与机会报告同根目录:
# 否则 CLI 写仓库 results/、打包 App 写自己冻结目录,优化器各自训练、配置各自漂移,
# 导致桌面端与 quick_start 对同一只票打出不同分。导入失败时回退仓库相对路径。


def _resolve_backtest_dir() -> str:
    try:
        from webui.services.paths import results_dir
        base = os.path.join(str(results_dir()), 'backtest')
    except Exception:
        return os.path.join(project_root, 'results', 'backtest')
    return base


def _resolve_scoring_config() -> str:
    try:
        from webui.services.paths import scoring_config_path
        return str(scoring_config_path())
    except Exception:
        return os.environ.get(
            'KRONOS_SCORING_CONFIG',
            os.path.join(project_root, 'config', 'scoring_runtime_config.json'))


BACKTEST_DIR = _resolve_backtest_dir()
BACKTEST_REPORT_DIR = os.path.join(BACKTEST_DIR, 'reports')
SCORING_RUNTIME_CONFIG = _resolve_scoring_config()


def _btr_repo():
    """回测推荐记录仓库(SQLite backtest_recommendation 表)。

    2026-07-09「全部走 SQLite」:recommendations 不再落 CSV;表空时自动从
    存量 CSV 一次性种子导入(幂等),之后 CSV 只是历史存档。
    """
    from data_store import backtest_recommendation_repo as btr
    btr.seed_from_legacy_csv_if_empty()
    return btr

# 回测基线（v8.0算法优化 - 去重后Top10 + 置信度分级，score>=78阈值）
BASELINE = {
    'version': 'v8.0',
    'avg_5d': 4.48,     # score>=78的5日平均收益（去重后）
    'wr_5d': 66.7,      # score>=78的5日胜率（去重后）
    'avg_10d': 0,        # 待回测确认
    'pf_5d': 4.82,      # score>=78的盈亏比（去重后）
    'bull_rate': 35.9,
}


def ensure_dirs():
    """确保回测目录存在"""
    os.makedirs(BACKTEST_DIR, exist_ok=True)
    os.makedirs(BACKTEST_REPORT_DIR, exist_ok=True)


def _normalize_stock_code(code_value) -> str:
    text = str(code_value).strip()
    if not text:
        return ''
    if text.endswith('.0'):
        text = text[:-2]
    if '.' in text:
        text = text.split('.')[0]
    return text.zfill(6)


def _to_baostock_code(code: str) -> str:
    """将 6 位股票代码映射为 baostock 市场代码。"""
    normalized = _normalize_stock_code(code)
    if not normalized:
        return ''

    if normalized.startswith(('5', '6', '9')):
        return f'sh.{normalized}'
    if normalized.startswith(('0', '1', '2', '3')):
        return f'sz.{normalized}'
    return ''


def _collapse_to_daily(daily_df: "pd.DataFrame") -> "pd.DataFrame":
    """Collapse rows to one bar per calendar day (open=first, high=max,
    low=min, close=last), sorted ascending.

    Robust against the handful of codes whose intraday 5-minute bars were
    mis-labelled '1d' in the store: any intraday rows for a day are folded into
    that day's OHLC instead of being treated as separate "days".
    """
    cols = ['date', 'open', 'high', 'low', 'close']
    if daily_df is None or len(daily_df) == 0 or 'timestamps' not in daily_df.columns:
        return pd.DataFrame(columns=cols)
    d = daily_df.copy()
    d['_dt'] = pd.to_datetime(d['timestamps'], errors='coerce')
    d = d.dropna(subset=['_dt']).sort_values('_dt')
    if d.empty:
        return pd.DataFrame(columns=cols)
    d['date'] = d['_dt'].dt.normalize()
    agg = d.groupby('date').agg(
        open=('open', 'first'), high=('high', 'max'),
        low=('low', 'min'), close=('close', 'last'),
    ).reset_index()
    return agg


def compute_forward_returns(daily_df: "pd.DataFrame", report_date,
                            horizons=(1, 3, 5, 10)) -> Dict:
    """Forward returns for one recommendation, next-open-buy methodology.

    Buy at the OPEN of the first trading day strictly *after* ``report_date``;
    value at the CLOSE of the N-th trading day (1-indexed from the buy day).
    The 1-day value is a mark-to-market return, not an executable A-share
    same-day round trip (new purchases cannot be sold under T+1).

    Args:
        daily_df: OHLCV with a 'timestamps' column plus 'open'/'close'
            (need not be sorted or deduplicated).
        report_date: recommendation date (anything ``pd.to_datetime`` parses).
        horizons: trading-day holding periods to compute.

    Returns:
        ``{'buy_price': float, 'return_{N}d': pct, ...}``. A horizon with too
        few forward bars is omitted; ``{}`` if no bar exists after report_date.
    """
    daily = _collapse_to_daily(daily_df)
    if daily.empty:
        return {}
    rd = pd.to_datetime(report_date, errors='coerce')
    if pd.isna(rd):
        return {}
    fwd = daily[daily['date'] > rd.normalize()].reset_index(drop=True)
    if fwd.empty:
        return {}
    try:
        buy = float(fwd.loc[0, 'open'])
    except (TypeError, ValueError):
        return {}
    if not math.isfinite(buy) or buy <= 0:
        return {}
    out: Dict = {'buy_price': buy}
    for n in horizons:
        if len(fwd) >= n:
            try:
                sell = float(fwd.loc[n - 1, 'close'])
            except (TypeError, ValueError):
                continue
            if math.isfinite(sell) and sell > 0:
                out[f'return_{n}d'] = (sell / buy - 1.0) * 100.0
    return out


def _completed_daily_bars(series: "pd.DataFrame", now: datetime) -> "pd.DataFrame":
    """Exclude unfinished Shanghai trading dates and future cached bars."""
    if series is None or series.empty or 'timestamps' not in series.columns:
        return pd.DataFrame()
    dates = pd.to_datetime(series['timestamps'], errors='coerce').dt.normalize()
    today = pd.Timestamp(now.date())
    complete = dates <= today if (now.hour, now.minute) >= (15, 0) else dates < today
    return series.loc[complete].copy()


def save_recommendations(passed_stocks: List[Dict], report_date: str = None):
    """
    保存当日推荐股票到回测记录

    Args:
        passed_stocks: 通过筛选的股票列表（来自run_opportunity_discovery）
        report_date: 报告日期，默认今天
    """
    ensure_dirs()

    if not report_date:
        report_date = datetime.now().strftime('%Y-%m-%d')

    records = []
    for i, stock in enumerate(passed_stocks):
        scoring = stock.get('scoring_result', {})
        details = scoring.get('details', {})
        scores = scoring.get('scores', {})
        price_changes = details.get('price_changes', {})
        momentum = details.get('momentum', {})
        quant = details.get('quantitative', {})

        record = {
            'report_date': report_date,
            'rank': i + 1,
            'code': stock.get('stock_code') or stock.get('code', ''),
            'name': stock.get('name') or stock.get('stock_name', ''),
            'score': stock.get('final_score', scoring.get('combined_score', scoring.get('total_score', 0))),
            'chase_risk': momentum.get('chase_risk_score', 0),
            'buy_signals': quant.get('buy_count', 0),
            'sell_signals': quant.get('sell_count', 0),
            'rsi': details.get('technical', {}).get('RSI', 0),
            'day_change': price_changes.get('change_1d', 0),
            'change_3d': price_changes.get('change_3d', 0),
            'change_5d': price_changes.get('change_5d', 0),
            'sector_score': scores.get('sector', 0),
            'quant_score': scores.get('quantitative', 0),
            'tech_score': scores.get('technical', 0),
            'momentum_pattern': json.dumps(scoring.get('momentum_pattern', []), ensure_ascii=False),
            'buy_price': 0,  # 待填充
            'return_1d': None,
            'return_3d': None,
            'return_5d': None,
            'return_10d': None,
        }
        records.append(record)

    if not records:
        _btr_repo().replace_day(report_date, [])
        logger.info("没有推荐股票需要记录")
        return

    saved = _btr_repo().replace_day(report_date, records)
    logger.info(f"已保存 {saved} 条推荐记录到 SQLite(backtest_recommendation, {report_date})")


def update_returns(days_back: int = 30, recompute_all: bool = False,
                   throttle: float = 0.15) -> Dict:
    """更新历史推荐的实际收益（次日开盘买入、第 N 日收盘卖出）。

    价源走 sqlite-native 取数层（``data_store.ohlcv_fetch``：东方财富免费源为主、
    Tushare 为补充），**不再依赖 baostock**。每只票拉取一段一致的前复权日线，
    用 :func:`compute_forward_returns` 计算 1/3/5/10 日收益。

    Args:
        days_back: 仅处理 report_date 在最近这么多天内的记录（0/None=不限）。
            非 recompute_all 时还会跳过已填好 return_5d 的行以提速。
        recompute_all: 重算全部已结算行（覆盖旧值）。收益是从日线可复算的
            派生值,SQLite 化后不再做落盘前备份。
        throttle: 每只票取数之间的休眠秒数（礼貌限速）。

    Returns:
        ``{'updated': n, 'rows': total, 'targets': m, 'reason': str}``
    """
    repo = _btr_repo()
    df = repo.load_df()
    if df.empty:
        logger.warning("没有历史推荐记录")
        return {'updated': 0, 'rows': 0, 'targets': 0, 'reason': 'no_recommendations'}
    for col in ('buy_price', 'return_1d', 'return_3d', 'return_5d', 'return_10d'):
        if col not in df.columns:
            df[col] = np.nan

    now = datetime.now(ZoneInfo('Asia/Shanghai'))
    report_dt = pd.to_datetime(df['report_date'], errors='coerce')
    settled = report_dt < pd.Timestamp(now.date())
    if recompute_all:
        mask = settled
    else:
        # 增量：任一收益档位仍缺就纳入，使窗口逐步走完时 1d→3d→5d→10d 渐进补全，
        # 而不是只看 return_5d（旧逻辑会漏掉「5d 已填、10d 待补」的行）。
        incomplete = (df['return_1d'].isna() | df['return_3d'].isna()
                      | df['return_5d'].isna() | df['return_10d'].isna())
        mask = settled & incomplete
        if days_back:
            mask = mask & (report_dt >= pd.Timestamp((now - timedelta(days=days_back)).date()))

    target_idx = list(df.index[mask.fillna(False)])
    if not target_idx:
        logger.info("没有需要更新收益的记录")
        return {'updated': 0, 'rows': len(df), 'targets': 0, 'reason': 'nothing_to_update'}

    logger.info(f"需要计算收益的记录: {len(target_idx)} 条"
                f"（口径: 次日开盘买入；recompute_all={recompute_all}）")

    from data_store import ohlcv_fetch

    # 按 code 分组：每只票只拉一次覆盖其所有报告日的宽窗口日线
    by_code: Dict[str, list] = {}
    for idx in target_idx:
        by_code.setdefault(_normalize_stock_code(df.at[idx, 'code']), []).append(idx)

    updated = 0
    no_data_codes = 0
    return_updates = []
    for code, idxs in by_code.items():
        rds = report_dt.loc[idxs].dropna()
        if rds.empty:
            continue
        beg = (rds.min() - timedelta(days=5)).strftime('%Y%m%d')
        end = (rds.max() + timedelta(days=30)).strftime('%Y%m%d')  # ~30 日历日 ≈ ≥10 交易日
        try:
            series = ohlcv_fetch.ensure_daily(code, beg, end, throttle=throttle)
        except Exception as e:
            logger.warning(f"取数失败 {code}: {e}")
            continue
        if series is None or series.empty:
            no_data_codes += 1
            continue
        series = _completed_daily_bars(series, now)
        for idx in idxs:
            rd = report_dt.loc[idx]
            if pd.isna(rd):
                continue
            res = compute_forward_returns(series, rd.strftime('%Y-%m-%d'))
            # A freshly fetched series defines every horizon together. Keeping
            # old horizons while changing the buy price mixes different bases.
            record = {'report_date': df.at[idx, 'report_date'], 'code': code,
                      'buy_price': round(res['buy_price'], 4) if res else None}
            for n in (1, 3, 5, 10):
                key = f'return_{n}d'
                record[key] = round(res[key], 4) if key in res else None
            return_updates.append(record)
            if any(record[f'return_{n}d'] is not None for n in (1, 3, 5, 10)):
                updated += 1

    repo.update_return_rows(return_updates)
    logger.info(f"已更新 {updated}/{len(target_idx)} 条记录的收益"
                f"（{len(by_code)} 只票，其中 {no_data_codes} 只无数据；源: Eastmoney/Tushare）")
    return {'updated': updated, 'rows': len(df), 'targets': len(target_idx), 'reason': 'ok'}



def generate_backtest_report(days_back: int = None) -> str:
    """
    生成回测报告

    Args:
        days_back: 回溯天数，None表示全部

    Returns:
        报告文件路径
    """
    ensure_dirs()

    df = _btr_repo().load_decisions_df()
    if df.empty:
        logger.warning("没有历史推荐记录")
        return ""

    if days_back:
        cutoff = (datetime.now() - timedelta(days=days_back)).strftime('%Y-%m-%d')
        df = df[df['report_date'] >= cutoff]

    if len(df) == 0:
        logger.warning("没有符合条件的回测数据")
        return ""

    score_threshold = 80

    # Each horizon has its own mature population. Do not require a 5-day
    # observation before reporting already available 1/3-day observations.
    periods = [('return_1d', '1日'), ('return_3d', '3日'),
               ('return_5d', '5日'), ('return_10d', '10日')]
    for period, _label in periods:
        df[period] = pd.to_numeric(df[period], errors='coerce').replace([np.inf, -np.inf], np.nan)
    score_series = pd.to_numeric(df.get('score'), errors='coerce')
    core_all = df[score_series >= score_threshold].copy()
    any_return = df[[period for period, _label in periods]].notna().any(axis=1)
    core_any_return = core_all[[period for period, _label in periods]].notna().any(axis=1)
    df_with_returns = df[df['return_5d'].notna()].copy()
    df_core = core_all[core_all['return_5d'].notna()].copy()

    lines = []
    lines.append(f"# v7.0 自动回测报告")
    lines.append(f"")
    lines.append(f"**生成时间**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"**数据范围**: {df['report_date'].min()} ~ {df['report_date'].max()}")
    lines.append(f"**总推荐数**: {len(df)} 条")
    lines.append(f"**已有收益数据**: {int(any_return.sum())} 条（至少一个周期）")
    strict_audit = ('return_audit_status' in df and df.return_audit_status.ne('legacy_unverified').any())
    lines.append('**价格口径**: ' + ('已发布审计版，仅统计已验证复权口径的周期估值' if strict_audit else
                                  '历史存档，复权来源尚未验证'))
    lines.append('**结果含义**: 日线开盘到周期收盘的估值变化，不证明实际成交或已实现收益。'
                 '缺失路径保留缺失；停牌、封板退出不视为已成交。下一入场日相同的报告只保留最后完整报告。')
    lines.append(f"**核心统计样本**: {int(core_any_return.sum())} 条（评分 >= {score_threshold}，至少一个周期）")
    lines.append('**各周期有效核心样本**: ' + '，'.join(
        f'{label}={int(core_all[period].notna().sum())}条' for period, label in periods))
    lines.append(f"")

    if not any_return.any():
        lines.append("暂无收益数据（推荐后需等待交易日获取后续价格）")
    elif not core_any_return.any():
        lines.append(f"暂无评分 >= {score_threshold} 的有效收益样本")
    else:
        # 核心统计
        lines.append(f"## 一、核心指标（仅统计评分 >= {score_threshold}）")
        lines.append("")
        lines.append("| 指标 | 周期估值 | v5.5存档基线（未验证） | 差异 |")
        lines.append("|------|------|----------|------|")

        for period, label in periods:
            valid = core_all[period].dropna()
            if len(valid) > 0:
                avg = valid.mean()
                wr = (valid > 0).mean() * 100
                baseline_avg = BASELINE.get(f'avg_{period.split("_")[1]}', 0)
                baseline_wr = BASELINE.get(f'wr_{period.split("_")[1]}', 0)
                diff_avg = avg - baseline_avg if baseline_avg else 0
                diff_wr = wr - baseline_wr if baseline_wr else 0

                lines.append(f"| {label}收益 | {avg:+.2f}% | {baseline_avg:+.2f}% | {diff_avg:+.2f}% |")
                lines.append(f"| {label}胜率 | {wr:.1f}% | {baseline_wr:.1f}% | {diff_wr:+.1f}% |")

        # 盈亏比
        valid_5d = df_core['return_5d'].dropna()
        if len(valid_5d) > 0:
            wins = valid_5d[valid_5d > 0]
            losses = valid_5d[valid_5d < 0]
            if len(losses) > 0 and losses.sum() != 0:
                pf = abs(wins.sum() / losses.sum())
            else:
                pf = float('inf')
            pf_str = f"{pf:.2f}" if pf != float('inf') else "INF"
            lines.append(f"| 5日盈亏比 | {pf_str} | {BASELINE['pf_5d']:.2f} | - |")

        # 牛股率
        df_with_returns['is_bull'] = (df_with_returns['return_5d'] > 10) | (df_with_returns['return_10d'].fillna(0) > 15)
        df_core['is_bull'] = (df_core['return_5d'] > 10) | (df_core['return_10d'].fillna(0) > 15)
        # A 10-day outcome is not a failure while it is still unknown.
        bull_complete = df_core[df_core['return_10d'].notna()]
        if not bull_complete.empty:
            bull_rate = bull_complete['is_bull'].mean() * 100
            lines.append(f"| 牛股率 | {bull_rate:.1f}% | {BASELINE['bull_rate']:.1f}% | {bull_rate - BASELINE['bull_rate']:+.1f}% |")

        lines.append("")

        # 月度分解
        lines.append("## 二、月度表现")
        lines.append("")
        lines.append("| 月份 | 推荐数 | 有收益 | 5日收益 | 5日胜率 | 牛股数 |")
        lines.append("|------|--------|--------|---------|---------|--------|")

        df_with_returns['month'] = pd.to_datetime(df_with_returns['report_date']).dt.strftime('%Y-%m')
        for month in sorted(df_with_returns['month'].unique()):
            m = df_with_returns[df_with_returns['month'] == month]
            m_all = df[pd.to_datetime(df['report_date']).dt.strftime('%Y-%m') == month]
            valid = m['return_5d'].dropna()
            if len(valid) > 0:
                lines.append(f"| {month} | {len(m_all)} | {len(valid)} | "
                           f"{valid.mean():+.2f}% | {(valid > 0).mean() * 100:.1f}% | "
                           f"{m['is_bull'].sum()} |")

        lines.append("")

        # 动量模式效果
        lines.append("## 三、动量识别效果")
        lines.append("")
        has_momentum = df_with_returns[df_with_returns['momentum_pattern'].notna() &
                                        (df_with_returns['momentum_pattern'] != '[]')]
        no_momentum = df_with_returns[df_with_returns['momentum_pattern'].isna() |
                                       (df_with_returns['momentum_pattern'] == '[]')]

        if len(has_momentum) > 0:
            m_valid = has_momentum['return_5d'].dropna()
            lines.append(f"- 有动量标记: {len(has_momentum)} 条, "
                        f"5d={m_valid.mean():+.2f}%, wr={(m_valid > 0).mean() * 100:.1f}%")
        if len(no_momentum) > 0:
            n_valid = no_momentum['return_5d'].dropna()
            lines.append(f"- 无动量标记: {len(no_momentum)} 条, "
                        f"5d={n_valid.mean():+.2f}%, wr={(n_valid > 0).mean() * 100:.1f}%")

        lines.append("")

        # 评分区间表现
        lines.append("## 四、评分区间表现")
        lines.append("")
        lines.append("| 评分区间 | 数量 | 5日收益 | 5日胜率 |")
        lines.append("|----------|------|---------|---------|")

        for low, high, label in [(80, 100, '优秀(80+)'), (70, 80, '良好(70-80)'),
                                  (60, 70, '一般(60-70)'), (0, 60, '较差(<60)')]:
            sub = df_with_returns[(df_with_returns['score'] >= low) & (df_with_returns['score'] < high)]
            valid = sub['return_5d'].dropna()
            if len(valid) > 0:
                lines.append(f"| {label} | {len(valid)} | {valid.mean():+.2f}% | "
                           f"{(valid > 0).mean() * 100:.1f}% |")

        # 算法退化警告
        lines.append("")
        lines.append("## 五、算法健康度")
        lines.append("")

        if len(valid_5d) >= 10:
            current_wr = (valid_5d > 0).mean() * 100
            current_avg = valid_5d.mean()

            health_status = "正常"
            if current_wr < BASELINE['wr_5d'] - 10:
                health_status = "**警告: 胜率显著下降**"
            elif current_wr < BASELINE['wr_5d'] - 5:
                health_status = "注意: 胜率有所下降"
            if current_avg < 0:
                health_status = "**警告: 平均收益为负**"

            lines.append(f"- 健康状态: {health_status}")
            lines.append(f"- 统计口径: 仅评分 >= {score_threshold} 样本")
            lines.append(f"- 5日胜率: {current_wr:.1f}% (基线{BASELINE['wr_5d']:.1f}%)")
            lines.append(f"- 5日收益: {current_avg:+.2f}% (基线{BASELINE['avg_5d']:+.2f}%)")

            # 最近5天趋势
            recent = df_core.sort_values('report_date').tail(20)
            recent_valid = recent['return_5d'].dropna()
            if len(recent_valid) >= 5:
                recent_wr = (recent_valid > 0).mean() * 100
                lines.append(f"- 最近20条胜率: {recent_wr:.1f}%")
        else:
            lines.append(f"- 数据量不足(仅{len(valid_5d)}条评分 >= {score_threshold} 样本)，暂无法评估")

    # 保存报告
    report_name = f"backtest_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.md"
    report_path = os.path.join(BACKTEST_REPORT_DIR, report_name)

    with open(report_path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))

    logger.info(f"回测报告已生成: {report_path}")

    # 输出关键指标到控制台
    if len(df_core) > 0:
        valid_5d = df_core['return_5d'].dropna()
        if len(valid_5d) > 0:
            print(f"\n{'='*50}")
            print(f"  v7.0 自动回测结果")
            print(f"{'='*50}")
            print(f"  推荐总数: {len(df)}")
            print(f"  核心统计样本(>=80分): {len(valid_5d)}")
            print(f"  5日平均收益: {valid_5d.mean():+.2f}% (基线: {BASELINE['avg_5d']:+.2f}%)")
            print(f"  5日胜率: {(valid_5d > 0).mean()*100:.1f}% (基线: {BASELINE['wr_5d']:.1f}%)")
            valid_10d = core_all['return_10d'].dropna()
            if len(valid_10d) > 0:
                print(f"  10日平均收益: {valid_10d.mean():+.2f}% (基线: {BASELINE['avg_10d']:+.2f}%)")
            print(f"{'='*50}")

    return report_path


def optimize_scoring_config(days_back: int = 120, min_samples: int = 30,
                            recent_days: int = 45, min_recent: int = 12,
                            max_staleness_days: int = 30, max_drift: float = 0.06) -> Dict:
    """从已验证收益生成候选；相关性探索不会覆盖或自动激活运行时配置。

    独立的时间外完整评分重放通过后，才可显式调用 activate_scoring_candidate。
    """
    ensure_dirs()
    result = {
        'applied': False,
        'samples': 0,
        'changes': [],
        'config_path': SCORING_RUNTIME_CONFIG,
    }

    raw = _btr_repo().load_decisions_df()
    if raw.empty:
        result['reason'] = 'no_recommendations'
        return result
    if 'return_5d' not in raw.columns:
        result['reason'] = 'missing_return_column'
        return result

    report_dt = pd.to_datetime(raw['report_date'], errors='coerce')
    win_mask = (report_dt >= (datetime.now() - timedelta(days=days_back))) & raw['return_5d'].notna()
    df = raw[win_mask.fillna(False)].copy()
    df_dt = pd.to_datetime(df['report_date'], errors='coerce')
    result['samples'] = len(df)

    # ---- 1) 陈旧/不足数据熔断 ----
    if len(df) < min_samples:
        result['reason'] = 'insufficient_samples'
        return result
    recent_n = int((df_dt >= (datetime.now() - timedelta(days=recent_days))).sum())
    newest = df_dt.max()
    staleness = (datetime.now() - newest).days if pd.notna(newest) else 9999
    result['recent_samples'] = recent_n
    result['newest_return_age_days'] = int(staleness)
    if recent_n < min_recent or staleness > max_staleness_days:
        result['reason'] = (f'stale_or_insufficient_recent_returns'
                            f'(recent={recent_n}<{min_recent} or newest_age={staleness}>{max_staleness_days})')
        logger.warning("跳过自动优化（数据陈旧/不足）: %s", result['reason'])
        return result

    if 'return_5d_verified' not in df or not df['return_5d_verified'].eq(True).all():
        result['reason'] = 'unverified_training_returns'
        return result
    label_dates = pd.to_datetime(df.get('return_5d_exit_date'), errors='coerce')
    if (label_dates is None or label_dates.isna().any()
            or (label_dates <= df_dt).any()
            or (label_dates > pd.Timestamp.now()).any()):
        result['reason'] = 'missing_or_immature_training_labels'
        return result

    # ---- 2) 多因子相关性 + 覆盖率日志 ----
    corrs: Dict[str, float] = {}
    for col in ['score', 'quant_score', 'chase_risk', 'rsi', 'sell_signals',
                'buy_signals', 'sector_score', 'tech_score', 'change_5d']:
        if col in df.columns:
            pair = df[[col, 'return_5d']].apply(pd.to_numeric, errors='coerce').dropna()
            if len(pair) >= 12 and pair[col].std() > 0:
                correlation = float(pair[col].corr(pair['return_5d']))
                if math.isfinite(correlation):
                    corrs[col] = correlation
    result['factor_corr_5d'] = {k: round(v, 4) for k, v in corrs.items()}
    logger.info("优化器覆盖率: 窗口样本=%d 近%d天=%d 最新距今=%dd | 因子相关性=%s",
                len(df), recent_days, recent_n, staleness, result['factor_corr_5d'])

    from analysis.opportunity_scorer import OpportunityScorer

    from analysis.scoring_runtime import SCHEMA_VERSION, candidate_hash, scoring_code_hash, write_json_atomic
    from analysis.scoring_rules import RULESET_VERSION
    import uuid

    # Match the actual live scorer, including an already validated configuration.
    scorer = OpportunityScorer.__new__(OpportunityScorer)
    scorer.RATING_THRESHOLDS = dict(OpportunityScorer.RATING_THRESHOLDS)
    scorer.DIMENSION_WEIGHTS = dict(OpportunityScorer.DIMENSION_WEIGHTS)
    scorer.EXCLUSION_RULES = dict(OpportunityScorer.EXCLUSION_RULES)
    scorer._load_runtime_config()
    baseline = scorer.scoring_parameters()
    base_weights = dict(baseline['dynamic_weight_profiles']['base'])
    base_thresholds = dict(baseline['rating_thresholds'])
    base_exclusion = dict(baseline['exclusion_rules'])

    optimized_weights = dict(base_weights)
    optimized_thresholds = dict(base_thresholds)
    optimized_exclusion = dict(base_exclusion)
    signals = []

    score_corr = corrs.get('score', 0.0)

    # ---- 3) 相关性缩放的有界权重调整 ----
    def _step(corr: float) -> float:
        return max(0.0, min(max_drift, abs(corr) * 0.35))

    # csv 因子 -> 它所对应的评分维度
    factor_dims = {
        'quant_score': 'quantitative',
        'tech_score': 'technical',
        'sector_score': 'sector',
    }
    # chase_risk is a risk subfactor, not the position_timing dimension score.
    # Its raw correlation cannot determine that dimension's weight direction.
    for factor, dim in factor_dims.items():
        c = corrs.get(factor)
        if c is None or dim not in optimized_weights:
            continue
        step = _step(c)
        if step < 0.005:
            continue
        if c < 0:  # 与收益负相关 -> 降权，转移到位置/时机维度
            optimized_weights[dim] = max(0.0, optimized_weights[dim] - step)
            optimized_weights['position_timing'] = optimized_weights.get('position_timing', 0) + step
            signals.append(f'{factor}_neg_corr')
        elif c > 0.05:  # 确有正贡献 -> 轻微提权
            optimized_weights[dim] = optimized_weights[dim] + step * 0.5
            signals.append(f'{factor}_pos_corr')

    # 量化分饱和：>=95 桶若显著弱于中段桶，额外降 quantitative 权重
    if 'quant_score' in df.columns:
        qs = pd.to_numeric(df['quant_score'], errors='coerce')
        hi = df.loc[qs >= 95, 'return_5d'].dropna()
        mid = df.loc[(qs >= 50) & (qs < 90), 'return_5d'].dropna()
        if len(hi) >= 8 and len(mid) >= 8 and float(mid.mean() - hi.mean()) > 0.8:
            optimized_weights['quantitative'] = max(0.0, optimized_weights.get('quantitative', 0) - 0.03)
            optimized_weights['position_timing'] = optimized_weights.get('position_timing', 0) + 0.03
            signals.append('quant_saturation')

    # 评级拥挤：高分段不及中分段 -> 抬高 S / A+ 阈值
    if 'score' in df.columns:
        hs = pd.to_numeric(df['score'], errors='coerce')
        high_score = df.loc[hs >= 85, 'return_5d'].dropna()
        mid_score = df.loc[(hs >= 70) & (hs < 85), 'return_5d'].dropna()
        if len(high_score) >= 6 and len(mid_score) >= 10:
            if float(mid_score.mean() - high_score.mean()) > 0.8:
                optimized_thresholds['S'] = min(95, optimized_thresholds.get('S', 85) + 2)
                optimized_thresholds['A+'] = min(92, optimized_thresholds.get('A+', 82) + 1)
                signals.append('high_score_crowded')

    # 追高有效性 / RSI 超买（保留，作一票否决收紧）
    if 'chase_risk' in df.columns:
        cr = pd.to_numeric(df['chase_risk'], errors='coerce')
        low = df.loc[cr <= 35, 'return_5d'].dropna()
        high = df.loc[cr >= 70, 'return_5d'].dropna()
        if len(low) >= 8 and len(high) >= 8 and float(low.mean() - high.mean()) > 1.2:
            optimized_exclusion['max_change_20d'] = max(20, optimized_exclusion.get('max_change_20d', 40) - 2)
            signals.append('chase_risk_effective')
    if 'rsi' in df.columns:
        rsi = pd.to_numeric(df['rsi'], errors='coerce')
        overbought = df.loc[rsi >= 78, 'return_5d'].dropna()
        neutral = df.loc[(rsi >= 45) & (rsi <= 65), 'return_5d'].dropna()
        if len(overbought) >= 8 and len(neutral) >= 8 and float(neutral.mean() - overbought.mean()) > 0.8:
            optimized_exclusion['max_consecutive_up'] = max(4, optimized_exclusion.get('max_consecutive_up', 6) - 1)
            signals.append('rsi_overbought_penalty')

    weight_sum = sum(optimized_weights.values())
    if weight_sum > 0:
        optimized_weights = {k: v / weight_sum for k, v in optimized_weights.items()}

    if not signals:
        result['reason'] = 'no_optimization_signal'
        return result

    def collect_changes(old: Dict, new: Dict, target: str):
        for key, old_val in old.items():
            new_val = new.get(key, old_val)
            if isinstance(old_val, float):
                if abs(float(new_val) - float(old_val)) > 1e-6:
                    result['changes'].append({
                        'target': target,
                        'key': key,
                        'old': round(float(old_val), 6),
                        'new': round(float(new_val), 6),
                    })
            else:
                if new_val != old_val:
                    result['changes'].append({
                        'target': target,
                        'key': key,
                        'old': old_val,
                        'new': new_val,
                    })

    optimized_profiles = {}
    for mode, weights in baseline['dynamic_weight_profiles'].items():
        # Transfer the bounded base proposal to each actual live template while
        # retaining its relative specialization, then normalize explicitly.
        proposed = {key: max(0.0, value + optimized_weights[key] - base_weights[key])
                    for key, value in weights.items()}
        total = sum(proposed.values())
        optimized_profiles[mode] = {key: value / total for key, value in proposed.items()}
        collect_changes(weights, optimized_profiles[mode], f'dynamic_weight_profiles.{mode}')
    collect_changes(base_thresholds, optimized_thresholds, 'rating_thresholds')
    collect_changes(base_exclusion, optimized_exclusion, 'exclusion_rules')

    if not result['changes']:
        result['reason'] = 'no_effective_change'
        return result

    runtime_config = {
        'schema_version': SCHEMA_VERSION,
        'version': 'candidate-' + uuid.uuid4().hex,
        'status': 'candidate',
        'ruleset_version': RULESET_VERSION,
        'scoring_code_hash': scoring_code_hash(),
        'generated_at': datetime.now().isoformat(),
        'training_start': df_dt.min().date().isoformat(),
        'training_end': df_dt.max().date().isoformat(),
        'training_labels_end': label_dates.max().date().isoformat(),
        'window_days': days_back,
        'sample_count': len(df),
        'recent_samples': recent_n,
        'newest_return_age_days': int(staleness),
        'signals': signals,
        'score_corr_5d': round(score_corr, 6),
        'factor_corr_5d': result['factor_corr_5d'],
        'rating_thresholds': optimized_thresholds,
        'dynamic_weight_profiles': optimized_profiles,
        'exclusion_rules': optimized_exclusion,
        'baseline_parameters': baseline,
        'baseline_config': scorer.runtime_config_metadata,
    }
    runtime_config['candidate_hash'] = candidate_hash(runtime_config)
    proposal_path = str(SCORING_RUNTIME_CONFIG) + '.candidate.json'
    write_json_atomic(proposal_path, runtime_config)

    result['staged'] = True
    result['candidate_path'] = proposal_path
    result['candidate_hash'] = runtime_config['candidate_hash']
    result['reason'] = 'awaiting_independent_holdout_validation_and_explicit_activation'
    result['signals'] = signals
    logger.info('评分候选已保存（尚未生效）: %s', proposal_path)
    return result


def activate_scoring_candidate(candidate_path: str, validation_path: str,
                               config_path: Optional[str] = None) -> Dict:
    """Explicit activation; failed validation leaves the existing file untouched."""
    from analysis.scoring_runtime import (
        validate_candidate, validate_holdout, write_json_atomic,
    )
    from analysis.opportunity_scorer import OpportunityScorer
    with open(candidate_path, encoding='utf-8') as stream:
        candidate = json.load(stream)
    with open(validation_path, encoding='utf-8') as stream:
        evidence = json.load(stream)
    defaults = OpportunityScorer.__new__(OpportunityScorer).scoring_parameters()
    validate_candidate(candidate, defaults)
    validate_holdout(candidate, evidence)
    candidate['validation'] = evidence
    candidate['status'] = 'active'
    candidate['activation'] = {'explicit': True, 'activated_at': datetime.now().isoformat()}
    destination = config_path or SCORING_RUNTIME_CONFIG
    write_json_atomic(destination, candidate)
    return {'applied': True, 'config_path': destination, 'version': candidate['version'],
            'candidate_hash': candidate['candidate_hash']}


def run_baostock_smoke_test(days_ago: int = 20, cleanup: bool = True) -> Dict:
    ensure_dirs()
    test_name = "__BAOSTOCK_SMOKE_TEST__"
    result = {
        'passed': False,
        'report_generated': False,
        'updated_rows': 0,
        'report_path': '',
        'reason': ''
    }

    try:
        import baostock as bs
    except Exception:
        result['reason'] = 'baostock_not_installed'
        return result

    try:
        login_result = bs.login()
        if getattr(login_result, 'error_code', '1') != '0':
            result['reason'] = f"baostock_login_failed:{getattr(login_result, 'error_msg', 'unknown')}"
            return result
    except Exception as e:
        result['reason'] = f'baostock_login_exception:{e}'
        return result

    repo = _btr_repo()
    try:
        report_date = (datetime.now() - timedelta(days=max(days_ago, 12))).strftime('%Y-%m-%d')
        repo.delete_by_name(test_name)

        test_row = {
            'report_date': report_date,
            'rank': 1,
            'code': '000001',
            'name': test_name,
            'score': 80,
            'chase_risk': 35,
            'buy_signals': 6,
            'sell_signals': 1,
            'rsi': 45,
            'day_change': 0.5,
            'change_3d': 1.2,
            'change_5d': 1.8,
            'sector_score': 60,
            'quant_score': 62,
            'tech_score': 64,
            'momentum_pattern': '[]',
            'buy_price': 0,
            'return_1d': None,
            'return_3d': None,
            'return_5d': None,
            'return_10d': None,
        }
        repo.upsert_rows([test_row])

        update_returns(days_back=120)

        after_df = repo.load_df()
        smoke_df = after_df[after_df['name'] == test_name].copy()
        if len(smoke_df) == 0:
            result['reason'] = 'smoke_row_missing'
            return result

        updated = smoke_df[smoke_df['return_1d'].notna() | smoke_df['return_5d'].notna()]
        result['updated_rows'] = len(updated)
        if len(updated) == 0:
            result['reason'] = 'returns_not_updated'
            return result

        report_path = generate_backtest_report(days_back=120)
        result['report_path'] = report_path
        result['report_generated'] = bool(report_path)
        result['passed'] = bool(report_path)
        if not result['passed']:
            result['reason'] = 'report_not_generated'
    finally:
        try:
            bs.logout()
        except Exception:
            pass

        if cleanup:
            try:
                repo.delete_by_name(test_name)
            except Exception:
                pass

    return result


def main():
    import argparse

    parser = argparse.ArgumentParser(description='v7.0 自动回测系统')
    parser.add_argument('--days', type=int, default=None, help='回溯天数')
    parser.add_argument('--report-only', action='store_true', help='仅生成报告，不更新收益数据')
    parser.add_argument('--update-only', action='store_true', help='仅更新收益数据，不生成报告')
    parser.add_argument('--recompute-all', action='store_true',
                        help='重算全部已结算行的收益（次日开盘买入口径，覆盖旧值，自动备份）')
    parser.add_argument('--optimize', action='store_true', help='生成评分候选（验证并显式激活前不生效）')
    parser.add_argument('--optimize-days', type=int, default=120, help='自动优化使用的回溯天数')
    parser.add_argument('--min-samples', type=int, default=30, help='自动优化最少样本数')
    parser.add_argument('--smoke-test', action='store_true', help='使用baostock执行自动回测冒烟测试')
    parser.add_argument('--keep-smoke-data', action='store_true', help='冒烟测试后保留测试数据')
    parser.add_argument('--validate-candidate', help='对指定候选执行完整评分时间外回放')
    parser.add_argument('--holdout-cases', help='独立时间外完整候选池、输入快照和已验证收益JSON')
    parser.add_argument('--top-k', type=int, default=10, help='候选验证每决策日选股数量')
    parser.add_argument('--activate-candidate', help='显式激活通过验证的候选JSON')
    parser.add_argument('--validation', help='与候选哈希绑定的独立验证JSON')

    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

    if args.validate_candidate and args.activate_candidate:
        parser.error('验证与激活需分别执行')
    if args.validate_candidate:
        if not args.holdout_cases:
            parser.error('--validate-candidate 需要 --holdout-cases')
        from analysis.scoring_validation import validate_scoring_candidate
        checked = validate_scoring_candidate(args.validate_candidate, args.holdout_cases,
                                             top_k=args.top_k, validation_path=args.validation)
        logger.info('候选验证通过=%s，证据=%s（尚未激活）', checked['passed'], checked['validation_path'])
        return
    if args.activate_candidate:
        if not args.validation:
            parser.error('--activate-candidate 需要 --validation')
        applied = activate_scoring_candidate(args.activate_candidate, args.validation)
        logger.info('已显式激活评分配置: %s', applied)
        return

    if args.smoke_test:
        smoke_result = run_baostock_smoke_test(cleanup=not args.keep_smoke_data)
        if smoke_result.get('passed'):
            logger.info(f"冒烟测试通过，报告: {smoke_result.get('report_path', '')}")
        else:
            logger.warning(f"冒烟测试失败: {smoke_result.get('reason', 'unknown')}")
        return

    if not args.report_only:
        update_returns(days_back=args.days or 30, recompute_all=args.recompute_all)

    if not args.update_only:
        generate_backtest_report(days_back=args.days)

    if args.optimize:
        optimize_result = optimize_scoring_config(
            days_back=args.optimize_days,
            min_samples=args.min_samples
        )
        if optimize_result.get('staged'):
            logger.info('候选已生成，等待独立验证和显式激活: %s', optimize_result['candidate_path'])
        else:
            logger.info(f"自动优化未生效: {optimize_result.get('reason', 'unknown')}")


if __name__ == '__main__':
    main()
