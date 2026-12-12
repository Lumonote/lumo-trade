from datetime import date, timedelta
import json
from types import SimpleNamespace

import pytest

from analysis import horizon_ranking as hz
from data_store import horizon_repo, opportunity_repo
from scripts import auto_backtest
from scripts.opportunity_report_generator import ranked_opportunities
from scripts.run_opportunity_discovery import _breakout_metrics
from tests.test_opportunity_repo import _meta, conn


def dates(n):
    return [(date(2026, 1, 1) + timedelta(days=i)).isoformat() for i in range(n)]


def pool():
    return [dict(code=f"{i:06d}", rank=i+1, score=80-i*.1, signals={},
                 scores={"fundamental": 90 if i >= 10 else 10}) for i in range(20)]


def sample():
    days = dates(75)
    stocks = pool()
    history = [(days[i], i+1, stocks) for i in range(5, 74)]
    prices = {day: {r["code"]: (100*(1.01 if r["rank"] > 10 else .99)**i, 1.)
                     for r in stocks} for i, day in enumerate(days)}
    return history, stocks, days, prices


def test_each_horizon_is_costed_and_purged_independently():
    history, stocks, days, prices = sample()
    board = hz.build_board(history, stocks, days, prices, {"fresh": True})
    assert [p["horizon"] for p in board["periods"]] == [1, 3, 5, 10]
    for period in board["periods"]:
        h = period["horizon"]
        assert period["active"] and period["profile"][0] == "基本面质量"
        assert period["training_end"] < period["validation_start"]
        assert period["validation_end"] == days[-1]
        assert period["mature_days"] == len(history)-h
        assert period["baseline"]["win"] == 0
        assert period["candidate"]["win"] == 100
        assert period["candidate"]["net"] == round((1.01**h-1)*100-.2, 4)
        assert period["picks"][0]["rank"] == 11
    assert hz.metrics([[-1., 0., 1., 2.]])["win"] == 50


@pytest.mark.parametrize("restriction", ["风险收缩", None])
def test_current_gate_reverts_to_baseline_and_keeps_preview(restriction):
    history, stocks, days, prices = sample()
    market = {"fresh": bool(restriction), "restriction": restriction}
    for period in hz.build_board(history, stocks, days, prices, market)["periods"]:
        assert not period["active"]
        assert period["picks"][0]["rank"] == 1 and period["preview"][0]["rank"] == 11


def test_missing_stock_does_not_change_chosen_parameter_or_backfill_from_rank_11():
    history, stocks, days, prices = sample()
    del prices[days[-2]]["000010"]
    for p in hz.build_board(history, stocks, days, prices, {"fresh": True})["periods"]:
        assert p["profile"][0] == "基本面质量" and p["baseline"]
        assert p["candidate"] is None and p["reason"] == "候选验证路径不全"
    del prices[days[-3]]
    for p in hz.build_board(history, stocks, days, prices, {"fresh": True})["periods"]:
        assert not p["active"] and p["mature_days"] <= 1 and p["uncovered_days"] > 0


def test_late_losses_and_tail_deterioration_cannot_be_optimized_away():
    rows = []
    calendar = dates(41)
    for i in range(40):
        ranks = {profile: list(range(10)) for profile in hz.PROFILES}
        ranks[hz.PROFILES[1]] = list(range(10, 20))
        returns = {n: -1 if n < 10 else 2 for n in range(20)}
        rows.append(dict(report=calendar[i], exit=calendar[i+1], ranks=ranks, returns=returns))
    assert hz.tune(rows, 1)["active"]
    for row in rows[-10:]:
        row["returns"][10] = -3
    risk = hz.tune(rows, 1)
    assert not risk["active"] and "尾部亏损扩大" in risk["reason"]
    for row in rows[-10:]:
        row["returns"].update({n: -.5 for n in range(10, 20)})
        row["returns"][10] = 1.
    loss = hz.tune(rows, 1)
    assert loss["candidate"]["win"] > loss["baseline"]["win"]
    assert not loss["active"] and "净收益优势不足" in loss["reason"]


def test_breakout_requires_actual_previous_20_volumes_and_adjusted_prices():
    frames = [[10, 100, 50000, 1, 1] for _ in range(21)]
    past = [5, 100, 50000, 1, 2]
    frames[-1][1] = 130
    assert _breakout_metrics(frames, past) == (10, 1, 0, 0, 0, 1.3)
    assert not _breakout_metrics(frames[:-1], past)
    frames[2][1] = 500
    assert not _breakout_metrics(frames, past)
    frames[2][1] = 0
    assert not _breakout_metrics(frames, past)
    frames[2][1] = 100
    frames[-1][2] = 49999
    assert not _breakout_metrics(frames, past)
    frames[-1][2] = 50000
    frames[-6][4] = None
    assert not _breakout_metrics(frames, past)


def test_final_scores_ties_and_frozen_scan_match_backtest(conn, monkeypatch):
    monkeypatch.setattr(horizon_repo, "get_conn", lambda: conn)
    assert not horizon_repo.latest()["available"]
    rows = [dict(stock_code=code, name=code, final_score=score, passed=True,
                 sources=["heat", "oversold"], scoring_result={"total_score": 45, "degraded": degraded})
            for code, score, degraded in [("600001", 99, True), ("600003", 80, False),
                                          ("600002", 80, False), ("600002", 74, False), ("600004", 0, False)]]
    saved = {}
    monkeypatch.setattr(auto_backtest, "ensure_dirs", lambda: None)
    monkeypatch.setattr(auto_backtest, "_btr_repo", lambda: SimpleNamespace(
        replace_day=lambda day, items: saved.update({day: items})))
    auto_backtest.save_recommendations(ranked_opportunities(rows)[:2], report_date="2026-06-10")
    items = opportunity_repo.build_items(rows)
    assert items[-1]["total_score"] == 0
    assert items[0]["signals"]["sources"] == ["heat", "oversold"]
    assert items[0]["signals"]["base_score"] == 45
    frozen = {"periods": [{"horizon": 1}], "market": {"fresh": False}}
    rid = opportunity_repo.save_run(_meta(extra={"horizons": frozen}), items)
    opportunity_repo.save_run(_meta(run_at="2026-06-11T15:31:00", mode="specified_pool"), [])
    result = horizon_repo.latest()
    assert result["archived"] and result["periods"] == frozen["periods"] and result["run_id"] == rid
    plan = horizon_repo.plan_snapshot()
    assert [(r["item_rank"], r["code"], r["total_score"]) for r in plan["items"]] == [
        (r["rank"], r["code"], r["score"]) for r in saved["2026-06-10"]
    ] == [(1, "600002", 80), (2, "600003", 80)]


def test_calendar_cutoff_same_entry_day_and_config_isolation(conn, monkeypatch):
    days = [f"2026-06-{i:02d}" for i in (1, 2, 3, 4, 5, 8, 9, 10)]
    conn.executemany("INSERT INTO trade_calendar(cal_date,is_open) VALUES(?,1)",
                     [(d.replace("-", ""),) for d in days])
    items = [dict(code=r["code"], total_score=r["score"]) for r in pool()]
    def partition(c, day):
        return {r["code"]+".SH": [10, 5, 100, 0, 1] for r in items}
    monkeypatch.setattr(horizon_repo, "partition", partition)
    for day in ("05", "06", "07"):
        opportunity_repo.save_run(_meta(run_at=f"2026-06-{day}T17:00:00"), items)
    opportunity_repo.save_run(_meta(run_at="2026-06-08T17:00:00", config_hash="other"), items)
    board = horizon_repo.research(conn, _meta(run_at="2026-06-10T11:00:00"), items)
    assert board["as_of"] == "2026-06-09"
    assert board["periods"][0]["baseline"]["samples"] == 10
    assert board["periods"][0]["baseline"]["net"] == -.2
    assert board["periods"][1]["mature_days"] == 0
    board = horizon_repo.research(conn, _meta(run_at="2026-06-10T16:00:00"), items)
    assert board["periods"][0]["mature_days"] == 1


def test_frozen_picks_have_separate_forward_results_without_retuning():
    history, stocks, days, prices = sample()
    original = [r["code"] for r in stocks[:10]]
    picks = [{"code": r["code"]} for r in stocks[10:]]
    frozen = [(10, [{"horizon": 3, "active": True, "picks": picks}], original)]
    forward = hz.build_board([], stocks, days, prices, {"fresh": True}, frozen)["periods"][1]["forward"]
    assert forward["dynamic_days"] == 1 and forward["days"] == 1
    assert forward["selected"]["win"] == 100 and forward["baseline"]["win"] == 0
    del prices[days[11]][picks[0]["code"]]
    incomplete = hz.build_board(history, stocks, days, prices, {"fresh": True}, frozen)["periods"][1]
    assert incomplete["forward"]["missing"] == 1 and incomplete["forward"]["selected"] is None


def test_full_scan_archives_same_ten_as_recommendations(conn, monkeypatch, tmp_path):
    from data_store import backtest_recommendation_repo
    from tests.test_discovery_scoring_failures import _discovery, _valid

    monkeypatch.setattr(horizon_repo, "get_conn", lambda: conn)
    monkeypatch.setattr(backtest_recommendation_repo, "get_conn", lambda: conn)
    monkeypatch.setattr(auto_backtest, "_btr_repo", lambda: backtest_recommendation_repo)
    monkeypatch.setattr(auto_backtest, "ensure_dirs", lambda: None)
    monkeypatch.setattr(auto_backtest, "update_returns", lambda **kw: None)
    monkeypatch.setattr(auto_backtest, "generate_backtest_report", lambda **kw: None)
    monkeypatch.setenv("KRONOS_SKIP_AUTO_OPTIMIZE", "1")
    scan = _discovery(monkeypatch)
    scan.report_generator.generate_report.return_value = str(tmp_path / "report.html")
    scan.hot_stocks_fetcher = SimpleNamespace(get_hot_stocks=lambda **kw: [
        {"code": str(600000+i)} for i in range(12)])
    scan._fetch_hot_sector_stocks = scan._fetch_oversold_rebound_stocks = lambda **kw: []
    scan._fetch_capital_flow_stocks = lambda **kw: []
    scan._fetch_low_position_breakout_stocks = lambda **kw: [
        {"code": "600010", "source": "low_position_breakout"}]

    def analyze(stock):
        code = stock["code"]
        row = _valid(code, score=60)
        row["sources"] = stock["sources"]
        row["scoring_result"].update(combined_score=70+int(code[-2:]), degraded=code == "600011")
        return row

    scan._analyze_single_stock = analyze
    scan.filter.apply_all_filters.side_effect = lambda stock: {
        **stock, "passed": True, "final_score": stock["scoring_result"]["combined_score"], "rating": "A"}
    scan.run(limit=12, source="multi")
    call = scan.report_generator.generate_report.call_args.kwargs
    top = ranked_opportunities(call["analysis_results"])[:10]
    expected = [(r["stock_code"], r["final_score"]) for r in top]
    assert expected[0] == ("600010", 80)
    board = horizon_repo.latest()
    assert board["archived"]
    assert all([(r["code"], r["score"]) for r in p["picks"]] == expected for p in board["periods"])
    stored = horizon_repo.plan_snapshot()["items"]
    assert json.loads(stored[0]["signals_json"])["sources"] == ["heat", "low_position_breakout"]
    assert [(r["code"], r["total_score"]) for r in stored[:10]] == expected
    assert list(map(tuple, conn.execute(
        "SELECT code,score FROM backtest_recommendation ORDER BY item_rank"))) == expected
