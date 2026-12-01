# Design decisions

Short records of the choices that shape the code: what was decided, why, and what it
costs. Read these before changing the layer each one is about.

## 1. Python, strictly typed

Python 3.12+, managed with uv. `mypy --strict` over source and tests, ruff for lint and
format, frozen dataclasses and pydantic models for data.

**Why.** Both provider SDKs and the MCP SDK are first-class in Python, and so is the
tooling an agent needs (subprocesses, asyncio, TOML). Strict typing makes up for most of
what a compiled language would catch.

**Cost.** `tagent --version` takes about 0.35 s and starting a session about a second,
mostly importing the Anthropic SDK. A Go or Rust binary would start instantly and install
as one file.

## 2. No agent framework

The loop, the tool contract and the provider adapters are written directly against the
SDKs. No LangChain or similar.

**Why.** The interesting parts of a coding agent are exactly the parts a framework hides:
how history is kept valid across interruptions, when to compact, how permissions are
checked. Owning them is also what makes them testable here. The whole loop
(`agent/loop.py`) is about 300 lines.

**Cost.** Each provider needs its own adapter (`llm/anthropic.py`, `llm/openai_compat.py`),
and features a framework would give for free (other providers, structured tracing) are
missing.

## 3. One provider interface, Anthropic first

`llm.Provider` is a protocol with one method: `complete(request, on_delta) -> Completion`.
The domain types in `domain.py` are provider-neutral. Content each provider doesn't
understand travels as an `OpaqueBlock` and is only echoed back to the provider that made
it.

The Anthropic adapter uses what that API offers: adaptive thinking, effort levels,
prompt caching on the system prompt and the conversation, eager tool-input streaming,
and the server-side refusal fallback (on by default, `refusal_fallback = false` turns it
off). The OpenAI-compatible adapter is the lowest common denominator: text and function
calls.

**Why.** One interface keeps the loop free of provider checks. Leading with one provider
means its features are used properly rather than flattened to what every API shares.

**Cost.** Thinking blocks from Anthropic are dropped when talking to an OpenAI-compatible
model. Switching provider mid-session isn't supported; start a new session.

## 4. Append-only history, frozen system prompt and tools

Within a session the system prompt and the tool list never change, and messages are only
ever appended. The one exception is compaction (decision 5). When a session is resumed,
its stored system prompt is reused rather than rebuilt. If the tool set has changed since
(say an MCP server was added), thinking blocks are stripped from the old history once,
with a notice.

**Why.** Two reasons. First, prompt caching: every request shares the previous
request's prefix, so after the first call most input tokens are cache reads at a twentieth
of the price. Second, Anthropic binds thinking blocks to the conversation that produced
them. Editing earlier messages, reordering them or changing the tools makes the server
discard that reasoning. Append-only history avoids both problems without special cases.

**Cost.** Changing configuration mid-session (a new MCP server, an edited `AGENTS.md`)
only takes effect in a new session.

## 5. Simple compaction

When the next prompt is estimated to pass `compact_at_tokens`, the agent asks the model
for a structured summary and replaces the whole history with one message containing it.
The summary request is the normal conversation with one extra user message appended, so
it hits the cache and is valid for thinking. Compaction only runs at a turn boundary or
right after tool results were appended, never while a tool call is waiting for its result.

The prompt size comes from the provider's reported usage for everything up to the last
call, plus a rough characters/4 estimate for what was appended since. No tokenizer.

**Why.** Keeping a verbatim tail of recent messages after the summary looks better, but
the kept messages then follow different content than when they were produced, which
breaks the thinking-block binding from decision 4. A full summary is the simplest scheme
that keeps the history valid.

**Cost.** Details the summary leaves out are gone. The summary prompt asks for files,
commands, errors, decisions and next steps, but it is still lossy.

## 6. Permissions: a pure policy and a gate

Every tool describes a call before it runs: its effect (`read`, `write`, `execute`,
`external`), a one-line summary, warnings, whether it looks dangerous, and the `Rule`
an "always allow" answer would grant. `permissions.policy.decide` maps mode + assessment
+ session rules to allow, ask or deny. It is a pure function, tested as a matrix.
`PermissionGate` asks the approver when needed and remembers "always" answers.

Rules are sets of keys. A later call is allowed without asking only if all its keys were
granted. For shell commands the keys are the command words of the parts that aren't
read-only (`pytest`, `git commit`, `uv run pytest`), so `pytest && rm -r build` needs
both `pytest` and `rm`. Commands the classifier can't split safely can only be remembered
exactly.

**Why.** Keeping the decision pure means it can be tested exhaustively, and the terminal
approver, the scripted approver for tests and the refusing approver for `-p` mode are
interchangeable. Putting the rule on the assessment lets the approval prompt say exactly
what "always" grants without the UI knowing about any particular tool.

**Cost.** Rules last for the session only. There is no persistent allowlist, on purpose:
an allowlist that outlives the context it was granted in is how agents end up with more
permission than anyone meant to give.

## 7. The shell classifier is an allowlist with a real tokenizer

`tools/shell_risk.py` decides whether a command is read-only and whether it looks
destructive. It has its own small tokenizer that follows the shell's quoting rules,
because `shlex` can't tell a quoted `";"` (an argument) from a real `;` (a separator).
A command is read-only only if every part is an allowlisted program, named bare, with no
option that writes or runs something, and the command has no substitution, output
redirect (other than to `/dev/null`) or environment override. Globs passed to programs
with such options count as unsafe, because a file named `--pre=sh` turns `rg x *` into
code execution.

An earlier version used `shlex` and a denylist of options. Testing it found more than
twenty ways to run a write or another program as "read-only". Each one is now a
regression case in `tests/test_shell_risk.py`.

**Why.** Running reads without asking is what makes the default mode usable. It is only
safe if "read-only" errs towards asking.

**Cost.** Some harmless commands still ask (`sed -n 1,5p`, anything with `$(...)`). The
destructive-pattern list is best effort and documented as such.

## 8. Sessions are JSONL files, no database

Each session is one append-only file of typed records: start (with the system prompt,
model and tool fingerprint), messages, history replacements (compaction) and usage.
Loading tolerates a truncated last line, which is what a crash mid-write leaves behind.

**Why.** Sessions are written sequentially and read whole. A database adds a dependency
and a migration story for no query anyone needs. JSONL is greppable, diffable and easy
to inspect when debugging a transcript.

**Cost.** Listing sessions parses each listed file in full. That is fine for hundreds of
sessions and would need an index for tens of thousands.

## 9. Configuration comes only from the user

Settings are read from `~/.config/terminal-agent/config.toml` and command-line flags,
never from the workspace. Unknown keys are an error.

**Why.** A config file in the repository could add an MCP server (which is running a
program) or set `full-auto`. Cloning a repository must not be able to do that.
`AGENTS.md` is still read from the workspace, but only as text for the model; it can't
change settings.

## 10. MCP: client only, tools count as external

MCP servers configured by the user are started (stdio) or connected to (HTTP) at session
start. Each tool appears as `mcp__<server>__<tool>`. A server that fails to start is
reported and skipped; the session goes on without it. MCP tool calls are always
`external`, so they ask in every mode except `full-auto`.

**Why.** The agent can't know what a third-party tool does, so it treats every call as
consequential.

**Cost.** Read-only MCP tools ask too. A per-server trust setting would fix that; it
isn't built.

## 11. Evals with hidden checkers and a self-test

Each task's checker lives outside the repo the agent works in and is copied in only after
the agent has finished, so the agent can't read or edit it. `tagent eval --self-test`
runs every checker against the untouched repo (it must fail) and the reference solution
(it must pass). That self-test also runs in the test suite.

**Why.** An eval is only as good as its checkers. A checker that passes on the untouched
repo inflates the score without anyone noticing.

**Cost.** The runner isn't sandboxed: the agent runs in `full-auto` in a temporary
directory. Run evals in a container. Task setup assumes Linux or macOS with git
installed.

## 12. The layers are enforced, not just drawn

`import-linter` checks the contract in `pyproject.toml` on every CI run:
`cli → evals → bootstrap → agent, config → permissions, mcp_tools, context, session →
tools → llm → domain`. A module may import only from layers below it.

**Why.** Architecture diagrams go stale. A failing check doesn't.
