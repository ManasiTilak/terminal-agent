"""The composition root: the only module that wires concrete parts together.

The CLI and the eval runner both start sessions through :func:`open_runtime`, so a
headless eval run exercises exactly the same agent as an interactive session.

The provider SDKs and the MCP SDK are imported only when they are used. Together they
take well over a second to import, which `tagent --version`, `tagent sessions` and
sessions without MCP servers should not pay for.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from terminal_agent.agent import Agent, AgentLimits, EventSink, build_system_prompt
from terminal_agent.config import ConfigError, Settings, default_config_path
from terminal_agent.context import CompactionPolicy
from terminal_agent.llm import Provider
from terminal_agent.llm.pricing import PriceBook
from terminal_agent.permissions import Approver, PermissionGate
from terminal_agent.session import SessionError, SessionMeta, SessionStore
from terminal_agent.tools import Tool, ToolContext, ToolRegistry, Workspace, builtin_tools


@dataclass
class Runtime:
    agent: Agent
    session_id: str
    session_path: Path
    workspace: Workspace
    notices: list[str] = field(default_factory=list)
    """Things the user should know about startup, such as an MCP server that failed."""


def build_provider(settings: Settings, env: Mapping[str, str] | None = None) -> Provider:
    env = os.environ if env is None else env
    model = settings.resolved_model
    if settings.provider == "anthropic":
        if not (env.get("ANTHROPIC_API_KEY") or env.get("ANTHROPIC_AUTH_TOKEN")):
            raise ConfigError(
                "ANTHROPIC_API_KEY is not set. Export it, or configure another provider in "
                f"{default_config_path()}."
            )
        from terminal_agent.llm.anthropic import AnthropicOptions, AnthropicProvider

        a = settings.anthropic
        return AnthropicProvider(
            AnthropicOptions(
                model=model,
                max_tokens=a.max_tokens,
                effort=a.effort,
                thinking_display=a.thinking_display,
                refusal_fallback=a.refusal_fallback,
            )
        )
    o = settings.openai
    if o.base_url is None and not env.get(o.api_key_env):
        # A local server set through base_url usually needs no key; OpenAI itself does.
        raise ConfigError(f"{o.api_key_env} is not set.")
    from terminal_agent.llm.openai_compat import OpenAICompatProvider, OpenAIOptions

    return OpenAICompatProvider(
        OpenAIOptions(
            model=model,
            base_url=o.base_url,
            api_key=env.get(o.api_key_env),
            max_tokens=o.max_tokens,
        )
    )


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "terminal-agent"


async def connect_mcp(settings: Settings, stack: AsyncExitStack) -> tuple[list[Tool], list[str]]:
    """Start the enabled MCP servers; return their tools and a notice per failed server.
    The connections close when ``stack`` does."""
    servers = {name: s for name, s in settings.mcp_servers.items() if s.enabled}
    if not servers:
        return [], []
    from terminal_agent.mcp_tools import McpConnections, McpServerSpec

    specs = [
        McpServerSpec(name=name, command=s.command, args=tuple(s.args), env=s.env, url=s.url)
        for name, s in servers.items()
    ]
    mcp = await stack.enter_async_context(McpConnections(specs, log_dir=state_dir() / "logs"))
    failures = [f"MCP server '{n}' failed to start: {e}" for n, e in mcp.errors.items()]
    return list(mcp.tools), failures


@asynccontextmanager
async def open_runtime(
    settings: Settings,
    *,
    workspace: Path,
    approver: Approver,
    sink: EventSink,
    store: SessionStore,
    resume: str | None = None,
    provider: Provider | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> AsyncIterator[Runtime]:
    """Start (or resume) a session and yield a ready agent. Closes MCP connections and
    the session file on exit."""
    ws = Workspace(workspace)
    provider = provider or build_provider(settings)
    notices: list[str] = []

    async with AsyncExitStack() as stack:
        mcp_tools, failures = await connect_mcp(settings, stack)
        notices.extend(failures)
        registry = ToolRegistry([*builtin_tools(), *mcp_tools])
        fingerprint = registry.fingerprint()

        if resume is None:
            session_id = store.new_id()
            system_prompt = build_system_prompt(ws.root)
            writer = store.create(
                SessionMeta(
                    id=session_id,
                    created_at=datetime.now(UTC),
                    workspace=str(ws.root),
                    provider=provider.name,
                    model=provider.model,
                    system_prompt=system_prompt,
                    tools_fingerprint=fingerprint,
                )
            )
            history = []
            loaded = None
        else:
            session_id = resume
            loaded = store.load(resume)
            if loaded.meta.workspace != str(ws.root):
                raise SessionError(
                    f"session {resume} belongs to {loaded.meta.workspace}; run from there"
                )
            loaded, writer = store.resume(
                resume, provider=provider.name, model=provider.model, tools_fingerprint=fingerprint
            )
            system_prompt = loaded.meta.system_prompt
            history = loaded.messages
            if loaded.tools_fingerprint != fingerprint:
                # Thinking blocks are bound to the tool set that produced them; replaying
                # them with a different one is rejected, so drop them once here.
                history = [m.without_thinking() for m in history]
                notices.append(
                    "The tool set changed since this session ran, so earlier reasoning blocks "
                    "were dropped from the history."
                )

        try:
            prices = PriceBook({m: p.to_price() for m, p in settings.pricing.items()})
            agent = Agent(
                provider=provider,
                system_prompt=system_prompt,
                registry=registry,
                gate=PermissionGate(settings.permission_mode, approver),
                tool_context=ToolContext(
                    workspace=ws,
                    shell_timeout_seconds=settings.limits.shell_timeout_seconds,
                    env=dict(extra_env or {}),
                ),
                sink=sink,
                prices=prices,
                compaction=CompactionPolicy(settings.context.compact_at_tokens),
                recorder=writer,
                history=history,
                limits=AgentLimits(max_steps_per_turn=settings.limits.max_steps_per_turn),
            )
            if loaded is not None:
                agent.usage.usage, agent.usage.cost = loaded.usage, loaded.cost
            yield Runtime(agent, session_id, writer.path, ws, notices)
        finally:
            writer.close()
