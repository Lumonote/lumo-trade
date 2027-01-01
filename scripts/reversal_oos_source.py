"""缓存 2020–2024 年留出期的逐日数据和预热日线。已有文件只读。"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import time

from scripts.backfill_reversal import FIELDS, fetch, load, store


ROOT = Path('results/reversal_oos_20270101')
START, END = '20200101', '20241231'
DC_START = '20230911'
DC_GAP = '20231122'  # 已按单日、区间和个股核查，无东财资金记录。
SOURCES = {
    'daily': FIELDS['daily'],
    'moneyflow_dc': FIELDS['moneyflow_dc'],
    'moneyflow': 'trade_date,ts_code,buy_lg_amount,sell_lg_amount,buy_elg_amount,sell_elg_amount',
    'stk_limit': 'trade_date,ts_code,up_limit,down_limit',
    'stock_st': 'trade_date,ts_code,name,type',
}


def calendar(root):
    path = root/'index.json.gz'
    if not path.exists():
        rows = fetch('index_daily', 'trade_date,ts_code,close', 4000,
                     ts_code='000300.SH', start_date='20191101', end_date=END)
        days = {r['trade_date']: r['close'] for r in rows if r['ts_code'] == '000300.SH' and r['close'] > 0}
        if len(days) != len(rows) or len(days) < 1200 or max(days) != END:
            raise ValueError('沪深 300 交易日历不全')
        cal = fetch('trade_cal', 'cal_date,is_open', 4000, exchange='SSE',
                    start_date='20191101', end_date=END, is_open='1')
        if {r['cal_date'] for r in cal if int(r['is_open'])} != days.keys():
            raise ValueError('交易所日历与沪深300日线不一致')
        store(path, dict(sorted(days.items())))
    return load(path)


def check(method, day, rows):
    if not rows or any(r['trade_date'] != day or not r['ts_code'] for r in rows):
        raise ValueError('交易日或代码无效')
    if len(rows) != len({r['ts_code'] for r in rows}):
        raise ValueError('重复证券')
    # 早年全市场上市家数少于当前程序的 5000 只门槛，另在构造行情时逐日核对覆盖率。
    minimum = 30 if method == 'stock_st' else 3200
    if len(rows) < minimum:
        raise ValueError(f'整日数据不足 {len(rows)}')


def download(root, method, day):
    path = root/method/(day+'.json.gz')
    if path.exists():
        return
    rows = fetch(method, SOURCES[method], 6000, trade_date=day)
    if method == 'moneyflow_dc' and day == DC_GAP and not rows:
        print('东财无记录，本日只处理在途订单和存量持仓', day, flush=True)
        return
    if len(rows) >= 6000:
        rows += fetch(method, SOURCES[method], 6000, trade_date=day, offset=6000)
    check(method, day, rows)
    store(path, rows)


def st_batch(root, days):
    # 接口可能按 1000 条截断，即使请求更高上限。只在低于上限时接受整批。
    rows = fetch('stock_st', SOURCES['stock_st'], 1000, start_date=days[0], end_date=days[-1])
    for day in days:
        batch = [r for r in rows if r['trade_date'] == day]
        if len(rows) >= 1000 or len(batch) < 30:
            batch = fetch('stock_st', SOURCES['stock_st'], 1000, trade_date=day)
        if len(batch) >= 1000:
            raise ValueError('风险警示单日触及返回上限')
        check('stock_st', day, batch)
        store(root/'st_verified'/(day+'.json.gz'), batch)


def name_events(root):
    path = root/'names.json.gz'
    if path.exists():
        return
    rows, seen = [], set()
    for offset in range(0, 100000, 1000):
        page = fetch('namechange', 'ts_code,name,start_date,end_date,ann_date', 1000, offset=offset)
        mark = tuple((x['ts_code'], x['start_date']) for x in page)
        if mark in seen:
            raise ValueError('名称变更分页重复')
        seen.add(mark)
        rows.extend(page)
        if len(page) < 1000:
            break
    else:
        raise ValueError('名称变更记录异常')
    store(path, [r for r in rows if r['start_date'] and r['start_date'] <= END
                 and (not r['end_date'] or r['end_date'] >= START)])


def collect(root, methods):
    days = sorted(calendar(root))
    print('交易日', Counter(d[:4] for d in days), flush=True)
    missing, start = [], time.monotonic()
    with ThreadPoolExecutor(max_workers=9) as pool:
        tasks = {}
        for method in methods:
            if method == 'stock_st':
                name_events(root)
                jobs = [d for d in days if d >= START and not (root/'st_verified'/(d+'.json.gz')).exists()]
                for i in range(0, len(jobs), 3):
                    tasks[pool.submit(st_batch, root, jobs[i:i+3])] = (method, jobs[i])
        for day in reversed(days):
            for method in methods:
                if method == 'stock_st' or day < {'daily': '20191101', 'moneyflow_dc': DC_START}.get(method, START):
                    continue
                if not (root/method/(day+'.json.gz')).exists():
                    tasks[pool.submit(download, root, method, day)] = (method, day)
        print('待补',len(tasks),flush=True)
        for i, task in enumerate(as_completed(tasks), 1):
            if task.exception():
                missing.append(tasks[task])
                if len(missing) <= 12:
                    print('待重试',tasks[task],type(task.exception()).__name__,str(task.exception())[:70],flush=True)
            if i % 150 == 0 or i == len(tasks):
                print(i, '/', len(tasks), '耗时',round(time.monotonic()-start),'缺失',len(missing),flush=True)
    if missing:
        raise ValueError(f'仍缺失 {len(missing)} 个任务，请重试')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--only', choices=SOURCES, nargs='+')
    args = parser.parse_args()
    collect(ROOT/'source', args.only or list(SOURCES))
