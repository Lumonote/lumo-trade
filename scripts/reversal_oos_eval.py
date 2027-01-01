"""两条冻结方案的离线复核。每次调用重新建账，信号和行情仅取自传入区间。"""
from __future__ import annotations

import gzip
import json
from datetime import date
from itertools import groupby
from pathlib import Path

from analysis.portfolio_execution import Expiry, run
from scripts.reversal_validation import validate_horizon
from scripts.validate_reversal import CAPITAL, LEG, RULES


_PLANS = ((6, 'open', '6日收买开卖'), (10, 'close', '10日收买收卖'))
_METRICS = ('n', 'wins', 'win_rate', 'account_return', 'max_dd')


def _ordered(data):
    frames = list(data)
    last = ''
    for row in frames:
        day = row['day']
        if date.fromisoformat(day).isoformat() != day or day <= last:
            raise ValueError('回放日期须为严格递增、无重复的 ISO 日期')
        last = day
    return frames


def evaluate(data, *, fee=.2, risk_period=5, theme_cap=None):
    """入场日 D 为信号次日，均在 D+N 尝试退出，风险预算周期独立于持有周期。"""
    frames = _ordered(data)
    if not frames:
        raise ValueError('回放区间没有交易日')
    rows = []
    for period, sell, name in _PLANS:
        leg = dict(LEG, period=period)
        policy = dict(RULES, max_positions=5, price_type='close')
        if theme_cap is not None:
            policy['theme_cap'] = theme_cap
        report = run(frames, [leg], policy, CAPITAL, fee, expiry=Expiry(sell), risk_period=risk_period)
        checked = validate_horizon(report, frames, CAPITAL, 'close', sell, period)
        rows.append(dict(period=period, buy='close', sell=sell, name=name, report=report, checked=checked))
    return rows


def evaluate_years(data, **kwargs):
    """逐年从空仓起步，保留样本首尾的不完整年份。"""
    return {year: evaluate(days, **kwargs)
            for year, days in groupby(_ordered(data), key=lambda row: row['day'][:4])}


def verify_prior(rows, history_root):
    """对原区间逐项比对，不依赖归档中的中文显示名或 36 组排列次序。"""
    with gzip.open(Path(history_root) / 'horizon' / 'main.json.gz', 'rt', encoding='utf-8') as f:
        archive = json.load(f)
    if len(rows) != len(_PLANS):
        raise ValueError('须提供两份固定方案回放')
    for row, (period, sell, name) in zip(rows, _PLANS):
        key = dict(period=period, buy='close', sell=sell)
        if any(row.get(k) != v for k, v in key.items()):
            raise ValueError(f'{name} 回放参数或顺序不符')
        matches = [d for d in archive['details'] if all(d.get(k) == v for k, v in key.items())]
        if len(matches) != 1:
            raise ValueError(f'{name} 历史对照缺失或重复')
        for field in ('trades', 'curve', 'summary'):
            saved = matches[0]['report'].get(field)
            if saved is None or saved != row['report'].get(field):
                raise ValueError(f'{name} 的 {field} 与历史对照不一致')
    return True


def rolling(data, months=12):
    """每月首个交易日起独立建账。调用方先按交易日历截取完整月份，缺月不跨越。"""
    if type(months) is not int or months < 1:
        raise ValueError('窗口月数须为正整数')
    frames = _ordered(data)
    starts = []
    keys = []
    for i, row in enumerate(frames):
        day = row['day']
        key = int(day[:4])*12 + int(day[5:7])
        if not keys or keys[-1] != key:
            keys.append(key)
            starts.append(i)
    starts.append(len(frames))
    windows = []
    for i in range(len(keys)-months+1):
        if keys[i+months-1] != keys[i]+months-1:
            continue
        window = frames[starts[i]:starts[i+months]]
        rows = []
        for item in evaluate(window):
            total = item['checked']['total']
            rows.append(dict(period=item['period'], name=item['name'], **{k: total[k] for k in _METRICS}))
        windows.append(dict(start=window[0]['day'], end=window[-1]['day'], rows=rows))
    return windows
