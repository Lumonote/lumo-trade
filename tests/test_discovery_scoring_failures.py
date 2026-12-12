from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import run_opportunity_discovery as discovery_module
from scripts.run_opportunity_discovery import OpportunityDiscovery


def _valid(code='600001', score=70, skip_reason=None):
    return {'stock_code': code, 'name': code, 'scoring_result': {
        'total_score': score, 'rating': 'B' if score else 'C',
        'scores': {'quantitative': score}, 'skip_reason': skip_reason,
        'details': {'events': {'news_list': [{'title': '公司发布年度经营业绩快报'}]}}}}


def _discovery(monkeypatch):
    instance = OpportunityDiscovery.__new__(OpportunityDiscovery)
    instance.progress_hook = Mock()
    instance.max_workers = 1
    instance.per_stock_timeout = 1
    instance.latest_hot_sector_snapshot_id = None
    instance.hot_news_collector = SimpleNamespace(get_top_news=lambda **kwargs: [])
    instance.sector_news_collector = SimpleNamespace(get_top_news_by_sectors=lambda *args, **kwargs: [])
    instance.topics_collector = SimpleNamespace(get_guba_topics=lambda **kwargs: [], get_top_topics=lambda **kwargs: [])
    instance._assess_market_regime = lambda: {'regime': 'unknown'}
    instance._preload_global_data = lambda stocks: None
    instance._filter_st_candidates = lambda stocks, context: stocks
    instance._close_resources = Mock()
    instance._ruleset_version = lambda: 'test'
    instance._scoring_config_hash = lambda: 'test'
    instance.filter = SimpleNamespace(apply_all_filters=Mock(side_effect=lambda stock: {
        **stock, 'passed': True, 'final_score': stock['scoring_result']['total_score'], 'rating': 'B'}))
    instance.report_generator = SimpleNamespace(generate_report=Mock(), latest_top_report_path='')
    monkeypatch.setattr(discovery_module, 'RICH_AVAILABLE', False)
    monkeypatch.setenv('KRONOS_SKIP_LLM', '1')
    return instance


@pytest.mark.parametrize('scoring', [None, {}, {'total_score': 0, 'error': 'snapshot failed'},
                                     {'total_score': None, 'scores': {'quantitative': 50}},
                                     {'total_score': float('nan'), 'scores': {'quantitative': 50}},
                                     {'total_score': 0, 'scores': {}}])
def test_invalid_scoring_is_not_a_success(scoring):
    assert OpportunityDiscovery._scoring_error({'scoring_result': scoring})


@pytest.mark.parametrize('score,skip', [(0, None), (0, 'quant_buy_lt_sell'), (50, None)])
def test_real_zero_and_neutral_and_quant_skip_are_valid(score, skip):
    assert OpportunityDiscovery._scoring_error(_valid(score=score, skip_reason=skip)) is None


def test_failed_rows_bypass_filter_and_keep_database_diagnostic(monkeypatch):
    from data_store.opportunity_repo import build_items
    instance = _discovery(monkeypatch)
    failed = instance._build_failed_stock_result({'code': '600002'}, 'snapshot failed')
    result = instance._filter_scored_results([_valid(), failed])
    instance.filter.apply_all_filters.assert_called_once()
    assert result[0]['passed'] is True
    assert result[1]['passed'] is False
    assert result[1]['final_score'] is None
    row = build_items([result[1]])[0]
    assert row['degraded'] is True
    assert row['total_score'] is None
    assert row['rating'] == '不可用'


def test_whole_batch_failure_stops_before_report_and_database(monkeypatch):
    from data_store import opportunity_repo
    from scripts import auto_backtest
    instance = _discovery(monkeypatch)
    instance._analyze_single_stock = lambda stock: instance._build_failed_stock_result(stock, 'snapshot failed')
    save_run = Mock()
    save_recommendations = Mock()
    monkeypatch.setattr(opportunity_repo, 'save_run', save_run)
    monkeypatch.setattr(auto_backtest, 'save_recommendations', save_recommendations)
    with pytest.raises(RuntimeError, match='均未取得有效评分'):
        instance.run(test_codes=['600001', '600002'])
    instance.report_generator.generate_report.assert_not_called()
    instance.filter.apply_all_filters.assert_not_called()
    save_run.assert_not_called()
    save_recommendations.assert_not_called()
    instance._close_resources.assert_called_once()
    done = [call for call in instance.progress_hook.call_args_list if call.args == ('stock_done',)]
    assert len(done) == 2 and all(call.kwargs['ok'] is False for call in done)


def test_partial_failure_does_not_enter_report_sorting_or_rankings(monkeypatch):
    instance = _discovery(monkeypatch)
    instance._analyze_single_stock = lambda stock: (_valid(stock['code']) if stock['code'] == '600001' else
                                                   instance._build_failed_stock_result(stock, 'snapshot failed'))
    class StopAfterReportInspection(Exception):
        pass
    instance.report_generator.generate_report.side_effect = StopAfterReportInspection
    with pytest.raises(StopAfterReportInspection):
        instance.run(test_codes=['600001', '600002'])
    call = instance.report_generator.generate_report.call_args.kwargs
    assert [row['stock_code'] for row in call['analysis_results']] == ['600001']
    assert call['analysis_results'][0]['final_score'] == 70
    assert call['run_meta']['scored_ok'] == 1
    assert call['run_meta']['scored_failed'] == 1
    assert call['run_meta']['analyzed'] == 1
    funnel_done = [event for event in instance.progress_hook.call_args_list
                   if event.args == ('stage_done',) and event.kwargs.get('stage') == 'funnel']
    assert len(funnel_done) == 1
    assert funnel_done[0].kwargs['detail'] == '1 只 · 风险标记 0'


def test_single_stock_exception_keeps_original_error(monkeypatch):
    instance = _discovery(monkeypatch)
    instance.global_hot_news = []
    instance.scorer = SimpleNamespace(calculate_comprehensive_score=Mock(side_effect=FileNotFoundError('scorer.py')))
    result = instance._analyze_single_stock({'code': '600001', 'name': 'A'})
    assert result['scoring_result']['total_score'] is None
    assert 'scorer.py' in result['scoring_result']['error']
    assert result['scoring_result']['degraded'] is True


def test_report_renders_partial_failure_notice_and_valid_score(tmp_path, monkeypatch):
    import json
    import sys
    from pathlib import Path

    from scripts.opportunity_report_generator import OpportunityReportGenerator

    gen = OpportunityReportGenerator(output_dir=str(tmp_path))
    monkeypatch.setattr(gen, '_filter_st_analysis_results', lambda rows, context: rows)
    monkeypatch.setattr(gen, '_fetch_top_list', lambda *args, **kwargs: None)
    monkeypatch.setattr(gen, '_build_yesterday_recap', lambda *args, **kwargs: [])
    monkeypatch.setattr(gen, '_build_market_regime_alert', lambda *args, **kwargs: [])
    monkeypatch.setattr(gen, '_prepare_backtest_history', lambda *args: (None, '_bt_score', None, None))
    monkeypatch.setattr(gen, '_collect_recent_repeat_entries', lambda *args, **kwargs: {})
    monkeypatch.setattr(gen, '_load_tushare_name_map', lambda: {})
    monkeypatch.setattr(gen, '_resolve_stock_display_name_from_reports', lambda **kwargs: '测试公司')
    monkeypatch.setitem(sys.modules, 'scripts.generate_xueqiu_article', SimpleNamespace(
        generate=lambda path: str(path) + '.xueqiu.md'))
    network = Mock(side_effect=AssertionError('report rendering must not access the network'))
    monkeypatch.setattr('requests.sessions.Session.request', network)

    row = _valid()
    row.update({'name': '测试公司', 'passed': True, 'final_score': 70, 'rating': 'B'})
    row['scoring_result']['details']['sector'] = {'sector_name': '测试行业'}
    from analysis.horizon_ranking import build_board
    board = build_board([], [], [], {}, {'fresh': False})
    meta = {'scored_ok': 1, 'scored_failed': 1, 'analyzed': 1, 'extra': {'horizons': board}}
    gen.generate_report([row], run_meta=meta)

    content = Path(gen.latest_top_report_path).read_text(encoding='utf-8')
    assert '有效评分 1 只，评分失败 1 只；失败结果未进入推荐及排名' in content
    assert '"scored_ok": 1, "scored_failed": 1' in content
    assert '<td style="text-align: center;">70.00</td>' in content
    assert '分周期选股验证' in content and '10 日' in content
    assert meta['extra']['thresholds']['S'] == 85
    sidecar = json.loads(Path(gen.latest_top_report_path).with_suffix('.signals.json').read_text(encoding='utf-8'))
    assert sidecar[0]['total_score'] == 70
    network.assert_not_called()
