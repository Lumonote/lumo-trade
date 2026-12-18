import importlib
import sys

import pytest


@pytest.fixture()
def robyn_module(tmp_path, monkeypatch):
    monkeypatch.setenv("KRONOS_USER_DIR", str(tmp_path))
    sys.modules.pop("webui.robyn_app", None)
    sys.modules.pop("webui.core", None)
    module = importlib.import_module("webui.robyn_app")
    yield module
    sys.modules.pop("webui.robyn_app", None)
    sys.modules.pop("webui.core", None)


def test_robyn_route_manifest_contains_native_routes(robyn_module):
    manifest = {
        (route["method"], route["route"])
        for route in robyn_module.get_route_manifest()
    }
    native_manifest = {
        (route["method"], route["route"])
        for route in robyn_module.get_native_route_manifest()
    }

    expected_native = {
        ("GET", "/"),
        ("GET", "/desktop"),
        ("GET", "/api/jobs"),
        ("GET", "/api/stock-kline/:stock_code"),
        ("GET", "/api/stock-context/:stock_code"),
        ("POST", "/api/opportunity-discovery/start"),
        ("GET", "/api/opportunity/horizons"),
        ("POST", "/api/batch-analysis/start"),
        ("POST", "/api/pattern-search/match"),
        ("POST", "/api/pattern-search/refresh"),
        ("POST", "/api/agent/query"),
        ("GET", "/api/trading-clients"),
        ("GET", "/api/snapshot"),
        ("GET", "/api/settings"),
        ("POST", "/api/settings/llm"),
        ("POST", "/api/settings/tushare"),
        ("POST", "/api/predict"),
        ("POST", "/api/load-model"),
    }
    assert expected_native <= manifest
    assert expected_native <= native_manifest
    assert manifest == native_manifest


def test_settings_shows_local_release_before_checking_github(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    monkeypatch.setenv("KRONOS_RELEASE_VERSION", "v3.4.5")
    with TestClient(robyn_module.app) as client:
        page = client.get("/desktop/settings")
    assert page.status_code == 200
    assert 'id="appUpdateCurrentVersion">v3.4.5</strong>' in page.text
    assert "appUpdateBundleVersion" not in page.text


def test_agent_query_api_and_llm_gated_page_panel(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    service = robyn_module.agent_assistant_service
    monkeypatch.setattr(service, "assistant_status", lambda: {"enabled": True, "model": "provider/model"})
    monkeypatch.setattr(service, "query_assistant", lambda payload: ({
        "success": True,
        "answer": "已读取当前菜单数据。",
        "echo": payload.get("question"),
    }, 200))

    with TestClient(robyn_module.app) as client:
        page = client.get("/desktop/market_health")
        response = client.post("/api/agent/query", json_data={"question": "查看市场数据"})

    assert page.status_code == 200
    assert "业务数据问答" in page.text
    assert "/static/lumo_agent_assistant.js" in page.text
    assert response.status_code == 200
    assert response.json()["echo"] == "查看市场数据"


def test_paper_report_recovery_match_and_local_pet_query(robyn_module, tmp_path, monkeypatch):
    from datetime import datetime
    from robyn.testing import TestClient
    from data_store import connection
    core = robyn_module.webui_core
    monkeypatch.setenv("KRONOS_SQLITE_PATH", str(tmp_path / "follow.sqlite"))
    connection.reset_for_testing()
    now = [datetime(2026, 6, 4, 16, 30)]
    monkeypatch.setattr(core.PAPER_TRADING_SERVICE, "_now_fn", lambda: now[0])
    monkeypatch.setattr(core.AUTO_FOLLOW_SERVICE, "_now_fn", lambda: now[0])
    monkeypatch.setattr(core.PAPER_TRADING_SERVICE, "_quote_provider", lambda _: {})
    monkeypatch.setattr(core, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(robyn_module.agent_assistant_service, "_enabled_models", lambda: pytest.fail("台账留在本地"))
    def history(code, period, limit):
        assert (code, period) == ("600027", "1d")
        return [{"date": "2026-06-05", "open": 10, "close": 11, "low": 9, "high": 12, "volume": 20000}], "sqlite:sina", None
    monkeypatch.setattr(core.STOCK_KLINE_SERVICE, "history", history)
    report = tmp_path / "opportunity_top10_20260604_160000.md"
    try:
        with TestClient(robyn_module.app) as client:
            config = {"enabled": True, "min_score": 78, "per_stock_amount": 20000}
            (tmp_path / "opportunity_top10_20260603_160000.md").write_text(
                "|1|600002|旧榜|88|【入选原因】样本|", encoding="utf-8")
            assert client.post("/api/settings/auto-follow", json_data=config).json()["follow"] is None
            report.write_text("# 本日榜单", encoding="utf-8")
            report.with_suffix(".signals.json").write_text(
                '[{"code":"600027","name":"样本","total_score":82},{"code":"600000","total_score":63}]',
                encoding="utf-8")
            assert core.follow_opportunity_report()["placed"] == 1
            assert client.post("/api/paper/match", json_data={}).json()["placed"] == 0
            assert client.get("/api/paper/auto-follow").json()["counts"] == {"pending": 1}
            ask = {"question": "为什么自动跟单还没买入？", "scope": "page", "page": "paper_trading"}
            assert "等待下一交易日开盘" in client.post("/api/agent/query", json_data=ask).json()["answer"]
            now[0] = datetime(2026, 6, 5, 9, 31)
            assert core.run_paper_matching()["filled_count"] == 1
            assert client.post("/api/paper/match", json_data={}).json()["filled_count"] == 0
            assert client.get("/api/paper/auto-follow").json()["counts"] == {"holding": 1}
            assert client.get("/api/paper/positions").json()["positions"][0]["qty"] == 2000
            assert client.get("/api/paper/trades").json()["trades"][0]["price"] == 10
            for question, expected in [("我的持仓", "2000 股"), ("成交记录", "成交价 10.00"),
                                       ("帮我清仓", "手动确认"), ("我的委托", "0 条")]:
                ask["question"] = question
                assert expected in client.post("/api/agent/query", json_data=ask).json()["answer"]
            assert len(client.get("/api/paper/trades").json()["trades"]) == 1
    finally:
        connection.reset_for_testing()


def test_paper_screen_settings_and_close_trigger(robyn_module, isolated_price_db, monkeypatch):
    from datetime import datetime
    from robyn.testing import TestClient
    from data_store import screener_history
    from tests.screener_research_fixture import seed_market

    core = robyn_module.webui_core
    dates = seed_market(isolated_price_db, size=8)
    now = [datetime.fromisoformat(dates[-1] + "T14:00")]
    monkeypatch.setattr(screener_history, "MIN_MARKET", 8)
    monkeypatch.setattr(core.PAPER_TRADING_SERVICE, "_now_fn", lambda: now[0])
    monkeypatch.setattr(core.AUTO_FOLLOW_SERVICE, "_now_fn", lambda: now[0])
    monkeypatch.setattr(core.PAPER_TRADING_SERVICE, "_quote_provider", lambda _: {})
    monkeypatch.setattr(core, "_paper_eod_market_env", lambda: None)
    monkeypatch.setattr(core, "_latest_primary_opportunity_reports", lambda **kw: pytest.fail("机会榜已关闭"))
    path = "/api/settings/auto-follow"
    with TestClient(robyn_module.app) as client:
        settings = dict(enabled=True, opportunity_enabled=False, screener_enabled=True,
                        conditions={"market": {"price_max": 5}})
        assert client.post(path, json_data=settings).json()["screens"]["placed"] == 0
        conditions = {"flow": {"main_net_min": 4006}}
        cfg = client.post(path, json_data={"conditions": conditions}).json()["auto_follow"]
        assert cfg["conditions"] == conditions  # 已移除价格条件
        for invalid in ({"conditions": {}}, {"screen_limit": 0}, {"screen_limit": 21},
                        {"screener_enabled": False}, {"portfolio_enabled": True, "portfolio_id": "missing"}):
            assert client.post(path, json_data=invalid).status_code == 400
        assert core.CONFIGURATION_SERVICE.load_auto_follow_config() == cfg
        assert not core.PAPER_TRADING_SERVICE.orders()
        now[0] = now[0].replace(hour=16)
        assert core.run_paper_eod(dates[-2])["historical"]
        assert not core.PAPER_TRADING_SERVICE.orders()
        assert core.run_paper_eod()["screens"]["placed"] == 2
        assert client.post("/api/paper/match", json_data={}).json()["placed"] == 0
        assert client.get("/api/paper/auto-follow").json()["counts"] == {"pending": 2}
        ask = {"question": "为什么自动跟单还没买入？", "scope": "page", "page": "paper_trading"}
        answer = client.post("/api/agent/query", json_data=ask).json()["answer"]
        assert "条件选股" in answer and "机会榜" not in answer


def test_watchlist_storage_error_is_not_a_successful_empty_response(robyn_module):
    from robyn.testing import TestClient

    service = robyn_module.webui_core.WATCHLIST_SERVICE
    service.store_path.write_text('{"items": [')
    original = service.store_path.read_bytes()
    with TestClient(robyn_module.app) as client:
        responses = [client.get("/api/watchlist"), client.get("/api/watchlist/alerts")]
        for action in ("add", "remove", "pin"):
            responses.append(client.post(f"/api/watchlist/{action}", json_data={"code": "600519"}))
    for response in responses:
        assert response.status_code == 503
        assert response.json()["error_code"] == "watchlist_storage_unavailable"
        assert "items" not in response.json()
    assert service.store_path.read_bytes() == original


def test_watchlist_api_recovers_saved_list_with_notice(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    service = robyn_module.webui_core.WATCHLIST_SERVICE
    monkeypatch.setattr(service, "quotes", lambda codes: {})
    monkeypatch.setattr(service, "_sector_info", lambda code: {})
    with TestClient(robyn_module.app) as client:
        assert client.post("/api/watchlist/add", json_data={"code": "600519", "name": "贵州茅台"}).status_code == 200
        assert client.post("/api/watchlist/pin", json_data={"code": "600519"}).status_code == 200
        service.store_path.write_text("damaged")
        response = client.get("/api/watchlist")
    assert response.status_code == 200
    assert response.json()["items"][0]["code"] == "600519"
    assert response.json()["items"][0]["pinned"] is True
    assert "备份恢复" in response.json()["storage_notice"]


def test_robyn_native_json_routes(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    monkeypatch.setattr(
        robyn_module.webui_core,
        "_get_stock_kline_payload",
        lambda code, period="daily", limit=120, start=None, end=None: (
            {
                "code": code,
                "name": "贵州茅台",
                "source": "test",
                "available": True,
                "records": [
                    {"date": "2026-01-01", "open": 1, "close": 1.2, "high": 1.3, "low": 0.9, "volume": 100},
                    {"date": "2026-01-02", "open": 1.2, "close": 1.1, "high": 1.4, "low": 1.0, "volume": 120},
                ],
            },
            None,
        ),
    )
    monkeypatch.setattr(
        robyn_module.webui_core.TRADING_CLIENT_SERVICE,
        "discover_clients",
        lambda refresh=False: {"platform": "test", "clients": [], "generated_at": "test"},
    )

    with TestClient(robyn_module.app) as client:
        jobs_response = client.get("/api/jobs")
        status_response = client.get("/api/model-status")
        models_response = client.get("/api/available-models")
        context_response = client.get("/api/stock-context/600519", query_params={"name": "贵州茅台"})
        match_response = client.post(
            "/api/pattern-search/match",
            json_data={"curve": [1, 2, 3]},
        )

    assert jobs_response.status_code == 200
    assert jobs_response.json() == {"jobs": []}
    assert status_response.status_code == 200
    assert "available" in status_response.json()
    assert models_response.status_code == 200
    assert "kronos-small" in models_response.json()["models"]
    assert context_response.status_code == 200
    assert context_response.json()["stock"]["code"] == "600519"
    assert match_response.status_code == 400
    assert "curve 必须" in match_response.json()["error"]


def test_robyn_native_template_static_and_path_params(robyn_module):
    from robyn.testing import TestClient

    with TestClient(robyn_module.app) as client:
        desktop_response = client.get("/desktop")
        missing_page_response = client.get("/desktop/missing")
        static_response = client.get("/static/lumo_desktop.css")
        bad_kline_response = client.get("/api/stock-kline/bad")
        bad_context_response = client.get("/api/stock-context/bad")
        missing_job_response = client.get("/api/jobs/missing")

    assert desktop_response.status_code == 200
    assert b"Lumo Trade" in desktop_response.content
    assert missing_page_response.status_code == 404
    assert static_response.status_code == 200
    assert b"app-shell" in static_response.content
    assert bad_kline_response.status_code == 400
    assert bad_kline_response.json() == {"error": "Invalid stock code"}
    assert bad_context_response.status_code == 400
    assert bad_context_response.json() == {"error": "Invalid stock code"}
    assert missing_job_response.status_code == 404
    assert missing_job_response.json() == {"error": "Job not found"}


def test_robyn_native_query_params(robyn_module):
    from robyn.testing import TestClient

    with TestClient(robyn_module.app) as client:
        stocks_response = client.get(
            "/api/pattern-search/stocks",
            query_params={"q": "", "limit": "2"},
        )
        trading_response = client.get(
            "/api/trading-clients",
            query_params={"refresh": "true"},
        )

    assert stocks_response.status_code == 200
    assert stocks_response.json() == {"stocks": [], "count": 0}
    assert trading_response.status_code == 200
    assert "clients" in trading_response.json()


def test_robyn_stock_dashboard_refresh_query_forces_market_refresh(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    seen = []

    def fake_dashboard(force_market_refresh=False):
        seen.append(force_market_refresh)
        return {"intelligence": {"eastmoney": {"concept_boards": []}}}

    monkeypatch.setattr(robyn_module.webui_core, "_build_market_dashboard", fake_dashboard)
    monkeypatch.setattr(robyn_module.webui_core, "_load_latest_opportunities", lambda: {})
    monkeypatch.setattr(robyn_module.webui_core, "_load_batch_summary", lambda: {})
    monkeypatch.setattr(robyn_module.webui_core, "_load_report_history", lambda: [])
    monkeypatch.setattr(robyn_module.webui_core, "_module_health", lambda: {})
    monkeypatch.setattr(robyn_module.webui_core, "_get_job_snapshot", lambda: [])

    with TestClient(robyn_module.app) as client:
        normal_response = client.get("/api/stock-dashboard")
        refresh_response = client.get("/api/stock-dashboard", query_params={"refresh": "1"})

    assert normal_response.status_code == 200
    assert refresh_response.status_code == 200
    assert seen == [False, True]


def test_robyn_native_job_start_validation(robyn_module):
    from robyn.testing import TestClient

    with TestClient(robyn_module.app) as client:
        bad_batch_response = client.post("/api/batch-analysis/start", json_data={})
        bad_trading_response = client.post("/api/trading-clients/open", json_data={})

    assert bad_batch_response.status_code == 400
    assert "stock code" in bad_batch_response.json()["error"]
    assert bad_trading_response.status_code == 400
    assert bad_trading_response.json() == {"success": False, "error": "参数不完整"}


def test_robyn_desktop_discovery_live_page(robyn_module):
    from robyn.testing import TestClient

    with TestClient(robyn_module.app) as client:
        resp = client.get("/desktop/discovery_live")

    assert resp.status_code == 200
    assert b'id="dlvRoot"' in resp.content


def test_robyn_markdown_report_served_with_utf8_charset(robyn_module):
    """.md 报告必须带 charset=utf-8(曾以 octet-stream 直出导致中文乱码)。"""
    from robyn.testing import TestClient

    results_dir = robyn_module.webui_core.RESULTS_DIR
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "opportunity_top10_test.md").write_text("# 测试报告\n中文内容", encoding="utf-8")

    with TestClient(robyn_module.app) as client:
        resp = client.get("/analysis-reports/results/opportunity_top10_test.md")

    assert resp.status_code == 200
    ctype = "".join(resp.headers.get("content-type") or resp.headers.get("Content-Type") or "")
    assert "charset=utf-8" in ctype.lower(), ctype
    assert "测试报告" in resp.text


def test_robyn_native_settings_routes(robyn_module):
    from robyn.testing import TestClient

    with TestClient(robyn_module.app) as client:
        settings_response = client.get("/api/settings")
        llm_response = client.post(
            "/api/settings/llm",
            json_data={"enabled_models": ["Provider/Model"], "api_keys": {"Provider": "sk-test"}},
        )
        tushare_response = client.post(
            "/api/settings/tushare",
            # 用真实形状的假 Token:占位值 12345678901234567890 会被
            # _looks_like_placeholder_token 判为未配置(configured=False),
            # 且历史上曾因环境泄漏被写进真实配置、清掉用户真 Token。
            json_data={"token": "f" * 40, "timeout": 45, "retry_count": 2},
        )

    assert settings_response.status_code == 200
    assert "llm" in settings_response.json()
    assert llm_response.status_code == 200
    assert llm_response.json()["success"] is True
    assert tushare_response.status_code == 200
    assert tushare_response.json()["settings"]["tushare"]["configured"] is True


def test_robyn_native_prediction_validation(robyn_module, tmp_path, monkeypatch):
    import pandas as pd
    from robyn.testing import TestClient
    from data_store import connection, price_bars_repo

    monkeypatch.setenv('KRONOS_SQLITE_PATH', str(tmp_path / 'prediction.sqlite'))
    monkeypatch.setattr(pd, 'read_csv', lambda *_args, **_kwargs: pytest.fail('runtime must not read CSV'))
    connection.reset_for_testing()
    source_id = 'sqlite:sina:sh600000:5m'

    def fill(code, period, *, end):
        assert (code, period) == ('600000', '5m')
        rows = [
            {'date': '2026-01-05 11:30:00', 'open': 1, 'high': 2, 'low': 0.5, 'close': 1.5, 'volume': 0},
            {'date': '2026-01-05 13:05:00', 'open': 1.5, 'high': 2.5, 'low': 1, 'close': 2},
            {'date': '2026-01-05 13:10:00', 'open': 2, 'high': 3, 'low': 1.5, 'close': 2.5, 'provisional': True},
        ]
        price_bars_repo.store('sina', 'sh600000', period, rows, end=end)
        return [], 'sqlite:sina', None

    monkeypatch.setattr(robyn_module.webui_core.STOCK_KLINE_SERVICE, 'history', fill)

    try:
        with TestClient(robyn_module.app) as client:
            loaded = client.post('/api/load-data', json_data={'file_path': 'sqlite:auto:600000:5m'})
            datasets = client.get('/api/data-files').json()
            csv_response = client.post('/api/load-data', json_data={'file_path': str(tmp_path / 'sample.csv')})
            missing_path_response = client.post('/api/predict', json_data={})
            not_loaded_response = client.post(
                '/api/predict', json_data={'file_path': source_id, 'lookback': 1, 'pred_len': 1},
            )
    finally:
        connection.reset_for_testing()

    assert loaded.status_code == 200
    info = loaded.json()['data_info']
    assert (info['dataset'], info['timeframe'], info['rows']) == (source_id, '5 分钟', 2)
    assert info['timestamps'] == ['2026-01-05T11:30:00', '2026-01-05T13:05:00']
    assert [dataset['path'] for dataset in datasets] == [source_id]
    assert csv_response.status_code == 400
    assert 'SQLite' in csv_response.json()['error']

    assert missing_path_response.status_code == 400
    assert missing_path_response.json() == {"error": "File path cannot be empty"}
    assert not_loaded_response.status_code == 400
    assert not_loaded_response.json() == {"error": "Kronos model not loaded, please load model first"}


def test_robyn_stock_analysis_suite_get(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    captured = {}

    class _StubSvc:
        def get_suite(self, code, name="", **kwargs):
            captured.update(kwargs)
            return {
                "success": True,
                "stock": {"code": code, "name": name, "market": "XSHE", "sector": "—"},
                "warnings": [],
            }

    monkeypatch.setattr(robyn_module.webui_core, "STOCK_SUITE_SERVICE", _StubSvc())
    monkeypatch.setattr(
        robyn_module.webui_core,
        "_latest_stock_quote",
        lambda _code: {"price": 66.66, "source": "tencent"},
    )

    client = TestClient(robyn_module.app)
    response = client.get("/api/stock-analysis-suite/000001?name=平安银行")
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["stock"]["code"] == "000001"
    assert body["stock"]["name"] == "平安银行"
    assert captured["current_price"] == 66.66


def test_robyn_stock_analysis_suite_capital_rankings_get(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    class _StubSvc:
        def get_capital_rankings(self, code, **kwargs):
            return {
                "success": True,
                "capital_rankings": {
                    "code": code,
                    "days": kwargs.get("days"),
                    "start_date": kwargs.get("start_date"),
                    "end_date": kwargs.get("end_date"),
                },
            }

    monkeypatch.setattr(robyn_module.webui_core, "STOCK_SUITE_SERVICE", _StubSvc())

    client = TestClient(robyn_module.app)
    response = client.get(
        "/api/stock-capital-rankings/000001"
        "?days=20&start_date=2026-06-01&end_date=2026-06-04"
    )
    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["capital_rankings"] == {
        "code": "000001",
        "days": 20,
        "start_date": "2026-06-01",
        "end_date": "2026-06-04",
    }


def test_robyn_stock_analysis_suite_invalid_code(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    class _ErrSvc:
        def get_suite(self, code, name="", **_kwargs):
            raise ValueError(f"invalid stock code: {code!r}")

    monkeypatch.setattr(robyn_module.webui_core, "STOCK_SUITE_SERVICE", _ErrSvc())
    client = TestClient(robyn_module.app)
    response = client.get("/api/stock-analysis-suite/INVALID")
    assert response.status_code == 400
    body = response.json()
    assert body["success"] is False
    assert "invalid" in body["error"]


def test_robyn_stock_analysis_suite_ai_post_success(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    captured = {}

    class _StubSvc:
        def trigger_ai_interpretation(self, code, name="", model_full_key=None, force_refresh=False):
            captured["code"] = code
            captured["name"] = name
            captured["model_full_key"] = model_full_key
            captured["force_refresh"] = force_refresh
            return {
                "success": True,
                "status": "ready",
                "report": "## 1. 核心定性\n平安银行...",
                "token_usage": 3651,
                "generated_at": "2026-05-23T14:32:05",
                "cached_path": "reports/stock_suite/000001_20260523_143205.md",
            }

    monkeypatch.setattr(robyn_module.webui_core, "STOCK_SUITE_SERVICE", _StubSvc())

    with TestClient(robyn_module.app) as client:
        response = client.post(
            "/api/stock-analysis-suite/000001/ai",
            json_data={"name": "平安银行", "force_refresh": True, "model_full_key": "DeepSeek/v3"},
        )

    assert response.status_code == 200
    body = response.json()
    assert body["success"] is True
    assert body["status"] == "ready"
    assert body["token_usage"] == 3651
    assert captured == {
        "code": "000001",
        "name": "平安银行",
        "model_full_key": "DeepSeek/v3",
        "force_refresh": True,
    }


def test_robyn_stock_analysis_suite_ai_post_invalid_code(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    class _ErrSvc:
        def trigger_ai_interpretation(self, code, name="", model_full_key=None, force_refresh=False):
            raise ValueError(f"invalid stock code: {code!r}")

    monkeypatch.setattr(robyn_module.webui_core, "STOCK_SUITE_SERVICE", _ErrSvc())

    with TestClient(robyn_module.app) as client:
        response = client.post(
            "/api/stock-analysis-suite/INVALID/ai",
            json_data={},
        )

    assert response.status_code == 400
    body = response.json()
    assert body["success"] is False
    assert "invalid" in body["error"]


def test_diagnostics_data_sources_returns_summary(robyn_module, tmp_path, monkeypatch):
    """/api/diagnostics/data-sources 返回最近 24h sync_log 摘要。"""
    from robyn.testing import TestClient

    monkeypatch.setenv("KRONOS_SQLITE_PATH", str(tmp_path / "diag.sqlite"))
    from data_store import connection, sync_log_repo

    connection.reset_for_testing()
    try:
        import datetime as _dt
        now = _dt.datetime.now()
        recent = (now - _dt.timedelta(hours=1)).isoformat(timespec="seconds")
        recent2 = (now - _dt.timedelta(hours=2)).isoformat(timespec="seconds")
        sync_log_repo.append("lhb", "000001.SZ", recent, "ok", rows=42)
        sync_log_repo.append("hsgt", "", recent2, "failed", error="429")

        with TestClient(robyn_module.app) as client:
            response = client.get("/api/diagnostics/data-sources")

        assert response.status_code == 200
        body = response.json()
        assert "lhb" in body
        assert body["lhb"]["ok"] == 1
        assert "hsgt" in body
        assert body["hsgt"]["failed"] == 1
    finally:
        connection.reset_for_testing()


def test_panel_overlay_endpoint_returns_overlay(robyn_module, monkeypatch):
    """POST /…/panel-overlay 返回 {success, overlay, merged_panel}。service 层 stub（经 robyn_module.webui_core）。"""
    from robyn.testing import TestClient

    fake = {
        "success": True,
        "overlay": {"reviewed": True, "tier": "deep", "data_status": "fresh",
                    "great_divide_override": {"punchline": "多头占优"}, "risks": ["x"],
                    "panel_insights": {}, "buy_zones": {"value": [], "growth": [],
                    "technical": [], "youzi": []}, "narrative_override": None,
                    "last_updated": "2026-05-30T14:00:00", "reason": None},
        "merged_panel": {"great_divide": {"punchline": "多头占优"}},
    }
    monkeypatch.setattr(robyn_module.webui_core.STOCK_SUITE_SERVICE, "trigger_panel_overlay",
                        lambda code, tier="deep", force_refresh=False: fake)

    with TestClient(robyn_module.app) as client:
        resp = client.post("/api/stock-analysis-suite/000001/panel-overlay",
                           json_data={"tier": "deep"})

    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["overlay"]["reviewed"] is True
    assert body["merged_panel"]["great_divide"]["punchline"] == "多头占优"


def test_panel_overlay_endpoint_bad_code_returns_400(robyn_module, monkeypatch):
    from robyn.testing import TestClient

    def _raise(code, tier="deep", force_refresh=False):
        raise ValueError("bad code")

    monkeypatch.setattr(robyn_module.webui_core.STOCK_SUITE_SERVICE, "trigger_panel_overlay", _raise)

    with TestClient(robyn_module.app) as client:
        resp = client.post("/api/stock-analysis-suite/zzz/panel-overlay", json_data={"tier": "deep"})

    assert resp.status_code == 400


def test_configure_server_defaults_to_concurrent_workers(robyn_module, monkeypatch):
    """workers=1时所有同步handler串行：一个8s的Sina K线请求会卡住整页导航。"""
    monkeypatch.delenv("ROBYN_WORKERS", raising=False)

    robyn_module.configure_server_from_env()

    assert robyn_module.app.config.workers >= 4
    assert robyn_module.app.config.processes == 1


def test_configure_server_respects_workers_env(robyn_module, monkeypatch):
    monkeypatch.setenv("ROBYN_WORKERS", "2")

    robyn_module.configure_server_from_env()

    assert robyn_module.app.config.workers == 2
