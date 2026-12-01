"""User configuration, loaded from one TOML file and validated strictly.

Only the user's own config file is read, never one from the workspace: a cloned
repository must not be able to switch on full-auto mode or register an MCP server that
runs arbitrary commands. Unknown keys are errors, so a typo fails loudly instead of
being silently ignored.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from terminal_agent.llm.pricing import Price
from terminal_agent.permissions import PermissionMode


class ConfigError(Exception):
    pass


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AnthropicSettings(_Section):
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = "high"
    thinking_display: Literal["summarized", "updates", "omitted"] | None = "summarized"
    refusal_fallback: bool = True
    max_tokens: int = Field(default=64_000, ge=1_024)


class OpenAISettings(_Section):
    base_url: str | None = None
    """For example ``http://localhost:11434/v1`` for Ollama."""
    api_key_env: str = "OPENAI_API_KEY"
    max_tokens: int | None = Field(default=None, ge=256)


class ContextSettings(_Section):
    compact_at_tokens: int = Field(default=150_000, ge=10_000)


class LimitSettings(_Section):
    max_steps_per_turn: int = Field(default=100, ge=1)
    shell_timeout_seconds: int = Field(default=120, ge=1, le=1800)


class PriceSettings(_Section):
    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_read: float = Field(default=0, ge=0)
    cache_write: float = Field(default=0, ge=0)

    def to_price(self) -> Price:
        return Price(self.input, self.output, self.cache_read, self.cache_write)


class McpServerSettings(_Section):
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    """Streamable HTTP endpoint, as an alternative to ``command``."""
    enabled: bool = True

    @model_validator(mode="after")
    def _one_transport(self) -> McpServerSettings:
        if (self.command is None) == (self.url is None):
            raise ValueError("set exactly one of 'command' or 'url'")
        return self


DEFAULT_ANTHROPIC_MODEL = "claude-opus-5-5"


class Settings(_Section):
    provider: Literal["anthropic", "openai"] = "anthropic"
    model: str | None = None
    """Required for ``openai``; defaults to ``DEFAULT_ANTHROPIC_MODEL`` for ``anthropic``."""
    permission_mode: PermissionMode = PermissionMode.DEFAULT
    anthropic: AnthropicSettings = AnthropicSettings()
    openai: OpenAISettings = OpenAISettings()
    context: ContextSettings = ContextSettings()
    limits: LimitSettings = LimitSettings()
    pricing: dict[str, PriceSettings] = Field(default_factory=dict)
    mcp_servers: dict[str, McpServerSettings] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _model_for_provider(self) -> Settings:
        if self.provider == "openai" and not self.model:
            raise ValueError("provider 'openai' needs an explicit model name")
        return self

    @property
    def resolved_model(self) -> str:
        return self.model or DEFAULT_ANTHROPIC_MODEL


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "terminal-agent" / "config.toml"


def load_settings(path: Path | None = None, overrides: dict[str, Any] | None = None) -> Settings:
    """Read ``path`` (default: the XDG config file, if it exists) and apply overrides
    such as command-line flags on top."""
    data: dict[str, Any] = {}
    config_path = path or default_config_path()
    if config_path.exists():
        try:
            data = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{config_path} is not valid TOML: {exc}") from exc
    elif path is not None:
        raise ConfigError(f"config file {path} does not exist")
    data.update({k: v for k, v in (overrides or {}).items() if v is not None})
    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"invalid configuration in {config_path}:\n{exc}") from exc
