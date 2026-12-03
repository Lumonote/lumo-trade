"""Native HTTP routes for the local stock journal."""
import logging
import sqlite3

from webui.services.stock_journal_service import JournalConflict, JournalNotFound

logger = logging.getLogger(__name__)


def register_stock_journal_routes(native_get, native_post, json_response, query_value,
                                 path_param, request_json, service):
    def respond(operation, *args, **kwargs):
        try:
            current_service = service() if callable(service) else service
            return json_response(getattr(current_service, operation)(*args, **kwargs))
        except JournalNotFound as exc:
            return json_response({"error": str(exc)}, status_code=404)
        except JournalConflict as exc:
            return json_response({"error": str(exc)}, status_code=409)
        except (ValueError, TypeError) as exc:
            return json_response({"error": str(exc)}, status_code=400)
        except (sqlite3.Error, OSError):
            logger.exception("Stock journal storage unavailable")
            return json_response({"error": "日记存储暂不可用，请保留草稿后重试。"}, status_code=503)

    @native_get("/api/stock-journal/stocks")
    def journal_stocks(request):
        return respond("search_stocks", query_value(request, "q", ""), query_value(request, "limit", 12))

    @native_post("/api/stock-journal/snapshots")
    def journal_snapshot(request):
        return respond("capture_snapshot", request_json(request))

    @native_get("/api/stock-journal/entries")
    def journal_entries(request):
        return respond("list_entries", query_value(request, "q", ""), query_value(request, "code", ""),
                       query_value(request, "limit", 100), query_value(request, "offset", 0),
                       query_value(request, "day", ""), query_value(request, "stock", ""),
                       query_value(request, "sector", ""))

    @native_get("/api/stock-journal/calendar")
    def journal_calendar(request):
        return respond("calendar", query_value(request, "month", ""))

    @native_post("/api/stock-journal/entries")
    def journal_create(request):
        return respond("create_entry", request_json(request))

    @native_get("/api/stock-journal/entries/:entry_id")
    def journal_entry(request, entry_id=None):
        return respond("get_entry", path_param(request, "entry_id", entry_id))

    @native_post("/api/stock-journal/entries/:entry_id/reviews")
    def journal_review(request, entry_id=None):
        return respond("add_review", path_param(request, "entry_id", entry_id), request_json(request))
