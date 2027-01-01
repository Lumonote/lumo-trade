"""跨周期组合研究归档。只读项目固定文件，按信号日返回当时的候选次序。"""
from __future__ import annotations

from collections import Counter
from datetime import date
from functools import lru_cache
import gzip
import json
from pathlib import Path
import re
import zlib


_ARCHIVE = Path(__file__).resolve().parents[2] / 'results/portfolio_cycles_20270101/review.json.gz'
_GENERATE = '在项目根目录运行 python -B -m scripts.portfolio_cycles 生成本地归档后重新读取。'
_METRICS = ('n', 'win_rate', 'account_return', 'max_dd', 'end_value', 'capital_utilization')


def _valid_date(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


@lru_cache(maxsize=1)
def _read(path, inode, mtime_ns, size):
    with gzip.open(path, 'rt', encoding='utf-8') as stream:
        data = json.load(stream)
    names = data['names']
    rows = {row['day']: row for row in data['days']}
    if (not rows or len(rows) != len(data['days']) or not all(map(_valid_date, rows))
            or not isinstance(names, dict) or 'base' not in names or 'rolling' not in names):
        raise ValueError('归档日期或方案不完整')
    years = []
    seen = set()
    for item in data['years']:
        key = str(item['year']), item['plan']
        if key in seen or key[1] not in names:
            raise ValueError('年度方案重复或未知')
        seen.add(key)
        summary = {k: item['summary'][k] for k in _METRICS}
        years.append(dict(year=key[0], plan=key[1], source=item['source'], train_end=item['train_end'],
                          params=item['params'], summary=summary))
    if any((year, key) not in seen for year in {d[:4] for d in rows} for key in names):
        raise ValueError('年度对照不完整')
    return names, years, rows


def _plan(plan):
    """排名来自原计划，按策略查看时不重算组合前五。"""
    by_style = Counter()
    candidates = []
    for rank, stock in enumerate(plan['candidates'], 1):
        code, style = stock['code'], stock['style']
        if not re.fullmatch('[0-9]{6}', code):
            raise ValueError('候选代码无效')
        by_style[style] += 1
        candidates.append(dict(code=code, name=stock['name'], style=style, industry=stock['industry'],
                               score=stock['score'], reason=stock['reason'], rank=rank, style_rank=by_style[style]))
    return dict(params=plan['params'], candidates=candidates)


def review(day=''):
    if day and not _valid_date(day):
        raise ValueError('请选择 YYYY-MM-DD 格式的信号日')
    try:
        if _ARCHIVE.resolve() != _ARCHIVE:
            raise OSError('归档位置无效')
        stat = _ARCHIVE.stat()
        names, years, rows = _read(_ARCHIVE, stat.st_ino, stat.st_mtime_ns, stat.st_size)
        dates = sorted(rows, reverse=True)
        day = day or dates[0]
        if day in rows:
            row = rows[day]
            plans = {key: _plan(row['plans'][key]) for key in names}
            previous = {}
            for earlier in dates[dates.index(day)+1:]:
                for key, plan in rows[earlier]['plans'].items():
                    if plan['candidates']:
                        previous.setdefault(key, earlier)
                if len(previous) == len(names):
                    break
            return dict(available=True, names=names, years=years, dates=dates, day=day, source=row['source'],
                        regime=row['regime'], universe=row.get('universe'), plans=plans, previous=previous)
    except FileNotFoundError:
        return dict(available=False, message='尚无跨周期组合研究结果。' + _GENERATE)
    except (OSError, EOFError, zlib.error, KeyError, ValueError, TypeError, AttributeError):
        return dict(available=False, message='跨周期组合归档损坏或记录不全。' + _GENERATE)
    raise ValueError('所选日期没有研究记录，请重新读取归档')
