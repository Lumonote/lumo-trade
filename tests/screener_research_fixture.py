"""离线验收专用的小型市场。只写入测试环境提供的临时数据库。"""
import datetime as dt


def seed_market(db, size=64):
    first = dt.date(2026, 1, 5)
    days = [(first + dt.timedelta(days=i)).isoformat() for i in range(54)
            if (first + dt.timedelta(days=i)).weekday() < 5]
    with db:
        db.execute('BEGIN')
        for i, day in enumerate(days):
            compact = day.replace('-', '')
            db.execute('INSERT INTO trade_calendar VALUES (?, 1)', (compact,))
            db.execute('INSERT INTO market_daily(ts_code,trade_date,close) VALUES (?,?,?)',
                       ('000300.SH', compact, 3000 + i))
            price = round(10 + .03 * i, 2)
            volume = 1000 if i % 10 == 0 else 200
            for n in range(size):
                code = str(600000 + n) + '.SH'
                db.execute('''INSERT INTO moneyflow_dc(trade_date,ts_code,top_n,name,pct_change,close,
                            net_amount,net_amount_rate,amount_unit) VALUES(?,?,0,?,?,?,?,?,?)''',
                           (day, code, '样本' + str(n), .3, price, 4000 + n, 6, '万元'))
                db.execute('''INSERT INTO market_daily(ts_code,trade_date,open,high,low,close,pre_close,pct_chg,vol)
                            VALUES (?,?,?,?,?,?,?,?,?)''',
                           (code, compact, round(price-.2, 2), price, round(price-.3, 2),
                            price, round(price-.03, 2), .3, volume))
            snapshot = db.execute('''INSERT INTO hot_sector_snapshot(created_at,trade_date,board_count,stock_count)
                                      VALUES (?,?,10,?)''', (day+'T17:00',day,size)).lastrowid
            db.execute('''INSERT INTO hot_sector_board(snapshot_id,board_code,board_name,board_rank,change_pct,main_net_inflow)
                         VALUES (?, 'BK1', '样本板块', 1, 1, 1000)''', (snapshot,))
            db.executemany('INSERT INTO hot_sector_stock(snapshot_id,board_code,code) VALUES (?, ?, ?)',
                           [(snapshot, 'BK1', str(600000+n)) for n in range(size)])
    return days
