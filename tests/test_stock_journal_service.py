from datetime import datetime, timedelta
import sqlite3
import threading
import time
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from webui.services.stock_journal_service import JournalConflict, JournalNotFound, StockJournalService


@pytest.fixture
def market_db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE market_daily(ts_code TEXT,trade_date TEXT,open REAL,high REAL,low REAL,
            close REAL,vol REAL,amount REAL,pct_chg REAL);
        CREATE TABLE quant_radar_stock_daily(code TEXT,name TEXT,industry TEXT,price REAL,
            change_pct REAL,trade_date TEXT,turnover REAL,volume_ratio REAL,amplitude REAL,main_net_inflow REAL);
        CREATE TABLE provider_bar(source TEXT,symbol TEXT,frequency TEXT,ts TEXT,close REAL,provisional INTEGER);
        CREATE TABLE ohlcv(code TEXT,frequency TEXT,ts TEXT,open REAL,high REAL,low REAL,
            close REAL,volume REAL,amount REAL,source TEXT,adjustment TEXT,batch_id TEXT);
        CREATE TABLE hot_sector_snapshot(id INTEGER,trade_date TEXT,source TEXT);
        CREATE TABLE hot_sector_stock(snapshot_id INTEGER,board_code TEXT,code TEXT,name TEXT,price REAL,change_pct REAL);
        CREATE TABLE hot_sector_board(snapshot_id INTEGER,board_code TEXT,board_name TEXT,board_type TEXT,board_rank INTEGER,change_pct REAL);
        CREATE TABLE sector_daily_metrics(trade_date TEXT,sector TEXT,sector_type TEXT,pct_chg_mean REAL,
            breadth REAL,member_count INTEGER,provisional INTEGER);
    """)
    for i in range(70):
        day = (datetime(2026, 9, 1) + timedelta(days=i)).strftime("%Y%m%d")
        close = 10 + i / 10
        conn.execute("INSERT INTO market_daily VALUES(?,?,?,?,?,?,?,?,?)",
                     ("600519.SH", day, close - .1, close + .5, close - .5, close, 1000, 2000, 1.0))
    conn.execute("INSERT INTO quant_radar_stock_daily VALUES(?,?,?,?,?,?,?,?,?,?)",
                 ("600519", "贵州茅台", "白酒", 16.9, 1.0, "2026-11-09", 0.2, 1.1, 1.5, 800))
    conn.execute("INSERT INTO quant_radar_stock_daily VALUES(?,?,?,?,?,?,?,?,?,?)",
                 ("000001", "平安银行", "银行", 12, -1.0, "2026-11-09", 0.4, 1.2, 1.4, -900))
    conn.executemany("INSERT INTO provider_bar VALUES(?,?,?,?,?,?)", [
        ("sina", "sh000001", "1d", "2026-11-06", 3000, 0),
        ("sina", "sh000001", "1d", "2026-11-09", 3030, 0),
        ("sina", "sh000001", "1d", "2026-11-10", 4000, 1),
    ])
    conn.execute("INSERT INTO hot_sector_snapshot VALUES(1,'2026-11-09','eastmoney')")
    conn.execute("INSERT INTO hot_sector_stock VALUES(1,'BK1','600519','贵州茅台',16.9,1.0)")
    conn.execute("INSERT INTO hot_sector_board VALUES(1,'BK1','白酒','行业',1,2.1)")
    conn.execute("INSERT INTO sector_daily_metrics VALUES('2026-11-09','白酒','行业',1.8,0.7,20,0)")
    conn.commit()
    yield conn
    conn.close()


@pytest.fixture
def service(tmp_path, market_db):
    return StockJournalService(tmp_path / "journal.sqlite", connection_provider=lambda: market_db,
        clock=lambda: datetime(2026, 11, 10, 11, 30, tzinfo=ZoneInfo("Asia/Shanghai")))


def body(**kwargs):
    return {"id": str(uuid4()), "body": "观察 @贵州茅台(600519) 的长期经营变化", "kind": "observation", **kwargs}


def test_snapshot_contains_dated_quote_sector_market_and_complete_indicators(service):
    snap = service.capture_snapshot({"code": "SH600519", "name": "贵州茅台"})["snapshot"]
    assert snap["quote"]["kind"] == "daily_close"
    assert snap["quote"]["price"] == 16.9
    assert snap["quote"]["as_of"] == "2026-11-09"
    assert snap["captured_at"] == "2026-11-10T11:30:00+08:00"
    assert snap["quote"]["daily_bar"]["volume_unit"] == "手"
    assert snap["sector"]["name"] == "白酒"
    assert snap["sector"]["change_pct"] == 1.8
    assert snap["sector"]["boards"][0]["change_pct"] == 2.1
    assert snap["market"]["indices"][0]["value"] == 3030
    assert snap["market"]["indices"][0]["change_pct"] == pytest.approx(1)
    assert snap["market"]["breadth"]["up"] == 1
    technical = snap["technical"]
    assert technical["period"] == "1d"
    assert technical["adjustment"] == "none"
    assert technical["bars_count"] == 70
    assert technical["indicators"]["MA5"] == pytest.approx(16.7)
    assert technical["indicators"]["RSI14"] == 100
    assert technical["indicators"]["MACD_DIF"] is not None
    assert technical["parameters"]["MACD"]["histogram_multiplier"] == 1


def test_saved_snapshot_and_judgment_cannot_be_overwritten(service, market_db, tmp_path):
    snap = service.capture_snapshot({"code": "600519"})["snapshot"]
    payload = body(snapshot_ids=[snap["id"]], decision={"thesis": "盈利将改善", "confidence": "medium"})
    first = service.create_entry(payload)["entry"]
    market_db.execute("UPDATE market_daily SET close=900")
    restarted = StockJournalService(tmp_path / "journal.sqlite", connection_provider=lambda: market_db)
    assert restarted.get_entry(first["id"])["entry"] == first
    assert service.create_entry(payload)["created"] is False
    with pytest.raises(JournalConflict):
        service.create_entry({**payload, "body": "后来改写原始判断"})
    assert service.get_entry(first["id"])["entry"]["snapshots"][0]["quote"]["price"] == 16.9


def test_reviews_append_without_replacing_original_and_are_idempotent(service):
    original = service.create_entry(body())["entry"]
    review = {"id": str(uuid4()), "body": "判断正确但执行太早", "process": "improve", "outcome": "unexpected"}
    result = service.add_review(original["id"], review)["entry"]
    assert result["body"] == original["body"]
    assert result["created_at"] == original["created_at"]
    assert result["reviews"][0]["body"] == review["body"]
    assert service.add_review(original["id"], review)["created"] is False
    with pytest.raises(JournalConflict):
        service.add_review(original["id"], {**review, "body": "改变结果"})
    another = service.create_entry(body())["entry"]
    with pytest.raises(JournalConflict):
        service.add_review(another["id"], review)


def test_unknown_snapshot_cannot_create_partial_entry_or_spoof_prices(service):
    payload = body(snapshot_ids=[str(uuid4())], snapshots=[{"code": "600519", "price": 1}])
    with pytest.raises(ValueError, match="快照不存在"):
        service.create_entry(payload)
    assert service.list_entries()["total"] == 0
    entry = service.create_entry(body(snapshots=[{"code": "600519", "price": 1}]))["entry"]
    assert entry["snapshots"] == []


def test_search_is_local_ranked_and_works_with_empty_catalog(service):
    def should_not_run(_):
        raise AssertionError("mention search must never fetch a quote")
    service._quote_provider = should_not_run
    assert service.search_stocks("茅台")["stocks"][0]["code"] == "600519"
    assert service.search_stocks("600519.SH")["stocks"][0]["code"] == "600519"
    assert service.search_stocks("银行")["stocks"][0]["code"] == "000001"
    assert service.search_stocks("600123")["stocks"][0]["unverified"]
    assert service.search_stocks("不存在")["stocks"] == []
    assert len(service.search_stocks("")["stocks"]) == 2


def test_recent_and_favorite_stock_without_catalog_name_are_valid(service):
    class Watchlist:
        def list_items(self):
            return [{"code": "000099", "name": ""}, {"code": "000001", "name": "平安银行"}]
    service._watchlist = Watchlist()
    rows = service.search_stocks("")["stocks"]
    assert rows[0]["code"] == "000099"
    assert "name" in rows[0]
    assert len({row["code"] for row in rows}) == len(rows)


def test_empty_data_and_network_failure_still_save_an_honest_journal(service):
    def offline(_):
        raise OSError("offline")
    service._quote_provider = offline
    snap = service.capture_snapshot({"code": "000099"})["snapshot"]
    assert snap["quote"]["price"] is None
    assert snap["technical"]["indicators"]["MA5"] is None
    assert snap["technical"]["adjustment"] == "unknown"
    assert snap["warnings"]
    entry = service.create_entry(body(snapshot_ids=[snap["id"]]))["entry"]
    assert entry["snapshots"][0]["quote"]["price"] is None


def test_quote_timeout_does_not_block_snapshot_or_mutate_after_return(service):
    release = threading.Event()
    def slow(_):
        release.wait(1)
        return {"600519": {"price": 99, "quote_date": "2026-11-10"}}
    service._quote_provider = slow
    service._quote_timeout = 0.01
    start = time.monotonic()
    snap = service.capture_snapshot({"code": "600519"})["snapshot"]
    release.set()
    assert time.monotonic() - start < .5
    assert snap["quote"]["price"] == 16.9
    result = service.create_entry(body(snapshot_ids=[snap["id"]]))["entry"]
    assert result["snapshots"][0]["quote"]["price"] == 16.9


def test_quote_keeps_provider_time_and_daily_indicators_keep_their_own_date(service):
    service._quote_provider = lambda _: {"600519": {"name": "贵州茅台", "price": 17.2,
        "change_pct": None, "quote_date": "2026-11-10", "source": "fixture"}}
    snap = service.capture_snapshot({"code": "600519"})["snapshot"]
    assert snap["quote"]["as_of"] == "2026-11-10"
    assert snap["quote"]["change_pct"] is None
    assert snap["technical"]["as_of"] == "2026-11-09"


def test_short_or_bad_history_is_not_filled_with_zero():
    rows = [{"date": "2026-11-09", "open": 10, "close": 10, "low": 9, "high": 11}]
    technical = StockJournalService._technical(rows, "fixture", "qfq")
    assert all(value is None for value in technical["indicators"].values())
    bad = StockJournalService._technical([{**rows[0], "close": float("nan")}], "fixture", "qfq")
    assert bad["unavailable_reason"]


def test_mixed_adjustment_history_uses_whole_raw_series(service, market_db):
    market_db.executemany("INSERT INTO ohlcv VALUES(?,?,?,?,?,?,?,?,?,?,?,?)", [
        ("600519", "1d", "2026-11-08", 1, 2, .5, 1, 100, 100, "provider", "qfq", "batch-a"),
        ("600519", "1d", "2026-11-09", 9, 11, 8, 10, 100, 100, "provider", "hfq", "batch-b"),
    ])
    snap = service.capture_snapshot({"code": "600519"})["snapshot"]
    assert snap["technical"]["source"] == "market_daily"
    assert snap["technical"]["bars_count"] == 70


def test_adjusted_indicator_basis_never_becomes_a_traded_quote(service, market_db):
    market_db.execute("INSERT INTO ohlcv VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        ("600519", "1d", "2026-11-09", 99, 101, 98, 100, 100, 100, "provider", "hfq", "batch-a"))
    snap = service.capture_snapshot({"code": "600519"})["snapshot"]
    assert snap["technical"]["adjustment"] == "hfq"
    assert snap["quote"]["price"] == 16.9
    assert snap["quote"]["source"] == "market_daily"
    assert snap["quote"]["daily_bar"]["close"] == 100
    assert snap["quote"]["daily_bar"]["adjustment"] == "hfq"


def test_search_entries_by_stock_name_code_and_literal_text(service):
    snap = service.capture_snapshot({"code": "600519"})["snapshot"]
    one = service.create_entry(body(title="谨慎观察", body="证据 A_10%", snapshot_ids=[snap["id"]]))["entry"]
    service.create_entry(body(body="另一个独立观察"))
    assert service.list_entries(query="贵州茅台")["entries"][0]["id"] == one["id"]
    assert service.list_entries(code="600519")["total"] == 1
    assert service.list_entries(query="%")["total"] == 1
    assert service.list_entries(limit=1)["has_more"]
    assert len(service.list_entries(limit=1, offset=1)["entries"]) == 1


@pytest.mark.parametrize("fields", [
    {"body": "", "decision": {}}, {"kind": "random"}, {"review_on": "2026-02-30"},
    {"decision": {"confidence": 101}}, {"decision": []}, {"body": "x" * 100001},
    {"snapshot_ids": [str(uuid4())] * 21}, {"title": ["wrong type"]},
])
def test_invalid_entries_are_rejected(service, fields):
    with pytest.raises(ValueError):
        service.create_entry(body(**fields))
    assert service.list_entries()["total"] == 0


def test_decision_only_entry_and_all_frontend_enums(service):
    for kind in ("observation", "research", "decision", "review"):
        for confidence in ("low", "medium", "high", "", 70):
            entry = service.create_entry(body(body="", kind=kind, decision={"thesis": "可检验的判断", "confidence": confidence}))["entry"]
            assert entry["title"] == "可检验的判断"
            assert entry["decision"]["confidence"] == (None if confidence == "" else confidence)


def test_missing_entry_is_not_an_empty_record(service):
    with pytest.raises(JournalNotFound):
        service.get_entry(str(uuid4()))


def test_queries_match_real_application_schema_and_cached_market_time(tmp_path):
    import json
    from data_store.schema import migrate

    conn = sqlite3.connect(tmp_path / "real-schema.sqlite")
    conn.row_factory = sqlite3.Row
    migrate(conn)
    conn.execute("""INSERT INTO quant_radar_stock_daily(trade_date,code,name,industry,price)
        VALUES('2026-11-09','600519','贵州茅台','白酒',16.9)""")
    conn.execute("""INSERT INTO market_daily(ts_code,trade_date,open,high,low,close,pct_chg)
        VALUES('600519.SH','20261109',16,17,15,16.9,1)""")
    conn.execute("""INSERT INTO provider_bar(source,symbol,frequency,ts,close)
        VALUES('sina','sh000001','1d','2026-11-09',3000)""")
    live = {"quotes": {"sh000001": {"price": 3030, "previous_close": 3000,
            "quote_at": "2026-11-10T11:29:00+08:00", "source": "新浪实时指数报价"},
            "sz399001": {"price": 8888, "previous_close": 8000,
            "quote_at": "2026-11-11T11:29:00+08:00", "source": "future"}},
            "fetched_at": "2026-11-10T11:29:01+08:00"}
    conn.execute("INSERT INTO kv_cache(namespace,key,payload,updated_at) VALUES(?,?,?,?)",
                 ("market_health", "live_quotes", json.dumps(live), live["fetched_at"]))
    conn.commit()
    try:
        service = StockJournalService(tmp_path / "journal.sqlite", connection_provider=lambda: conn,
            clock=lambda: datetime(2026, 11, 10, 11, 30, tzinfo=ZoneInfo("Asia/Shanghai")))
        # Do not swallow SQL errors here: every production query must match migration DDL.
        service._data = lambda sql, params=(): [dict(row) for row in conn.execute(sql, params).fetchall()]
        assert service.search_stocks("茅台")["stocks"][0]["code"] == "600519"
        snap = service.capture_snapshot({"code": "600519"})["snapshot"]
        assert snap["quote"]["price"] == 16.9
        assert snap["market"]["indices"][0]["value"] == 3030
        assert snap["market"]["indices"][0]["kind"] == "cached_quote"
        assert snap["market"]["indices"][0]["as_of"] == "2026-11-10T11:29:00+08:00"
        assert snap["market"]["indices"][1]["value"] is None
        assert snap["quote"]["daily_metrics"]["main_net_inflow_unit"] == "元"
    finally:
        conn.close()


def test_default_quotes_try_fast_shared_tencent_adapter_first(tmp_path, market_db):
    calls = []
    class Watchlist:
        def _quotes_tencent(self, codes):
            calls.append("tencent")
            return {codes[0]: {"price": 20, "quote_date": "2026-11-10"}}
        def quotes(self, codes):
            calls.append("fallback")
            return {}
    service = StockJournalService(tmp_path / "journal.sqlite", watchlist_service=Watchlist(),
                                  connection_provider=lambda: market_db)
    assert service._quote("600519")["price"] == 20
    assert calls == ["tencent"]


def test_calendar_groups_by_journal_day_with_three_previews_and_month_boundaries(service):
    service.create_entry(body(title="上个月", journal_date="2026-10-31"))
    first = service.create_entry(body(title="本月第一天", journal_date="2026-11-01"))["entry"]
    for i in range(5):
        service.create_entry(body(title=f"同日记录{i}", journal_date="2026-11-09"))
    service.create_entry(body(title="未来计划", journal_date="2026-12-01"))
    calendar = service.calendar("2026-11")
    assert calendar["month"] == "2026-11"
    assert [day["date"] for day in calendar["days"]] == ["2026-11-01", "2026-11-09"]
    assert calendar["days"][0] == {"date": "2026-11-01", "count": 1,
        "entries": [{"id": first["id"], "title": "本月第一天", "kind": "observation"}]}
    assert calendar["days"][1]["count"] == 5
    assert [r["title"] for r in calendar["days"][1]["entries"]] == ["同日记录4", "同日记录3", "同日记录2"]
    assert service.calendar()["month"] == "2026-11"
    assert service.calendar("2026-10")["days"][0]["date"] == "2026-10-31"
    assert service.calendar("2026-12")["days"][0]["date"] == "2026-12-01"
    assert service.calendar("2025-01")["days"] == []
    assert service.list_entries(day="2026-11-09", limit=2)["total"] == 5
    assert service.list_entries(day="2026-11-09", query="记录3")["total"] == 1


def test_journal_date_is_independent_from_creation_and_snapshot_time(service):
    snapshot = service.capture_snapshot({"code": "600519"})["snapshot"]
    for journal_date in ("2026-01-01", "2027-01-01"):
        payload = body(journal_date=journal_date, snapshot_ids=[snapshot["id"]])
        entry = service.create_entry(payload)["entry"]
        assert entry["journal_date"] == journal_date
        assert entry["created_at"] == "2026-11-10T11:30:00+08:00"
        assert entry["snapshots"][0] == snapshot
        assert entry["snapshots"][0]["quote"]["as_of"] == "2026-11-09"
        assert service.list_entries(day=journal_date, code="600519")["total"] == 1
        with pytest.raises(JournalConflict):
            service.create_entry({**payload, "journal_date": "2026-11-10"})
        assert service.create_entry(payload)["created"] is False


def test_omitted_journal_date_defaults_once_even_if_retry_happens_next_day(service):
    payload = body()
    entry = service.create_entry(payload)["entry"]
    assert entry["journal_date"] == "2026-11-10"
    service._clock = lambda: datetime(2026, 11, 11, 1, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    assert service.create_entry(payload) == {"entry": entry, "created": False}
    assert service.create_entry(body())["entry"]["journal_date"] == "2026-11-11"


@pytest.mark.parametrize("day", ["2026-02-30", "2026-11", "20261110", "", None, 123, "0000-01-01"])
def test_journal_date_requires_a_valid_iso_day(service, day):
    with pytest.raises(ValueError, match="日记日期"):
        service.create_entry(body(journal_date=day))
    assert service.list_entries()["total"] == 0


@pytest.mark.parametrize("month", ["2026-13", "2026-00", "202611", "2026-1", "0000-01", 202611])
def test_calendar_rejects_invalid_months(service, month):
    with pytest.raises(ValueError):
        service.calendar(month)


def test_legacy_journal_database_migrates_without_rewriting_history_or_idempotency(tmp_path, market_db):
    import hashlib
    import json
    path = tmp_path / "legacy-journal.sqlite"
    entry_id = str(uuid4())
    decision = {"thesis": "", "evidence": "", "counterevidence": "", "plan": "", "confidence": None}
    canonical = {"title": "旧记录", "body": "保留原始判断", "kind": "observation", "review_on": "",
                 "decision": decision, "snapshot_ids": []}
    digest = hashlib.sha256(json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TABLE journal_entries (
            id TEXT PRIMARY KEY,created_at TEXT NOT NULL,title TEXT NOT NULL,body TEXT NOT NULL,
            kind TEXT NOT NULL,review_on TEXT NOT NULL,decision_json TEXT NOT NULL,request_hash TEXT NOT NULL)""")
        conn.execute("INSERT INTO journal_entries VALUES(?,?,?,?,?,?,?,?)", (entry_id,
            "2026-10-31T23:50:00+08:00", "旧记录", "保留原始判断", "observation", "", json.dumps(decision), digest))
    service = StockJournalService(path, connection_provider=lambda: market_db)
    migrated = service.get_entry(entry_id)["entry"]
    assert migrated["journal_date"] == "2026-10-31"
    assert migrated["created_at"] == "2026-10-31T23:50:00+08:00"
    assert migrated["body"] == "保留原始判断"
    assert service.calendar("2026-10")["days"][0]["count"] == 1
    assert service.create_entry({"id": entry_id, **canonical})["created"] is False
    assert service.create_entry({"id": entry_id, **canonical, "journal_date": "2026-10-31"})["created"] is False
    with pytest.raises(JournalConflict):
        service.create_entry({"id": entry_id, **canonical, "journal_date": "2026-11-01"})
    reopened = StockJournalService(path, connection_provider=lambda: market_db)
    assert reopened.get_entry(entry_id)["entry"] == migrated
    assert reopened.create_entry(body(journal_date="2026-11-01"))["entry"]["journal_date"] == "2026-11-01"


def test_fuzzy_stock_and_sector_filters_only_use_saved_associations(service, market_db):
    snapshot = service.capture_snapshot({"code": "600519"})["snapshot"]
    linked = service.create_entry(body(title="独立记录", body="经营观察", snapshot_ids=[snapshot["id"]]))["entry"]
    service.create_entry(body(title="只是正文提及", body="贵州茅台 600519 白酒"))
    assert service.list_entries(stock="茅台")["total"] == 1
    assert service.list_entries(stock="５１９")["entries"][0]["id"] == linked["id"]
    assert service.list_entries(stock="贵州 519")["total"] == 1
    assert service.list_entries(sector="白")["entries"][0]["id"] == linked["id"]
    assert service.list_entries(stock="平安")["total"] == 0
    market_db.execute("UPDATE quant_radar_stock_daily SET industry='未来新行业' WHERE code='600519'")
    market_db.execute("UPDATE hot_sector_board SET board_name='未来新概念'")
    assert service.list_entries(sector="白酒")["total"] == 1
    assert service.list_entries(sector="未来新")["total"] == 0
    assert service.list_entries(query="未来新")["total"] == 0


def test_general_search_tokens_can_match_distinct_fields_and_reviews(service):
    snapshot = service.capture_snapshot({"code": "600519"})["snapshot"]
    entry = service.create_entry(body(title="估值窗口", body="现金流仍需跟踪", journal_date="2026-11-09",
        snapshot_ids=[snapshot["id"]], decision={"thesis": "增长可持续", "evidence": "盈利逐季改善",
        "counterevidence": "订单转弱则放弃", "plan": "等待低估"}))["entry"]
    service.add_review(entry["id"], {"body": "管理层兑现了承诺", "process": "执行缓慢", "outcome": "超出预期"})
    for query in ("估值 现金流", "增长 盈利 订单 等待", "茅台 白酒 管理层", "执行 超出", "519 承诺"):
        result = service.list_entries(query=query)
        assert result["total"] == 1, query
        assert result["entries"][0]["id"] == entry["id"]
    assert service.list_entries(query="茅台 不存在的词")["total"] == 0
    assert service.list_entries(query="管理层", stock="519", sector="白", day="2026-11-09")["total"] == 1
    assert service.list_entries(query="管理层", stock="519", sector="银行", day="2026-11-09")["total"] == 0
    assert service.list_entries(query="管理层", stock="519", sector="白", day="2026-11-10")["total"] == 0


def test_search_is_case_insensitive_and_normalizes_full_width_text(service, monkeypatch):
    service._quote_provider = lambda _: {"600519": {"name": "*ＳＴ海能", "price": 10,
        "quote_date": "2026-11-10", "source": "provider"}}
    monkeypatch.setattr(service, "_sector", lambda *_: {"name": "ＡＩ算力", "boards": [
        {"name": "ＨＢＭ产业链", "source": "fixture", "as_of": "2026-11-09"}]})
    snapshot = service.capture_snapshot({"code": "600519"})["snapshot"]
    entry = service.create_entry(body(title="ＧＲＯＷＴＨ观察", body="Margin 改善", snapshot_ids=[snapshot["id"]]))["entry"]
    assert service.list_entries(query="ｇｒｏｗｔｈ　ｍａｒｇｉｎ\nＨＢＭ")["entries"][0]["id"] == entry["id"]
    assert service.list_entries(stock="st海", sector="ai")["total"] == 1
    assert service.list_entries(sector="hbm")["total"] == 1
    assert service.list_entries(query="ＳＴ ６００５１９")["total"] == 1


def test_json_keys_and_market_metadata_do_not_create_false_search_matches(service):
    snapshot = service.capture_snapshot({"code": "600519"})["snapshot"]
    service.create_entry(body(body="一段没有元数据的记录", decision={"thesis": "增长", "confidence": "high"},
                              snapshot_ids=[snapshot["id"]]))
    for query in ("thesis", "counterevidence", "confidence", "plan", "source", "captured_at",
                  "market_daily", "quant_radar_stock_daily", "MACD", "high"):
        assert service.list_entries(query=query)["total"] == 0, query
    assert service.list_entries(sector="source")["total"] == 0
    assert service.list_entries(query="增长")["total"] == 1


def test_search_wildcards_are_literal_and_parameters_cannot_change_sql(service, monkeypatch):
    monkeypatch.setattr(service, "_sector", lambda *_: {"name": "主题_50%", "boards": []})
    snapshot = service.capture_snapshot({"code": "600519", "name": "A_股"})["snapshot"]
    entry = service.create_entry(body(body="目标 A_10%", snapshot_ids=[snapshot["id"]]))["entry"]
    service.create_entry(body(body="目标 Ax100"))
    for query in ("%", "_", "a_10%"):
        assert service.list_entries(query=query)["total"] == 1
    assert service.list_entries(sector="50%")["entries"][0]["id"] == entry["id"]
    assert service.list_entries(sector="50_")["total"] == 0
    assert service.list_entries(stock="A_")["total"] == 1
    assert service.list_entries(query="' OR 1=1 --")["total"] == 0


def test_combined_search_pagination_has_correct_totals_and_exact_code_remains_supported(service):
    snapshot = service.capture_snapshot({"code": "600519"})["snapshot"]
    saved = []
    for index in range(4):
        saved.append(service.create_entry(body(title=f"观察 {index}", body="经营改善",
            journal_date="2026-11-09", snapshot_ids=[snapshot["id"]]))["entry"]["id"])
    service.create_entry(body(body="经营恶化", journal_date="2026-11-09", snapshot_ids=[snapshot["id"]]))
    service.create_entry(body(body="经营改善", journal_date="2026-11-10", snapshot_ids=[snapshot["id"]]))
    filters = {"query": "经营 改善", "stock": "519", "sector": "白酒", "day": "2026-11-09", "code": "600519"}
    first = service.list_entries(**filters, limit=2)
    second = service.list_entries(**filters, limit=2, offset=2)
    assert first["total"] == second["total"] == 4
    assert first["has_more"] and not second["has_more"]
    assert [e["id"] for e in first["entries"] + second["entries"]] == list(reversed(saved))
    assert service.list_entries(code="SH600519")["total"] == 6
    with pytest.raises(ValueError):
        service.list_entries(code="519")
    assert service.list_entries(**{**filters, "stock": "000001"})["total"] == 0


def test_searches_legacy_string_board_names_without_matching_unrelated_snapshot_fields(service, monkeypatch):
    monkeypatch.setattr(service, "_sector", lambda *_: {"name": "", "boards": ["新能源产业链"]})
    snapshot = service.capture_snapshot({"code": "000099"})["snapshot"]
    service.create_entry(body(body="只记录观察", snapshot_ids=[snapshot["id"]]))
    assert service.list_entries(sector="能源")["total"] == 1
    assert service.list_entries(query="产业链")["total"] == 1
    assert service.list_entries(sector="boards")["total"] == 0


@pytest.mark.parametrize("filters", [{"stock": 123}, {"sector": []}, {"stock": "x" * 101}, {"sector": "x" * 101}])
def test_fuzzy_filters_validate_type_and_length(service, filters):
    with pytest.raises(ValueError):
        service.list_entries(**filters)
