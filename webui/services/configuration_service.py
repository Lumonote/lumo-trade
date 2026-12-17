"""User-editable runtime configuration for the desktop WebUI."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


LLM_PROTOCOLS = [
    {"value": "openai_chat", "label": "OpenAI Chat Completions"},
    {"value": "openai_responses", "label": "OpenAI Responses"},
    {"value": "anthropic_messages", "label": "Anthropic Messages"},
    {"value": "gemini_interactions", "label": "Gemini Interactions API"},
    {"value": "gemini_generate_content", "label": "Gemini generateContent（旧版）"},
    {"value": "dashscope", "label": "阿里云 DashScope 原生协议"},
]

# DeepSeek is the single default AI analysis model. Users can add a custom
# provider explicitly when they need a different endpoint or protocol.
LLM_PROVIDER_PRESETS = [
    {"id": "deepseek", "name": "DeepSeek官方", "region": "国内", "base_url": "https://api.deepseek.com", "protocol": "openai_chat", "model_key": "DeepSeek-V4", "model_id": "deepseek-v4-pro", "model_id_hint": "按 DeepSeek 账号权限填写模型 ID", "endpoint": "/chat/completions"},
]

_LLM_PROTOCOL_ALIASES = {
    "openai": "openai_chat",
    "openai_chat": "openai_chat",
    "chat_completions": "openai_chat",
    "openai_chat_completions": "openai_chat",
    "openai_compatible": "openai_chat",
    "openai_responses": "openai_responses",
    "responses": "openai_responses",
    "anthropic": "anthropic_messages",
    "claude": "anthropic_messages",
    "anthropic_messages": "anthropic_messages",
    "gemini": "gemini_generate_content",
    "google": "gemini_generate_content",
    "gemini_generate_content": "gemini_generate_content",
    "gemini_interactions": "gemini_interactions",
    "interactions": "gemini_interactions",
    "dashscope": "dashscope",
}


def _normalize_llm_protocol(value: Any) -> str:
    value = str(value or "openai").strip().lower().replace("-", "_").replace(" ", "_")
    return _LLM_PROTOCOL_ALIASES.get(value, value)


def _strip_json_comments(text: str) -> str:
    result: list[str] = []
    in_string = False
    escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        next_char = text[index + 1] if index + 1 < len(text) else ""

        if in_string:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue

        if char == '"':
            in_string = True
            result.append(char)
            index += 1
            continue

        if char == "/" and next_char == "/":
            while index < len(text) and text[index] not in "\r\n":
                index += 1
            continue

        result.append(char)
        index += 1

    return "".join(result)


def _deep_merge(defaults: dict[str, Any], loaded: dict[str, Any]) -> dict[str, Any]:
    merged = dict(defaults)
    for key, value in loaded.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _mask_secret(value: Any, keep_start: int = 4, keep_end: int = 4) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if len(text) <= keep_start + keep_end + 3:
        return "*" * len(text)
    return f"{text[:keep_start]}{'*' * 8}{text[-keep_end:]}"


def _token_value(config: dict[str, Any]) -> str:
    tushare = config.get("tushare") if isinstance(config.get("tushare"), dict) else {}
    return str((tushare or {}).get("token") or config.get("token") or "").strip()


def _looks_like_placeholder_token(token: Any) -> bool:
    text = str(token or "").strip()
    if not text:
        return True
    lowered = text.lower()
    if lowered in {"your_tushare_token_here", "your_token_here", "placeholder"}:
        return True
    # The installer/tests historically used this value as a visible placeholder.
    if text == "12345678901234567890":
        return True
    return False


class RuntimeConfigurationService:
    def __init__(self, project_root: Path, user_root: Path, token_verifier=None):
        self.project_root = Path(project_root)
        self.user_root = Path(user_root)
        # token_verifier(token:str) -> {"ok": bool, "error": str|None}; 默认懒加载
        # tushare_client.verify_token(联网 trade_cal 探针)。注入以便离线测试。
        self._token_verifier = token_verifier
        configured_config_dir = os.environ.get("KRONOS_CONFIG_DIR")
        self.user_config_dir = Path(configured_config_dir).expanduser() if configured_config_dir else self.user_root / "config"
        self.project_config_dir = self.project_root / "config"
        self.source_config_dir = self._discover_source_config_dir()
        self.user_config_dir.mkdir(parents=True, exist_ok=True)
        self._bootstrap_desktop_user_configs()
        self.apply_environment()

    @staticmethod
    def default_llm_config() -> dict[str, Any]:
        return {"enabled_models": [], "api_keys": {}}

    @staticmethod
    def default_auto_follow_config() -> dict[str, Any]:
        # 兼容只跟机会榜的配置，新选股来源默认关闭。
        from webui.services.paper_auto_follow_service import DEFAULT_CONFIG

        return dict(DEFAULT_CONFIG)

    @staticmethod
    def default_tushare_config() -> dict[str, Any]:
        return {
            "tushare": {"token": "", "timeout": 30, "retry_count": 3},
            "data_settings": {
                "output_dir": "./data/",
                "file_format": "csv",
                "date_format": "%Y-%m-%d %H:%M:%S",
            },
            "default_params": {
                "freq": "5min",
                "adj": "qfq",
                "start_date": "",
                "end_date": "",
                "data_dir": "./data/tushare_data",
            },
        }

    def apply_environment(self) -> None:
        os.environ["KRONOS_CONFIG_DIR"] = str(self.user_config_dir)
        os.environ.setdefault("KRONOS_DATA_DIR", str(self.user_root / "data"))
        os.environ.setdefault("KRONOS_RESULTS_DIR", str(self.user_root / "results"))
        os.environ.setdefault("KRONOS_LOGS_DIR", str(self.user_root / "logs"))
        os.environ.setdefault("KRONOS_MODELS_DIR", str(self.user_root / "models"))
        token = self.load_tushare_config().get("tushare", {}).get("token", "")
        if token:
            os.environ["TUSHARE_TOKEN"] = str(token)

    def _discover_source_config_dir(self) -> Path | None:
        configured = os.environ.get("KRONOS_SOURCE_CONFIG_DIR") or os.environ.get("KRONOS_LEGACY_CONFIG_DIR")
        if configured:
            config_dir = Path(configured).expanduser()
            if config_dir.name == "config" and config_dir.exists():
                return config_dir
            if (config_dir / "config").exists():
                return config_dir / "config"

        for parent in [self.project_root, *self.project_root.parents]:
            config_dir = parent / "config"
            if parent == self.project_root:
                continue
            if (parent / "lumo_app.py").exists() and config_dir.exists():
                return config_dir
        return None

    def _bootstrap_desktop_user_configs(self) -> None:
        if os.environ.get("KRONOS_DESKTOP") != "tauri":
            return
        if not self.source_config_dir:
            return
        for filename in ("llm_config.json", "tushare_config.json"):
            user_path = self.user_config_dir / filename
            source_path = self.source_config_dir / filename
            if user_path.exists() or not source_path.exists():
                continue
            try:
                payload = self._load_json(source_path)
            except Exception:
                continue
            if payload:
                self._save_user_config(filename, payload)

    def _candidate_paths(self, filename: str) -> list[Path]:
        paths = [self.user_config_dir / filename]
        if self.source_config_dir and self.source_config_dir != self.user_config_dir:
            paths.append(self.source_config_dir / filename)
        if self.project_config_dir not in {self.user_config_dir, self.source_config_dir}:
            paths.append(self.project_config_dir / filename)
        return paths

    def _load_json(self, path: Path) -> dict[str, Any]:
        text = path.read_text(encoding="utf-8")
        try:
            loaded = json.loads(text)
        except json.JSONDecodeError:
            loaded = json.loads(_strip_json_comments(text))
        return loaded if isinstance(loaded, dict) else {}

    def _load_first(self, filename: str, defaults: dict[str, Any]) -> dict[str, Any]:
        for path in self._candidate_paths(filename):
            if not path.exists():
                continue
            try:
                return _deep_merge(defaults, self._load_json(path))
            except Exception:
                continue
        return dict(defaults)

    def _write_json(self, path: Path, payload: dict[str, Any]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            Path(tmp_name).replace(path)
        finally:
            Path(tmp_name).unlink(missing_ok=True)

    def _save_user_config(self, filename: str, payload: dict[str, Any]) -> Path:
        user_path = self.user_config_dir / filename
        self._write_json(user_path, payload)
        return user_path

    def load_llm_config(self) -> dict[str, Any]:
        cfg = self._load_first("llm_config.json", self.default_llm_config())
        cfg["enabled_models"] = [str(item) for item in cfg.get("enabled_models", []) if item]
        api_keys = cfg.get("api_keys") if isinstance(cfg.get("api_keys"), dict) else {}
        cfg["api_keys"] = {str(key): str(value or "") for key, value in api_keys.items()}
        return cfg

    def load_provider_config(self) -> dict[str, Any]:
        return self._load_first("llm_provider_config.json", {"providers": {}})

    def load_tushare_config(self) -> dict[str, Any]:
        cfg = self._load_first("tushare_config.json", self.default_tushare_config())
        # Desktop installs may already have an old placeholder token in the
        # user config. Do not let that shadow a real project/source token.
        if _looks_like_placeholder_token(_token_value(cfg)):
            for path in self._candidate_paths("tushare_config.json")[1:]:
                if not path.exists():
                    continue
                try:
                    candidate = self._load_json(path)
                except Exception:
                    continue
                candidate_token = _token_value(candidate)
                if not _looks_like_placeholder_token(candidate_token):
                    cfg = _deep_merge(cfg, {"tushare": {"token": candidate_token}})
                    break
        tushare = cfg.get("tushare") if isinstance(cfg.get("tushare"), dict) else {}
        cfg["tushare"] = {
            "token": str(tushare.get("token") or cfg.get("token") or ""),
            "timeout": int(tushare.get("timeout") or cfg.get("timeout") or 30),
            "retry_count": int(tushare.get("retry_count") or cfg.get("retry_count") or 3),
        }
        return _deep_merge(self.default_tushare_config(), cfg)

    def load_auto_follow_config(self) -> dict[str, Any]:
        from webui.services.paper_auto_follow_service import normalize_config

        return normalize_config(self._load_first("paper_auto_follow.json", self.default_auto_follow_config()))

    def save_auto_follow_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        from webui.services.paper_auto_follow_service import normalize_config

        if not isinstance(payload, dict):
            raise ValueError("跟单设置必须为对象")
        # conditions 是完整的筛选快照，不能把用户已取消的筛选项合并回来。
        merged = normalize_config({**self.load_auto_follow_config(), **payload}, strict=True)
        path = self._save_user_config("paper_auto_follow.json", merged)
        return {"success": True, "path": str(path), "auto_follow": merged}

    def settings_payload(self) -> dict[str, Any]:
        llm = self.load_llm_config()
        provider_config = self.load_provider_config()
        tushare = self.load_tushare_config()
        configured_models = llm.get("enabled_models", [])
        enabled_models = set(configured_models)
        api_keys = llm.get("api_keys", {})
        raw_providers = provider_config.get("providers", {})
        raw_providers = raw_providers if isinstance(raw_providers, dict) else {}

        model_entries = []
        for provider_name, provider_cfg in raw_providers.items():
            if not isinstance(provider_cfg, dict):
                continue
            raw_models = provider_cfg.get("models", {})
            if not isinstance(raw_models, dict):
                continue
            for model_key, model_cfg in raw_models.items():
                if isinstance(model_cfg, dict):
                    model_entries.append((provider_name, provider_cfg, model_key, model_cfg))

        preset = LLM_PROVIDER_PRESETS[0]
        default_full_key = f"{preset['name']}/{preset['model_key']}"
        selected_entry = None
        if len(configured_models) == 1:
            selected_entry = next(
                (
                    entry
                    for entry in model_entries
                    if configured_models[0] == f"{entry[0]}/{entry[2]}"
                ),
                None,
            )
        if selected_entry is None and default_full_key in configured_models:
            selected_entry = next(
                (entry for entry in model_entries if f"{entry[0]}/{entry[2]}" == default_full_key),
                None,
            )
        if selected_entry is None:
            selected_entry = next(
                (
                    entry
                    for full_key in configured_models
                    for entry in model_entries
                    if full_key == f"{entry[0]}/{entry[2]}"
                ),
                None,
            )
        if selected_entry is None:
            selected_entry = next(
                (entry for entry in model_entries if f"{entry[0]}/{entry[2]}" == default_full_key),
                None,
            )
        if selected_entry is None:
            selected_entry = next(
                (entry for entry in model_entries if entry[1].get("enabled")),
                model_entries[0] if model_entries else None,
            )
        if selected_entry is None:
            selected_entry = (
                preset["name"],
                {
                    "preset_id": preset["id"],
                    "enabled": True,
                    "base_url": preset["base_url"],
                    "protocol": preset["protocol"],
                    "default_timeout": 90,
                    "models": {},
                },
                preset["model_key"],
                {
                    "model_id": preset["model_id"],
                    "endpoint": preset["endpoint"],
                },
            )

        providers = []
        active_enabled_models = []
        if selected_entry:
            provider_name, provider_cfg, model_key, model_cfg = selected_entry
            full_key = f"{provider_name}/{model_key}"
            if full_key in enabled_models:
                active_enabled_models.append(full_key)
            provider_key = api_keys.get(provider_name, "")
            providers.append({
                "name": provider_name,
                "preset_id": provider_cfg.get("preset_id", ""),
                "enabled": bool(provider_cfg.get("enabled", False)),
                "base_url": provider_cfg.get("base_url", ""),
                "api_style": provider_cfg.get("api_style", "openai"),
                "protocol": _normalize_llm_protocol(provider_cfg.get("protocol") or provider_cfg.get("api_style", "openai")),
                "default_timeout": provider_cfg.get("default_timeout"),
                "has_api_key": bool(provider_key),
                "api_key_masked": _mask_secret(provider_key),
                "models": [{
                    "key": model_key,
                    "full_key": full_key,
                    "selected": full_key in enabled_models,
                    "model_id": model_cfg.get("model_id", ""),
                    "description": model_cfg.get("description", ""),
                    "max_tokens": model_cfg.get("max_tokens"),
                    "endpoint": model_cfg.get("endpoint", ""),
                    "timeout": model_cfg.get("timeout"),
                    "request_format": model_cfg.get("request_format", ""),
                    "retry_enabled": model_cfg.get("retry_enabled"),
                    "retry_times": model_cfg.get("retry_times"),
                }],
            })

        token = tushare.get("tushare", {}).get("token", "")
        configured = bool(token) and not _looks_like_placeholder_token(token)
        return {
            "llm": {
                "enabled_models": active_enabled_models,
                "providers": providers,
                "protocols": LLM_PROTOCOLS,
                "provider_presets": LLM_PROVIDER_PRESETS,
                "configured": bool(
                    active_enabled_models
                    and providers
                    and providers[0]["enabled"]
                    and providers[0]["has_api_key"]
                    and providers[0]["models"][0]["model_id"]
                ),
                "config_path": str(self.user_config_dir / "llm_config.json"),
            },
            "tushare": {
                "configured": configured,
                "token_masked": _mask_secret(token),
                "timeout": tushare.get("tushare", {}).get("timeout", 30),
                "retry_count": tushare.get("tushare", {}).get("retry_count", 3),
                "data_settings": tushare.get("data_settings", {}),
                "default_params": tushare.get("default_params", {}),
                "config_path": str(self.user_config_dir / "tushare_config.json"),
            },
            "auto_follow": self.load_auto_follow_config(),
        }

    @staticmethod
    def _normalize_provider_config(providers: Any) -> dict[str, Any]:
        """把前端提交的 providers 规范化为 llm_provider_config.json 结构。

        整表覆盖语义:提交里不含的 provider/model 即视为删除。空值字段按缺省剔除,
        数值字段尽量转 int。provider 名 / 模型 key / model_id 为空的条目跳过。
        """
        def _int_or_none(value: Any) -> int | None:
            try:
                if value is None or (isinstance(value, str) and not value.strip()):
                    return None
                return int(value)
            except (TypeError, ValueError):
                return None

        def _str(value: Any) -> str:
            return str(value or "").strip()

        normalized: dict[str, Any] = {}
        supported_protocols = {protocol["value"] for protocol in LLM_PROTOCOLS}
        items = providers.items() if isinstance(providers, dict) else (
            ((p.get("name"), p) for p in providers) if isinstance(providers, list) else []
        )
        for provider_name, provider_cfg in items:
            name = _str(provider_name) or _str((provider_cfg or {}).get("name"))
            if not name or not isinstance(provider_cfg, dict):
                continue
            protocol = _normalize_llm_protocol(provider_cfg.get("protocol") or provider_cfg.get("api_style"))
            if protocol not in supported_protocols:
                raise ValueError(f"不支持的模型协议：{protocol}")
            raw_preset_id = _str(provider_cfg.get("preset_id"))
            out_provider: dict[str, Any] = {
                "enabled": bool(provider_cfg.get("enabled", False)),
                "base_url": _str(provider_cfg.get("base_url")),
                "protocol": protocol,
                # Retain the legacy key for older readers. Protocol-aware readers
                # prefer `protocol`; OpenAI-compatible legacy configs keep working.
                "api_style": "dashscope" if protocol == "dashscope" else "openai",
            }
            if raw_preset_id:
                out_provider["preset_id"] = raw_preset_id
            default_timeout = _int_or_none(provider_cfg.get("default_timeout"))
            if default_timeout is not None:
                out_provider["default_timeout"] = default_timeout

            out_models: dict[str, Any] = {}
            raw_models = provider_cfg.get("models")
            model_items = raw_models.items() if isinstance(raw_models, dict) else (
                ((m.get("key"), m) for m in raw_models) if isinstance(raw_models, list) else []
            )
            for model_key, model_cfg in model_items:
                key = _str(model_key) or _str((model_cfg or {}).get("key"))
                if not key or not isinstance(model_cfg, dict):
                    continue
                model_id = _str(model_cfg.get("model_id"))
                if not model_id:
                    continue
                out_model: dict[str, Any] = {"model_id": model_id}
                description = _str(model_cfg.get("description"))
                if description:
                    out_model["description"] = description
                endpoint = _str(model_cfg.get("endpoint"))
                if endpoint:
                    out_model["endpoint"] = endpoint
                request_format = _str(model_cfg.get("request_format"))
                if request_format:
                    out_model["request_format"] = request_format
                max_tokens = _int_or_none(model_cfg.get("max_tokens"))
                if max_tokens is not None:
                    out_model["max_tokens"] = max_tokens
                timeout = _int_or_none(model_cfg.get("timeout"))
                if timeout is not None:
                    out_model["timeout"] = timeout
                retry_times = _int_or_none(model_cfg.get("retry_times"))
                if retry_times is not None:
                    out_model["retry_times"] = retry_times
                if model_cfg.get("retry_enabled") is not None:
                    out_model["retry_enabled"] = bool(model_cfg.get("retry_enabled"))
                out_models[key] = out_model

            out_provider["models"] = out_models
            normalized[name] = out_provider
        return {"providers": normalized}

    def save_llm_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        current = self.load_llm_config()
        enabled = payload.get("enabled_models", current.get("enabled_models", []))
        if isinstance(enabled, str):
            enabled = [enabled]
        api_keys = dict(current.get("api_keys", {}))
        for provider, key in (payload.get("api_keys") or {}).items():
            key_text = str(key or "").strip()
            if key_text:
                api_keys[str(provider)] = key_text
            elif payload.get("clear_empty_api_keys"):
                api_keys.pop(str(provider), None)

        provider_payload = None
        if "providers" in payload:
            raw_providers = payload.get("providers")
            provider_items = raw_providers if isinstance(raw_providers, list) else []
            explicitly_cleared = {
                str(provider).strip()
                for provider, key in (payload.get("api_keys") or {}).items()
                if payload.get("clear_empty_api_keys") and not str(key or "").strip()
            }
            for item in provider_items:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or "").strip()
                old_name = str(item.get("original_name") or "").strip()
                if old_name and name and old_name != name:
                    if name not in explicitly_cleared and name not in api_keys and old_name in api_keys:
                        api_keys[name] = api_keys[old_name]
                    api_keys.pop(old_name, None)
            provider_payload = self._normalize_provider_config(raw_providers)
            active_provider_names = set(provider_payload["providers"])
            api_keys = {name: key for name, key in api_keys.items() if name in active_provider_names}

        enabled_models = [str(item) for item in enabled if item]
        if provider_payload is not None:
            valid_models = {
                f"{name}/{model_key}"
                for name, provider in provider_payload["providers"].items()
                for model_key in provider["models"]
            }
            enabled_models = [item for item in enabled_models if item in valid_models]
        enabled_models = enabled_models[:1]

        saved = {
            "enabled_models": enabled_models,
            "api_keys": api_keys,
        }
        path = self._save_user_config("llm_config.json", saved)

        # 可选:同时落盘 Provider 定义(地址 / 模型名称 / 描述等)。整表覆盖,
        # 不传则保持现有行为(向后兼容“仅改 Key”)。
        if provider_payload is not None:
            self._save_user_config("llm_provider_config.json", provider_payload)

        return {"success": True, "path": str(path), "settings": self.settings_payload()}

    def test_llm_provider(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Probe an unsaved provider/model configuration without persisting secrets."""
        raw_provider = payload.get("provider", payload)
        provider_list = [raw_provider] if isinstance(raw_provider, dict) else []
        provider_payload = self._normalize_provider_config(provider_list)
        if len(provider_payload["providers"]) != 1:
            return {"success": False, "error": "请填写一个完整的模型供应商配置"}
        name, provider = next(iter(provider_payload["providers"].items()))
        if not provider.get("base_url"):
            return {"success": False, "error": "请先填写接口地址"}
        model_key, model = next(iter(provider["models"].items()), (None, None))
        if not model_key or not model:
            return {"success": False, "error": "请至少填写一个模型 ID"}
        api_key = str(payload.get("api_key") or "").strip()
        if not api_key:
            saved_keys = self.load_llm_config().get("api_keys", {})
            api_key = saved_keys.get(name, "") or saved_keys.get(str(raw_provider.get("original_name") or ""), "")
        if not api_key:
            return {"success": False, "error": "请先填写 API Key"}
        model["api_key"] = api_key
        model.setdefault("timeout", provider.get("default_timeout", 20))
        model["retry_times"] = 1
        try:
            from analysis.llm_service import LLMProviderFactory

            client = LLMProviderFactory.create_provider(name, provider)
            ok, response = client.call_api("请只回复：连接成功", model, max_tokens=64)
        except Exception as exc:  # noqa: BLE001 - report adapter/config errors without secrets
            error = str(exc).replace(api_key, "[已隐藏]") if api_key else str(exc)
            return {"success": False, "error": f"协议配置失败：{error[:240]}"}
        if ok:
            return {"success": True, "message": "连接成功"}
        error = str(response).replace(api_key, "[已隐藏]") if api_key else str(response)
        return {"success": False, "error": error[:400]}

    def save_tushare_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        current = self.load_tushare_config()
        tushare = dict(current.get("tushare", {}))
        token_value = payload.get("token")
        if isinstance(token_value, str) and token_value.strip():
            tushare["token"] = token_value.strip()
        elif payload.get("clear_token"):
            tushare["token"] = ""

        for key, default in (("timeout", 30), ("retry_count", 3)):
            try:
                tushare[key] = max(1, int(payload.get(key, tushare.get(key, default))))
            except (TypeError, ValueError):
                tushare[key] = default

        saved = _deep_merge(current, {"tushare": tushare})
        path = self._save_user_config("tushare_config.json", saved)
        if tushare.get("token"):
            os.environ["TUSHARE_TOKEN"] = str(tushare["token"])
        elif payload.get("clear_token"):
            os.environ.pop("TUSHARE_TOKEN", None)
        # Token 变更后清掉 tushare 客户端缓存,让新 Token 立即生效(否则要重启 App
        # 才能甩掉首次构建的失败客户端 / 失败 latch)。
        try:
            from data_store import tushare_client
            tushare_client.reset()
        except Exception:  # noqa: BLE001 — 重置失败不应阻断保存
            pass
        result = {"success": True, "path": str(path), "settings": self.settings_payload()}
        if payload.get("verify") and tushare.get("token"):
            result["token_check"] = self._verify_token(str(tushare["token"]))
        return result

    def _verify_token(self, token: str) -> dict:
        verifier = self._token_verifier
        if verifier is None:
            from data_store import tushare_client
            verifier = tushare_client.verify_token
        try:
            return verifier(token)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}
