# tests/test_llm_service.py
"""OpenAIProvider 的网络韧性:瞬时连接级错误(SSL EOF / 重置 / 超时)必须自动重试,
即使用户没在配置里打开 retry_enabled;而确定性错误(HTTP 400 / 解析失败)不重试。

复现用户线上报错:
    LLM 调用失败:[DeepSeek官方] API调用失败: HTTPSConnectionPool(...): Max retries
    exceeded ... SSLError(SSLEOFError(8, '[SSL: UNEXPECTED_EOF_WHILE_READING] EOF
    occurred in violation of protocol (_ssl.c:1032)'))

全程 mock requests.post / time.sleep,不触网、不睡眠。
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import requests

from analysis.llm_service import (
    AnthropicMessagesProvider,
    GeminiGenerateContentProvider,
    GeminiInteractionsProvider,
    LLMProviderFactory,
    OpenAIProvider,
    OpenAIResponsesProvider,
)


def _success_response(content: str = "这是一段分析结论。"):
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status.return_value = None
    resp.json.return_value = {"choices": [{"message": {"content": content}}]}
    return resp


def _provider():
    return OpenAIProvider({"base_url": "https://api.deepseek.com", "api_style": "openai"}, "DeepSeek官方")


def _model_cfg(**overrides):
    cfg = {
        "api_key": "sk-test",
        "model_id": "deepseek-v4-pro",
        "endpoint": "/chat/completions",
        "timeout": 5,
    }
    cfg.update(overrides)
    return cfg


@patch("analysis.llm_service.requests.post")
def test_provider_accepts_request_specific_system_prompt(mock_post):
    mock_post.return_value = _success_response("只读回答")
    system_prompt = "你是只读业务数据助手，不给交易建议。"

    ok, text = _provider().call_api(
        "查询本地事实",
        _model_cfg(system_prompt=system_prompt),
    )

    assert ok is True
    assert text == "只读回答"
    payload = mock_post.call_args.kwargs["json"]
    assert payload["messages"][0] == {"role": "system", "content": system_prompt}


@patch("analysis.llm_service.requests.post")
def test_provider_does_not_expose_reasoning_when_final_answer_is_missing(mock_post):
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "choices": [{"message": {
            "content": "",
            "reasoning_content": "内部推演：原始字段 amount 为 null。",
        }}]
    }
    mock_post.return_value = response

    ok, text = _provider().call_api("查询市场数据", _model_cfg())

    assert ok is False
    assert "API返回格式异常" in text
    assert "内部推演" not in text
    assert "amount" not in text


@patch("analysis.llm_service.time.sleep", return_value=None)
@patch("analysis.llm_service.requests.post")
def test_transient_ssl_eof_is_retried_without_retry_enabled(mock_post, _sleep):
    """SSL UNEXPECTED_EOF 第一次失败、第二次成功:即便没开 retry_enabled 也应自动重试。"""
    mock_post.side_effect = [
        requests.exceptions.SSLError(
            "HTTPSConnectionPool(host='api.deepseek.com', port=443): Max retries exceeded "
            "(Caused by SSLError(SSLEOFError(8, '[SSL: UNEXPECTED_EOF_WHILE_READING] EOF "
            "occurred in violation of protocol (_ssl.c:1032)')))"
        ),
        _success_response("好的,给出分析。"),
    ]

    ok, text = _provider().call_api("分析一下这只票", _model_cfg())

    assert ok is True
    assert "分析" in text
    assert mock_post.call_count == 2  # 重试了 1 次


@patch("analysis.llm_service.time.sleep", return_value=None)
@patch("analysis.llm_service.requests.post")
def test_persistent_ssl_error_exhausts_retries_with_clear_message(mock_post, _sleep):
    """持续 SSL EOF:重试若干次后失败,错误信息要可读(指明连接异常),且不再是裸 urllib3 噪声。"""
    mock_post.side_effect = requests.exceptions.SSLError(
        "EOF occurred in violation of protocol (_ssl.c:1032)"
    )

    ok, text = _provider().call_api("分析一下", _model_cfg())

    assert ok is False
    assert mock_post.call_count >= 3  # 至少重试到 3 次
    assert "API调用失败" in text


@patch("analysis.llm_service.time.sleep", return_value=None)
@patch("analysis.llm_service.requests.post")
def test_connection_reset_is_retried(mock_post, _sleep):
    """连接被重置(ConnectionError)同样属于瞬时错误,应重试。"""
    mock_post.side_effect = [
        requests.exceptions.ConnectionError("Connection reset by peer"),
        _success_response(),
    ]

    ok, text = _provider().call_api("p", _model_cfg())

    assert ok is True
    assert mock_post.call_count == 2


@patch("analysis.llm_service.time.sleep", return_value=None)
@patch("analysis.llm_service.requests.post")
def test_timeout_is_retried(mock_post, _sleep):
    """读超时是瞬时错误,应重试。"""
    mock_post.side_effect = [
        requests.exceptions.Timeout("Read timed out"),
        _success_response(),
    ]

    ok, _text = _provider().call_api("p", _model_cfg())

    assert ok is True
    assert mock_post.call_count == 2


@patch("analysis.llm_service.time.sleep", return_value=None)
@patch("analysis.llm_service.requests.post")
def test_http_400_is_not_retried(mock_post, _sleep):
    """HTTP 400 是确定性错误,立即返回、绝不重试。"""
    resp = MagicMock()
    resp.status_code = 400
    resp.text = "invalid request"
    mock_post.return_value = resp

    ok, text = _provider().call_api("p", _model_cfg())

    assert ok is False
    assert mock_post.call_count == 1
    assert "API请求错误" in text


@patch("analysis.llm_service.time.sleep", return_value=None)
@patch("analysis.llm_service.requests.post")
def test_success_first_try_does_not_retry(mock_post, _sleep):
    """首次即成功不应触发任何重试或 sleep。"""
    mock_post.return_value = _success_response()

    ok, _text = _provider().call_api("p", _model_cfg())

    assert ok is True
    assert mock_post.call_count == 1
    _sleep.assert_not_called()


@patch("analysis.llm_service.requests.post")
def test_openai_responses_protocol_sends_instructions_and_parses_output(mock_post):
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "output": [{"content": [{"type": "output_text", "text": "Responses API 已连接"}]}]
    }
    mock_post.return_value = response
    provider = OpenAIResponsesProvider(
        {"base_url": "https://api.example.test/v1", "protocol": "openai_responses"}, "OpenAI"
    )

    ok, text = provider.call_api(
        "测试", {"api_key": "secret", "model_id": "example-model", "system_prompt": "只读回答"}
    )

    assert (ok, text) == (True, "Responses API 已连接")
    kwargs = mock_post.call_args.kwargs
    assert mock_post.call_args.args[0] == "https://api.example.test/v1/responses"
    assert kwargs["json"]["instructions"] == "只读回答"
    assert kwargs["json"]["input"] == "测试"
    assert kwargs["headers"]["Authorization"] == "Bearer secret"


@patch("analysis.llm_service.requests.post")
def test_anthropic_messages_protocol_uses_native_headers_and_system(mock_post):
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "content": [{"type": "text", "text": "Anthropic 已连接"}],
        "usage": {"input_tokens": 3},
    }
    mock_post.return_value = response
    provider = AnthropicMessagesProvider(
        {"base_url": "https://api.example.test", "protocol": "anthropic_messages"}, "Claude"
    )

    ok, text = provider.call_api(
        "测试", {"api_key": "secret", "model_id": "claude-test", "system_prompt": "只读回答"}
    )

    assert (ok, text) == (True, "Anthropic 已连接")
    kwargs = mock_post.call_args.kwargs
    assert mock_post.call_args.args[0] == "https://api.example.test/v1/messages"
    assert kwargs["headers"]["x-api-key"] == "secret"
    assert kwargs["headers"]["anthropic-version"] == "2023-06-01"
    assert kwargs["json"]["system"] == "只读回答"


@patch("analysis.llm_service.requests.post")
def test_gemini_protocol_expands_model_id_and_parses_candidates(mock_post):
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": "Gemini 已连接"}]}}]
    }
    mock_post.return_value = response
    provider = GeminiGenerateContentProvider(
        {"base_url": "https://generativelanguage.googleapis.com/v1beta", "protocol": "gemini"},
        "Gemini",
    )

    ok, text = provider.call_api("测试", {"api_key": "secret", "model_id": "gemini-test"})

    assert (ok, text) == (True, "Gemini 已连接")
    kwargs = mock_post.call_args.kwargs
    assert mock_post.call_args.args[0].endswith("/models/gemini-test:generateContent")
    assert kwargs["headers"]["x-goog-api-key"] == "secret"
    assert kwargs["json"]["contents"][0]["parts"][0]["text"] == "测试"


@patch("analysis.llm_service.requests.post")
def test_gemini_interactions_protocol_disables_storage_and_parses_text(mock_post):
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "steps": [{"type": "model_output", "content": [{"type": "text", "text": "Interactions 已连接"}]}]
    }
    mock_post.return_value = response
    provider = GeminiInteractionsProvider(
        {"base_url": "https://generativelanguage.googleapis.com/v1beta", "protocol": "gemini_interactions"},
        "Gemini",
    )

    ok, text = provider.call_api(
        "测试", {"api_key": "secret", "model_id": "gemini-test", "system_prompt": "只读回答"}
    )

    assert (ok, text) == (True, "Interactions 已连接")
    kwargs = mock_post.call_args.kwargs
    assert mock_post.call_args.args[0] == "https://generativelanguage.googleapis.com/v1beta/interactions"
    assert kwargs["json"]["store"] is False
    assert kwargs["json"]["system_instruction"] == "只读回答"


def test_provider_factory_accepts_legacy_aliases_and_new_protocols():
    assert isinstance(LLMProviderFactory.create_provider("legacy", {"api_style": "openai"}), OpenAIProvider)
    assert isinstance(LLMProviderFactory.create_provider("claude", {"protocol": "anthropic_messages"}), AnthropicMessagesProvider)


@patch("analysis.llm_service.requests.post")
def test_legacy_dashscope_provider_honors_per_model_openai_compatible_format(mock_post):
    mock_post.return_value = _success_response("兼容模式正常")
    provider = LLMProviderFactory.create_provider(
        "百炼", {"api_style": "dashscope", "base_url": "https://dashscope.aliyuncs.com/api/v1"}
    )

    ok, text = provider.call_api(
        "测试",
        _model_cfg(
            model_id="qwen-plus",
            endpoint="/services/aigc/text-generation/generation",
            request_format="openai",
        ),
    )

    assert ok is True
    assert text == "兼容模式正常"
    assert mock_post.call_args.args[0] == (
        "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"
    )


def test_llm_config_prefers_provider_config_from_kronos_config_dir(tmp_path, monkeypatch):
    """设置页写到 KRONOS_CONFIG_DIR 的 llm_provider_config.json 必须被 LLMConfig 读到,
    否则 UI 改了 base_url / model_id,真正跑分析的链路仍读项目旧配置(路径分叉回归)。"""
    from analysis.llm_service import LLMConfig

    config_dir = tmp_path / "user_config"
    config_dir.mkdir(parents=True)
    (config_dir / "llm_provider_config.json").write_text(
        json.dumps(
            {
                "providers": {
                    "DeepSeek官方": {
                        "enabled": True,
                        "api_style": "openai",
                        "base_url": "https://api.edited.test",
                        "models": {"DeepSeek-V4": {"model_id": "edited-id"}},
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("KRONOS_CONFIG_DIR", str(config_dir))

    cfg = LLMConfig()
    assert cfg.provider_config_path == config_dir / "llm_provider_config.json"
    assert cfg.get_providers()["DeepSeek官方"]["base_url"] == "https://api.edited.test"


def test_llm_config_falls_back_to_project_provider_config(tmp_path, monkeypatch):
    """KRONOS_CONFIG_DIR 下没有 provider 配置时,回退项目 config/(不应崩)。"""
    from analysis.llm_service import LLMConfig

    config_dir = tmp_path / "empty_config"
    config_dir.mkdir(parents=True)
    monkeypatch.setenv("KRONOS_CONFIG_DIR", str(config_dir))

    cfg = LLMConfig()
    assert cfg.provider_config_path.name == "llm_provider_config.json"
    assert cfg.provider_config_path.parent != config_dir
