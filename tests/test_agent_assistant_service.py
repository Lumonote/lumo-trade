from __future__ import annotations

import json
import sqlite3

from webui.services import agent_assistant_service as assistant


def _market_db(path):
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE market_daily (ts_code TEXT, trade_date TEXT, close REAL, pct_chg REAL)"
    )
    connection.executemany(
        "INSERT INTO market_daily VALUES (?, ?, ?, ?)",
        [
            ("000001.SH", "2026-06-01", 3900.0, 0.2),
            ("000001.SH", "2026-06-02", 3910.0, 0.25),
        ],
    )
    connection.commit()
    connection.close()


def test_query_uses_latest_local_date_and_returns_source_evidence(monkeypatch, tmp_path):
    db = tmp_path / "market.sqlite"
    _market_db(db)
    monkeypatch.setattr(assistant, "_database_path", lambda: db)
    monkeypatch.setattr(assistant, "_enabled_models", lambda: ["provider/model"])
    calls = iter([
        (True, json.dumps({
            "calls": [{
                "skill": "market-overview-query",
                "function": "index_daily",
                "arguments": {},
            }],
            "clarification": "",
        })),
        (True, "最近已收录的指数快照是 2026-06-02。"),
    ])
    monkeypatch.setattr(assistant, "_call_llm", lambda _prompt, _model: next(calls))

    payload, status = assistant.query_assistant({
        "question": "最近一个交易日的指数情况如何？",
        "scope": "page",
        "page": "market_health",
    })

    assert status == 200
    assert payload["answer"] == "最近已收录的指数快照是 2026-06-02。"
    assert payload["evidence"][0]["as_of"] == {"date": "2026-06-02"}
    assert payload["evidence"][0]["source"] == "market_daily"
    assert payload["evidence"][0]["status"] == "ok"


def test_latest_query_ignores_empty_date_argument(monkeypatch, tmp_path):
    db = tmp_path / "market.sqlite"
    _market_db(db)
    monkeypatch.setattr(assistant, "_database_path", lambda: db)
    monkeypatch.setattr(assistant, "_enabled_models", lambda: ["provider/model"])
    calls = iter([
        (True, json.dumps({
            "calls": [{
                "skill": "market-overview-query",
                "function": "index_daily",
                "arguments": {"date": ""},
            }],
            "clarification": "",
        })),
        (True, "最近已收录的指数快照是 2026-06-02。"),
    ])
    monkeypatch.setattr(assistant, "_call_llm", lambda _prompt, _model: next(calls))

    payload, status = assistant.query_assistant({"question": "最近一个交易日的大盘情况如何？"})

    assert status == 200
    assert payload["evidence"][0]["as_of"] == {"date": "2026-06-02"}


def test_current_menu_rejects_tool_outside_page_skill_allowlist(monkeypatch, tmp_path):
    monkeypatch.setattr(assistant, "_database_path", lambda: tmp_path / "unused.sqlite")
    monkeypatch.setattr(assistant, "_enabled_models", lambda: ["provider/model"])
    monkeypatch.setattr(assistant, "_call_llm", lambda _prompt, _model: (
        True,
        json.dumps({"calls": [{
            "skill": "stock-research-query",
            "function": "financial_statements",
            "arguments": {"code": "600519"},
        }], "clarification": ""}),
    ))

    payload, status = assistant.query_assistant({
        "question": "查贵州茅台财报",
        "scope": "page",
        "page": "market_cloud",
    })

    assert status == 422
    assert "未授权" in payload["error"]


def test_short_term_panel_area_restricts_page_skills(monkeypatch, tmp_path):
    prompts = []
    monkeypatch.setattr(assistant, "_database_path", lambda: tmp_path / "unused.sqlite")
    monkeypatch.setattr(assistant, "_enabled_models", lambda: ["provider/model"])
    def fake_llm(prompt, _model):
        prompts.append(prompt)
        return True, json.dumps({"calls": [{
            "skill": "market-overview-query",
            "function": "index_daily",
            "arguments": {},
        }], "clarification": ""})

    monkeypatch.setattr(assistant, "_call_llm", fake_llm)

    payload, status = assistant.query_assistant({
        "question": "这个板块的指数最近如何？",
        "scope": "page",
        "page": "short_term",
        "area": "sector_radar",
    })

    assert status == 422
    assert "未授权" in payload["error"]
    assert '"data-provenance-query"' in prompts[0]
    assert '"market-overview-query"' not in prompts[0]
    assert payload["page"]["area"]["id"] == "sector_radar"


def test_selected_stock_area_allows_only_stock_research_and_provenance(monkeypatch, tmp_path):
    prompts = []
    monkeypatch.setattr(assistant, "_database_path", lambda: tmp_path / "unused.sqlite")
    monkeypatch.setattr(assistant, "_enabled_models", lambda: ["provider/model"])
    monkeypatch.setitem(
        assistant.REGISTRY["stock-research-query"],
        "financial_statements",
        lambda _args: {
            "skill": "stock-research-query",
            "function": "financial_statements",
            "status": "no_data",
            "data_nature": "not_available",
            "as_of": {},
            "source": "financial_statement",
            "coverage": {"rows": 0},
            "data": [],
            "limitations": [],
        },
    )
    replies = iter([
        (True, json.dumps({"calls": [{
            "skill": "stock-research-query",
            "function": "financial_statements",
            "arguments": {"code": "600519"},
        }], "clarification": ""})),
        (True, "本地尚无该股票财报缓存。"),
    ])

    def fake_llm(prompt, _model):
        prompts.append(prompt)
        return next(replies)

    monkeypatch.setattr(assistant, "_call_llm", fake_llm)

    payload, status = assistant.query_assistant({
        "question": "查看这只股票的财报",
        "scope": "page",
        "page": "short_term",
        "area": "stock_detail",
        "filters": {"code": "600519", "date": "2026-06-02"},
    })

    assert status == 200
    assert payload["page"]["filters"] == {"code": "600519", "date": "2026-06-02"}
    assert '"stock-research-query"' in prompts[0]
    assert '"market-overview-query"' not in prompts[0]
    assert '"capital-flow-query"' not in prompts[0]


def test_stock_area_does_not_grant_research_for_invalid_code(monkeypatch, tmp_path):
    prompts = []
    monkeypatch.setattr(assistant, "_database_path", lambda: tmp_path / "unused.sqlite")
    monkeypatch.setattr(assistant, "_enabled_models", lambda: ["provider/model"])

    def fake_llm(prompt, _model):
        prompts.append(prompt)
        return True, json.dumps({"calls": [{
            "skill": "stock-research-query",
            "function": "financial_statements",
            "arguments": {"code": "600519"},
        }], "clarification": ""})

    monkeypatch.setattr(assistant, "_call_llm", fake_llm)

    payload, status = assistant.query_assistant({
        "question": "查这只股票的财报",
        "scope": "page",
        "page": "short_term",
        "area": "stock_detail",
        "filters": {"code": "不是股票代码"},
    })

    assert status == 422
    assert "未授权" in payload["error"]
    assert '"stock-research-query"' not in prompts[0]


def test_desktop_stock_modal_is_limited_to_selected_stock(monkeypatch, tmp_path):
    prompts = []
    monkeypatch.setattr(assistant, "_database_path", lambda: tmp_path / "unused.sqlite")
    monkeypatch.setattr(assistant, "_enabled_models", lambda: ["provider/model"])
    def fake_llm(prompt, _model):
        prompts.append(prompt)
        return True, json.dumps({"calls": [{
            "skill": "market-overview-query",
            "function": "market_breadth",
            "arguments": {},
        }], "clarification": ""})

    monkeypatch.setattr(assistant, "_call_llm", fake_llm)

    payload, status = assistant.query_assistant({
        "question": "当前市场宽度如何？",
        "scope": "page",
        "page": "features",
        "area": "stock_context",
        "filters": {"code": "600519", "section": "trend"},
    })

    assert status == 422
    assert "未授权" in payload["error"]
    assert '"stock-research-query"' in prompts[0]
    assert '"market-overview-query"' not in prompts[0]


def test_unknown_area_keeps_existing_page_allowlist(monkeypatch, tmp_path):
    prompts = []
    monkeypatch.setattr(assistant, "_database_path", lambda: tmp_path / "unused.sqlite")
    monkeypatch.setattr(assistant, "_enabled_models", lambda: ["provider/model"])
    def fake_llm(prompt, _model):
        prompts.append(prompt)
        return True, json.dumps({"calls": [], "clarification": "超出范围"})

    monkeypatch.setattr(assistant, "_call_llm", fake_llm)

    payload, status = assistant.query_assistant({
        "question": "指数如何？",
        "scope": "page",
        "page": "market_health",
        "area": "not-registered",
    })

    assert status == 200
    assert '"market-overview-query"' in prompts[0]


def test_all_scope_allows_registered_tools_from_other_menus(monkeypatch, tmp_path):
    monkeypatch.setattr(assistant, "_database_path", lambda: tmp_path / "unused.sqlite")
    monkeypatch.setattr(assistant, "_enabled_models", lambda: ["provider/model"])
    monkeypatch.setitem(
        assistant.REGISTRY["stock-research-query"],
        "financial_statements",
        lambda _args: {
            "skill": "stock-research-query",
            "function": "financial_statements",
            "status": "no_data",
            "data_nature": "not_available",
            "as_of": {},
            "source": "financial_statement",
            "coverage": {"rows": 0},
            "data": [],
            "limitations": ["本地无财报行"],
        },
    )
    replies = iter([
        (True, json.dumps({"calls": [{
            "skill": "stock-research-query",
            "function": "financial_statements",
            "arguments": {"code": "600519"},
        }], "clarification": ""})),
        (True, "本地尚无该股票财报缓存。"),
    ])
    monkeypatch.setattr(assistant, "_call_llm", lambda _prompt, _model: next(replies))

    payload, status = assistant.query_assistant({
        "question": "查看财报",
        "scope": "all",
        "page": "market_cloud",
    })

    assert status == 200
    assert payload["scope"] == "all"
    assert payload["evidence"][0]["source"] == "financial_statement"


def test_query_requires_enabled_model_with_api_key(monkeypatch):
    monkeypatch.setattr(assistant, "_enabled_models", lambda: [])

    payload, status = assistant.query_assistant({"question": "数据最新到哪天？"})

    assert status == 503
    assert payload["success"] is False
    assert "API Key" in payload["error"]


def test_argument_normalization_rejects_invalid_statement_type(tmp_path):
    try:
        assistant._normalize_arguments(
            "stock-research-query",
            "financial_statements",
            {"code": "600519", "statement_type": "drop table"},
            tmp_path / "unused.sqlite",
        )
    except ValueError as exc:
        assert "statement_type" in str(exc)
    else:
        raise AssertionError("invalid statement type should be rejected")
