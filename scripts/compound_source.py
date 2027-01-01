"""仅补齐同一口径的历史日线、限价、风险警示和大单分项，研究本身不访问网络。"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from scripts.backfill_reversal import DEFAULT, load
from scripts.reversal_oos_source import ROOT, download, st_batch


OUT = Path('results/reversal_compound_20270101')
RAW = OUT/'source'


def recent_days():
    days = [r['day'].replace('-','') for r in load(DEFAULT/'manifest.json.gz')['days']]
    if len(days)!=485 or days!=sorted(set(days)) or days[0]!='20250102' or days[-1]!='20261231':
        raise ValueError('后两年交易日历不完整')
    return days


def path(kind,day):
    rel = Path(kind)/(day+'.json.gz')
    if day<'20250101':
        return ROOT/'source'/rel
    if kind=='daily' and (DEFAULT/'source'/rel).exists():
        return DEFAULT/'source'/rel
    return RAW/rel


def collect():
    days = recent_days()
    missed = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        tasks = {}
        for kind in ('moneyflow','stk_limit','daily'):
            for day in days:
                if not path(kind,day).exists():
                    tasks[pool.submit(download, RAW, kind, day)] = kind,day
        pending = [d for d in days if not path('st_verified',d).exists()]
        for i in range(0,len(pending),3):
            tasks[pool.submit(st_batch,RAW,pending[i:i+3])] = 'stock_st',pending[i]
        print('待补',len(tasks),flush=True)
        for i,f in enumerate(as_completed(tasks),1):
            if f.exception():
                missed.append((*tasks[f],type(f.exception()).__name__))
                if len(missed)<=10:
                    print('缺口',missed[-1],flush=True)
            if i%150==0 or i==len(tasks):
                print(i,len(tasks),'失败',len(missed),flush=True)
    if missed:
        raise ValueError(f'缺少 {len(missed)} 组行情，重新执行可续传')


if __name__=='__main__':
    collect()
