"""工作台只读强势反转研究归档。日期只用于选择记录，不参与拼接路径。"""
from __future__ import annotations

from datetime import date
from functools import lru_cache
import gzip
import json
import math
from pathlib import Path
import zlib


_ARCHIVE = (Path(__file__).resolve().parents[2] / 'results' /
            'reversal_walkforward_20270101' / 'opportunities.json.gz')
_GENERATE = ('在项目根目录执行 python -B -m scripts.reversal_walkforward 生成归档后重新读取。'
             '前期数据准备见 docs/portfolio_research.md。')


def _iso(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _observation_day(row, plan):
    change = plan.get('feedback_return')
    return (row.get('regime') != 'halt' and plan.get('feedback_ok') is True
            and type(change) in (float, int) and math.isfinite(change) and change > 0
            and bool(plan['candidates']))


@lru_cache(maxsize=1)
def _read(path, inode, mtime, size):
    # 文件替换或更新后自动失效。切换日期时不重复解压整份历史。
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        rows = json.load(stream)['days']
    by_day = {row['day']: row for row in rows}
    if not by_day or len(by_day) != len(rows) or not all(map(_iso, by_day)):
        raise ValueError('归档日期无效')
    return by_day


def review(day=''):
    if day and not _iso(day):
        raise ValueError('请选择 YYYY-MM-DD 格式的名单日期')
    try:
        if _ARCHIVE.resolve() != _ARCHIVE:
            raise OSError('归档位置无效')
        stat = _ARCHIVE.stat()
        days = _read(_ARCHIVE, stat.st_ino, stat.st_mtime_ns, stat.st_size)
        dates = sorted(days, reverse=True)
        day = day or dates[0]
        if day in days:
            row = days[day]
            plans = row['plans']
            if (len(plans) != 2 or {plan['period'] for plan in plans} != {6, 10}
                    or not all(isinstance(p['candidates'], list) for p in plans)):
                raise ValueError('周期数据不完整')
            previous, previous_feedback = {}, {}
            for earlier in dates[dates.index(day)+1:]:
                for plan in days[earlier]['plans']:
                    if plan['qualified']:
                        previous.setdefault(str(plan['period']), earlier)
                    if _observation_day(days[earlier], plan):
                        previous_feedback.setdefault(str(plan['period']), earlier)
                if len(previous) == len(previous_feedback) == 2:
                    break
            return dict(available=True, dates=dates, day=day, plans=plans, previous=previous,
                        previous_feedback=previous_feedback,
                        source=row['source'], regime=row['regime'], level=row['level'], index=row['index'])
    except FileNotFoundError:
        return dict(available=False, message='尚无强势反转历史名单。' + _GENERATE)
    except (OSError, EOFError, zlib.error, KeyError, ValueError, TypeError):
        return dict(available=False, message='强势反转历史归档无法读取或数据不完整。' + _GENERATE)
    raise ValueError('所选日期没有历史名单，请重新读取归档')
