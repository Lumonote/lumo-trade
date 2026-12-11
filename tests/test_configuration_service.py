import json
import os

from webui.services.configuration_service import RuntimeConfigurationService


def test_configuration_service_reads_commented_llm_json_and_masks_secret(tmp_path, monkeypatch):
    project = tmp_path / "project"
    user = tmp_path / "user"
    project_config = project / "config"
    project_config.mkdir(parents=True)
    (project_config / "llm_config.json").write_text(
        """
        {
          "enabled_models": ["DeepSeek官方/DeepSeek-V4"],
          "api_keys": {
            // legacy comments should not break desktop settings
            "DeepSeek官方": "sk-1234567890abcdef"
          }
        }
        """,
        encoding="utf-8",
    )
    (project_config / "llm_provider_config.json").write_text(
        json.dumps(
            {
                "providers": {
                    "DeepSeek官方": {
                        "enabled": True,
                        "api_style": "openai",
                        "base_url": "https://api.example.test",
                        "models": {
                            "DeepSeek-V4": {
                                "model_id": "deepseek-v4",
                                "description": "DeepSeek",
                            }
                        },
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("KRONOS_CONFIG_DIR", raising=False)

    service = RuntimeConfigurationService(project, user)
    payload = service.settings_payload()

    assert payload["llm"]["configured"] is True
    provider = payload["llm"]["providers"][0]
    assert provider["has_api_key"] is True
    assert provider["api_key_masked"].startswith("sk-1")
    assert provider["models"][0]["selected"] is True
    assert os.environ["KRONOS_CONFIG_DIR"] == str(user / "config")


def test_configuration_service_saves_user_configs_and_environment(tmp_path, monkeypatch):
    project = tmp_path / "project"
    user = tmp_path / "user"
    (project / "config").mkdir(parents=True)
    monkeypatch.delenv("KRONOS_CONFIG_DIR", raising=False)
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)

    service = RuntimeConfigurationService(project, user)
    llm_result = service.save_llm_settings(
        {
            "enabled_models": ["Provider/Model"],
            "api_keys": {"Provider": "sk-test"},
        }
    )
    tushare_result = service.save_tushare_settings(
        {
            "token": "12345678901234567890",
            "timeout": "45",
            "retry_count": "2",
        }
    )

    llm_path = user / "config" / "llm_config.json"
    tushare_path = user / "config" / "tushare_config.json"
    assert llm_result["success"] is True
    assert tushare_result["success"] is True
    assert json.loads(llm_path.read_text(encoding="utf-8"))["api_keys"]["Provider"] == "sk-test"
    assert json.loads(tushare_path.read_text(encoding="utf-8"))["tushare"]["timeout"] == 45
    assert os.environ["TUSHARE_TOKEN"] == "12345678901234567890"


def test_save_tushare_validates_token_when_requested(tmp_path, monkeypatch):
    """带 verify 标记保存时,用注入的校验器验证 Token,并把结果回传给前端。"""
    project = tmp_path / "project"
    user = tmp_path / "user"
    (project / "config").mkdir(parents=True)
    monkeypatch.delenv("KRONOS_CONFIG_DIR", raising=False)
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)

    service = RuntimeConfigurationService(
        project, user,
        token_verifier=lambda t: {"ok": False, "error": "您的token不对，请确认。"},
    )
    result = service.save_tushare_settings({"token": "bad-token-20charslong", "verify": True})

    assert result["success"] is True            # 仍然落盘(离线时不因校验失败而拒存)
    assert result["token_check"] == {"ok": False, "error": "您的token不对，请确认。"}


def test_save_tushare_skips_validation_by_default(tmp_path, monkeypatch):
    """默认不校验(不联网),token_check 缺省。"""
    project = tmp_path / "project"
    user = tmp_path / "user"
    (project / "config").mkdir(parents=True)
    monkeypatch.delenv("KRONOS_CONFIG_DIR", raising=False)
    monkeypatch.delenv("TUSHARE_TOKEN", raising=False)

    calls: list[str] = []
    service = RuntimeConfigurationService(
        project, user,
        token_verifier=lambda t: calls.append(t) or {"ok": True, "error": None},
    )
    result = service.save_tushare_settings({"token": "abc1234567"})

    assert calls == []                           # 未触发联网校验
    assert result.get("token_check") is None


def test_configuration_service_shows_provider_templates_without_user_config(tmp_path, monkeypatch):
    project = tmp_path / "project"
    user = tmp_path / "user"
    project_config = project / "config"
    project_config.mkdir(parents=True)
    (project_config / "llm_provider_config.json").write_text(
        json.dumps(
            {
                "providers": {
                    "DeepSeek官方": {
                        "enabled": True,
                        "api_style": "openai",
                        "base_url": "https://api.deepseek.com",
                        "models": {
                            "DeepSeek-V4": {
                                "model_id": "deepseek-v4-pro",
                                "description": "DeepSeek V4",
                            }
                        },
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("KRONOS_CONFIG_DIR", raising=False)

    service = RuntimeConfigurationService(project, user)
    payload = service.settings_payload()

    assert payload["llm"]["configured"] is False
    assert payload["llm"]["providers"][0]["name"] == "DeepSeek官方"
    assert payload["llm"]["providers"][0]["models"][0]["full_key"] == "DeepSeek官方/DeepSeek-V4"


def test_desktop_configuration_bootstraps_user_secrets_from_source_config(tmp_path, monkeypatch):
    packaged_root = tmp_path / "Kronos.app" / "Contents" / "Resources"
    source_root = tmp_path / "project"
    user = tmp_path / "user"
    packaged_config = packaged_root / "config"
    source_config = source_root / "config"
    packaged_config.mkdir(parents=True)
    source_config.mkdir(parents=True)
    (source_root / "lumo_app.py").write_text("", encoding="utf-8")
    (packaged_config / "llm_provider_config.json").write_text(
        json.dumps(
            {
                "providers": {
                    "DeepSeek官方": {
                        "enabled": True,
                        "api_style": "openai",
                        "models": {"DeepSeek-V4": {"model_id": "deepseek-v4-pro"}},
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (source_config / "llm_config.json").write_text(
        json.dumps(
            {
                "enabled_models": ["DeepSeek官方/DeepSeek-V4"],
                "api_keys": {"DeepSeek官方": "sk-source"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (source_config / "tushare_config.json").write_text(
        json.dumps({"tushare": {"token": "source-token", "timeout": 31, "retry_count": 2}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("KRONOS_DESKTOP", "tauri")
    monkeypatch.setenv("KRONOS_SOURCE_CONFIG_DIR", str(source_config))
    monkeypatch.delenv("KRONOS_CONFIG_DIR", raising=False)

    service = RuntimeConfigurationService(packaged_root, user)
    payload = service.settings_payload()

    assert (user / "config" / "llm_config.json").exists()
    assert (user / "config" / "tushare_config.json").exists()
    assert payload["llm"]["configured"] is True
    assert payload["tushare"]["configured"] is True
    assert payload["tushare"]["token_masked"] == "sour********oken"


def _provider_only_service(tmp_path, monkeypatch):
    """初始化一个带 provider 模板的服务,返回 (service, user_dir)。"""
    project = tmp_path / "project"
    user = tmp_path / "user"
    project_config = project / "config"
    project_config.mkdir(parents=True)
    (project_config / "llm_provider_config.json").write_text(
        json.dumps(
            {
                "providers": {
                    "DeepSeek官方": {
                        "enabled": True,
                        "api_style": "openai",
                        "base_url": "https://api.deepseek.com",
                        "models": {
                            "DeepSeek-V4": {
                                "model_id": "deepseek-v4-pro",
                                "endpoint": "/chat/completions",
                                "max_tokens": 8192,
                                "timeout": 240,
                                "description": "DeepSeek V4",
                            }
                        },
                    }
                }
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("KRONOS_CONFIG_DIR", raising=False)
    return RuntimeConfigurationService(project, user), user


def test_settings_payload_exposes_extended_model_fields(tmp_path, monkeypatch):
    service, _ = _provider_only_service(tmp_path, monkeypatch)
    payload = service.settings_payload()
    provider = payload["llm"]["providers"][0]
    assert provider["base_url"] == "https://api.deepseek.com"
    model = provider["models"][0]
    assert model["model_id"] == "deepseek-v4-pro"
    assert model["endpoint"] == "/chat/completions"
    assert model["max_tokens"] == 8192
    assert model["timeout"] == 240


def test_save_llm_settings_persists_provider_edits(tmp_path, monkeypatch):
    service, user = _provider_only_service(tmp_path, monkeypatch)
    result = service.save_llm_settings(
        {
            "enabled_models": ["DeepSeek官方/DeepSeek-V4"],
            "api_keys": {"DeepSeek官方": "sk-edited"},
            "providers": [
                {
                    "name": "DeepSeek官方",
                    "base_url": "https://api.deepseek.com/v2",
                    "api_style": "openai",
                    "enabled": True,
                    "models": [
                        {
                            "key": "DeepSeek-V4",
                            "model_id": "deepseek-v4-turbo",
                            "description": "改后的描述",
                            "endpoint": "/chat/completions",
                            "max_tokens": "4096",
                            "timeout": "120",
                        }
                    ],
                }
            ],
        }
    )
    assert result["success"] is True
    saved = json.loads((user / "config" / "llm_provider_config.json").read_text(encoding="utf-8"))
    provider = saved["providers"]["DeepSeek官方"]
    assert provider["base_url"] == "https://api.deepseek.com/v2"
    model = provider["models"]["DeepSeek-V4"]
    assert model["model_id"] == "deepseek-v4-turbo"
    assert model["max_tokens"] == 4096  # 字符串数字转 int
    assert model["timeout"] == 120
    # 返回的 settings 已反映改动
    assert result["settings"]["llm"]["providers"][0]["base_url"] == "https://api.deepseek.com/v2"


def test_save_llm_settings_adds_and_removes_providers_and_models(tmp_path, monkeypatch):
    service, user = _provider_only_service(tmp_path, monkeypatch)
    # 提交里不含 DeepSeek官方 = 删除;新增一个 NewProvider 带两个模型(其中一个无 model_id 应被剔除)
    service.save_llm_settings(
        {
            "enabled_models": ["NewProvider/ModelA"],
            "providers": [
                {
                    "name": "NewProvider",
                    "base_url": "https://api.new.test",
                    "api_style": "dashscope",
                    "enabled": True,
                    "models": [
                        {"key": "ModelA", "model_id": "model-a-id"},
                        {"key": "Incomplete", "model_id": ""},  # 应被剔除
                    ],
                }
            ],
        }
    )
    saved = json.loads((user / "config" / "llm_provider_config.json").read_text(encoding="utf-8"))
    providers = saved["providers"]
    assert "DeepSeek官方" not in providers  # 已删除
    assert "NewProvider" in providers
    assert providers["NewProvider"]["api_style"] == "dashscope"
    assert set(providers["NewProvider"]["models"].keys()) == {"ModelA"}  # 无 model_id 的被剔除


def test_save_llm_settings_without_providers_keeps_legacy_behavior(tmp_path, monkeypatch):
    service, user = _provider_only_service(tmp_path, monkeypatch)
    service.save_llm_settings(
        {
            "enabled_models": ["DeepSeek官方/DeepSeek-V4"],
            "api_keys": {"DeepSeek官方": "sk-legacy"},
        }
    )
    # 不传 providers 时不应写出/改动 provider 配置到用户目录
    assert not (user / "config" / "llm_provider_config.json").exists()
    saved = json.loads((user / "config" / "llm_config.json").read_text(encoding="utf-8"))
    assert saved["api_keys"]["DeepSeek官方"] == "sk-legacy"


def test_settings_payload_exposes_one_default_provider_and_supported_protocols(tmp_path, monkeypatch):
    service, _ = _provider_only_service(tmp_path, monkeypatch)

    llm = service.settings_payload()["llm"]

    assert [preset["id"] for preset in llm["provider_presets"]] == ["deepseek"]
    assert len(llm["providers"]) == 1
    assert llm["providers"][0]["name"] == "DeepSeek官方"
    assert {protocol["value"] for protocol in llm["protocols"]} == {
        "openai_chat", "openai_responses", "anthropic_messages", "gemini_interactions",
        "gemini_generate_content", "dashscope"
    }
    deepseek = llm["provider_presets"][0]
    assert deepseek["protocol"] == "openai_chat"
    assert deepseek["model_key"] == "DeepSeek-V4"


def test_settings_payload_hides_legacy_models_and_saving_removes_them(tmp_path, monkeypatch):
    service, user = _provider_only_service(tmp_path, monkeypatch)
    provider_config = {
        "providers": {
            "LegacyProvider": {
                "enabled": True,
                "base_url": "https://legacy.example.test",
                "models": {"OldModel": {"model_id": "old-model"}},
            },
            "DeepSeek官方": {
                "enabled": True,
                "base_url": "https://api.deepseek.com",
                "models": {"DeepSeek-V4": {"model_id": "deepseek-v4-pro"}},
            },
        }
    }
    (service.project_config_dir / "llm_provider_config.json").write_text(
        json.dumps(provider_config, ensure_ascii=False), encoding="utf-8"
    )
    (service.project_config_dir / "llm_config.json").write_text(
        json.dumps({
            "enabled_models": ["LegacyProvider/OldModel", "DeepSeek官方/DeepSeek-V4"],
            "api_keys": {"LegacyProvider": "sk-legacy", "DeepSeek官方": "sk-deepseek"},
        }),
        encoding="utf-8",
    )

    llm = service.settings_payload()["llm"]

    assert [provider["name"] for provider in llm["providers"]] == ["DeepSeek官方"]
    assert [model["full_key"] for model in llm["providers"][0]["models"]] == ["DeepSeek官方/DeepSeek-V4"]
    assert llm["enabled_models"] == ["DeepSeek官方/DeepSeek-V4"]

    service.save_llm_settings({
        "enabled_models": llm["enabled_models"],
        "providers": [{
            "name": "DeepSeek官方",
            "base_url": "https://api.deepseek.com",
            "protocol": "openai_chat",
            "enabled": True,
            "models": [{"key": "DeepSeek-V4", "model_id": "deepseek-v4-pro"}],
        }],
    })
    saved_providers = json.loads(
        (user / "config" / "llm_provider_config.json").read_text(encoding="utf-8")
    )
    saved_llm = json.loads((user / "config" / "llm_config.json").read_text(encoding="utf-8"))
    assert list(saved_providers["providers"]) == ["DeepSeek官方"]
    assert list(saved_llm["api_keys"]) == ["DeepSeek官方"]


def test_save_llm_settings_keeps_only_one_enabled_model(tmp_path, monkeypatch):
    service, user = _provider_only_service(tmp_path, monkeypatch)

    service.save_llm_settings({
        "enabled_models": ["ProviderA/ModelA", "ProviderB/ModelB"],
        "providers": [
            {
                "name": "ProviderA", "base_url": "https://a.example.test", "enabled": True,
                "models": [{"key": "ModelA", "model_id": "model-a"}],
            },
            {
                "name": "ProviderB", "base_url": "https://b.example.test", "enabled": True,
                "models": [{"key": "ModelB", "model_id": "model-b"}],
            },
        ],
    })

    saved = json.loads((user / "config" / "llm_config.json").read_text(encoding="utf-8"))
    assert saved["enabled_models"] == ["ProviderA/ModelA"]


def test_save_llm_settings_normalizes_protocol_and_preserves_legacy_style(tmp_path, monkeypatch):
    service, user = _provider_only_service(tmp_path, monkeypatch)

    service.save_llm_settings({
        "enabled_models": ["Claude/主模型"],
        "providers": [{
            "name": "Claude", "preset_id": "anthropic", "base_url": "https://api.example.test",
            "protocol": "anthropic_messages", "enabled": True,
            "models": [{"key": "主模型", "model_id": "claude-test", "endpoint": "/v1/messages"}],
        }],
    })

    saved = json.loads((user / "config" / "llm_provider_config.json").read_text(encoding="utf-8"))
    provider = saved["providers"]["Claude"]
    assert provider["protocol"] == "anthropic_messages"
    assert provider["api_style"] == "openai"
    assert provider["preset_id"] == "anthropic"
    assert provider["models"]["主模型"]["endpoint"] == "/v1/messages"


def test_save_llm_settings_migrates_key_when_provider_is_renamed(tmp_path, monkeypatch):
    service, user = _provider_only_service(tmp_path, monkeypatch)
    user_config = user / "config" / "llm_config.json"
    user_config.parent.mkdir(parents=True, exist_ok=True)
    user_config.write_text(json.dumps({
        "enabled_models": ["DeepSeek官方/DeepSeek-V4"],
        "api_keys": {"DeepSeek官方": "sk-existing"},
    }), encoding="utf-8")

    service.save_llm_settings({
        "enabled_models": ["DeepSeek/DeepSeek-V4"],
        "providers": [{
            "name": "DeepSeek", "original_name": "DeepSeek官方", "preset_id": "deepseek",
            "base_url": "https://api.deepseek.com", "protocol": "openai_chat", "enabled": True,
            "models": [{"key": "DeepSeek-V4", "model_id": "deepseek-chat"}],
        }],
    })

    saved = json.loads(user_config.read_text(encoding="utf-8"))
    assert saved["api_keys"] == {"DeepSeek": "sk-existing"}
    assert saved["enabled_models"] == ["DeepSeek/DeepSeek-V4"]


def test_test_llm_provider_uses_unsaved_values_without_persisting(tmp_path, monkeypatch):
    service, user = _provider_only_service(tmp_path, monkeypatch)
    from analysis.llm_service import LLMProviderFactory

    class FakeProvider:
        def __init__(self, name, config):
            assert name == "Custom"
            assert config["protocol"] == "openai_chat"

        def call_api(self, prompt, model, max_tokens):
            assert prompt == "请只回复：连接成功"
            assert model["api_key"] == "sk-temporary"
            assert max_tokens == 64
            return True, "连接成功"

    monkeypatch.setattr(LLMProviderFactory, "create_provider", FakeProvider)
    result = service.test_llm_provider({
        "provider": {
            "name": "Custom", "base_url": "https://api.example.test", "protocol": "openai_chat",
            "models": [{"key": "main", "model_id": "custom-model"}],
        },
        "api_key": "sk-temporary",
    })

    assert result["success"] is True
    assert result["message"] == "连接成功"
    assert not (user / "config" / "llm_config.json").exists()
    assert not (user / "config" / "llm_provider_config.json").exists()
