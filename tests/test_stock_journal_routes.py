from uuid import uuid4

from webui.routes.stock_journal_routes import register_stock_journal_routes
from tests.test_stock_journal_service import body, market_db, service  # noqa: F401


def routes(service):
    handlers = {}
    def register(method):
        def decorator(path):
            def keep(handler):
                handlers[(method, path)] = handler
                return handler
            return keep
        return decorator
    register_stock_journal_routes(register("GET"), register("POST"),
        lambda payload, status_code=200: (payload, status_code),
        lambda request, key, default=None: request.get(key, default),
        lambda request, key, fallback=None: fallback or request.get(key),
        lambda request: request, lambda: service)
    return handlers


def test_route_contract_create_get_review_and_search(service):
    api = routes(service)
    prefix = "/api/stock-journal"
    snapshot, status = api[("POST", prefix + "/snapshots")]({"code": "600519"})
    assert status == 200
    entry, status = api[("POST", prefix + "/entries")](body(snapshot_ids=[snapshot["snapshot"]["id"]]))
    assert status == 200
    entry_id = entry["entry"]["id"]
    detail, status = api[("GET", prefix + "/entries/:entry_id")]({}, entry_id)
    assert detail["entry"]["id"] == entry_id
    result, status = api[("POST", prefix + "/entries/:entry_id/reviews")]({"body": "事后新增反证"}, entry_id)
    assert result["entry"]["reviews"][0]["body"] == "事后新增反证"
    result, status = api[("GET", prefix + "/stocks")]({"q": "600519"})
    assert result["stocks"][0]["code"] == "600519"
    assert api[("GET", prefix + "/entries")]({})[0]["total"] == 1


def test_validation_notfound_and_conflict_have_distinct_statuses(service):
    api = routes(service)
    create = api[("POST", "/api/stock-journal/entries")]
    assert create({})[1] == 400
    assert api[("GET", "/api/stock-journal/entries/:entry_id")]({}, str(uuid4()))[1] == 404
    payload = body()
    assert create(payload)[1] == 200
    assert create(payload)[1] == 200
    assert create({**payload, "body": "覆盖历史"})[1] == 409
    assert api[("POST", "/api/stock-journal/snapshots")]({"code": "../bad"})[1] == 400


def test_storage_failure_is_explicit_not_empty_list(service, monkeypatch):
    import sqlite3
    def fail(*args):
        raise sqlite3.OperationalError("disk is full")
    monkeypatch.setattr(service, "list_entries", fail)
    payload, status = routes(service)[("GET", "/api/stock-journal/entries")]({})
    assert status == 503
    assert "error" in payload and "entries" not in payload


def test_calendar_and_day_filter_routes(service):
    api = routes(service)
    create = api[("POST", "/api/stock-journal/entries")]
    entry = create(body(journal_date="2026-10-31"))[0]["entry"]
    create(body(journal_date="2026-11-01"))
    calendar = api[("GET", "/api/stock-journal/calendar")]
    payload, status = calendar({"month": "2026-10"})
    assert status == 200
    assert payload["days"][0]["entries"][0]["id"] == entry["id"]
    listing = api[("GET", "/api/stock-journal/entries")]
    assert listing({"day": "2026-10-31"})[0]["total"] == 1
    assert listing({"day": "2026-10-31"})[0]["entries"][0]["journal_date"] == "2026-10-31"
    assert listing({"day": "2026-02-30"})[1] == 400
    assert calendar({"month": "2026-13"})[1] == 400
    assert create(body(journal_date="2026-02-30"))[1] == 400


def test_stock_sector_and_general_fuzzy_search_route_contract(service):
    api = routes(service)
    snapshot = api[("POST", "/api/stock-journal/snapshots")]({"code": "600519"})[0]["snapshot"]
    create = api[("POST", "/api/stock-journal/entries")]
    entry = create(body(body="经营改善", journal_date="2026-11-09", snapshot_ids=[snapshot["id"]]))[0]["entry"]
    api[("POST", "/api/stock-journal/entries/:entry_id/reviews")]({"body": "利润验证"}, entry["id"])
    create(body(body="不同的一天", journal_date="2026-11-10", snapshot_ids=[snapshot["id"]]))
    listing = api[("GET", "/api/stock-journal/entries")]
    result, status = listing({"stock": "５１９", "sector": "白", "q": "经营 利润", "day": "2026-11-09", "limit": "1", "offset": "0"})
    assert status == 200
    assert result["total"] == 1 and not result["has_more"]
    assert result["entries"][0]["id"] == entry["id"]
    assert listing({"stock": "茅台", "sector": "银行"})[0]["total"] == 0
    assert listing({"stock": "519"})[0]["total"] == 2
    assert listing({"code": "519"})[1] == 400
    assert listing({"sector": "x" * 101})[1] == 400
