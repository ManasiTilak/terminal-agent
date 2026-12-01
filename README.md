# terminal-agent

A coding agent for the terminal, written from scratch in Python. You give it a task in
plain English. It reads your code, edits files and runs commands, asking before anything
that changes your machine. Every write and command goes through a permission check you
can see and control.

An abridged session:

```
$ tagent
tagent · claude-opus-5-5 · mode default · Session 20261128-093016-af5070
> the tests in tests/test_pager.py fail, fix the bug
⏺ Run: pytest -q tests/test_pager.py
  ⎿ Exit code: 1 … 2 failed, 3 passed
⏺ Read pager.py
⏺ Edit pager.py
╭─ Allow edit_file? ─────────────────────────────╮
│ Edit pager.py                                  │
│ write needs approval in default mode           │
╰────────────────────────────────────────────────╯
  [y]es / [a]lways allow edit_file calls this session / [n]o / [f] no, with feedback: y
⏺ Run: pytest -q tests/test_pager.py
  ⎿ Exit code: 0 … 5 passed
The last page was computed with an off-by-one; `pages()` now uses ceiling division.
12.4k in (9.8k cached) · 1.1k out · $0.0712 (session $0.0712)
```

It is a portfolio project. It is meant to be read as well as used, so the
architecture, the trade-offs and the known weaknesses are written down below rather than
left for you to discover.

## What it does

- **Streaming agent loop** with tool calls, interruption (Ctrl-C) that always leaves a
  valid conversation, retries on malformed tool input, and a step limit per turn.
- **Six built-in tools**: `read_file`, `write_file`, `edit_file` (exact string
  replacement), `list_files`, `grep` (all confined to the workspace, `.gitignore` aware)
  and `run_shell`.
- **Permission modes**: `read-only`, `default`, `accept-edits` and `full-auto`, plus
  "always allow this for the session" answers. Commands that look destructive always ask.
- **Context management**: token use is tracked from the provider's own counts, and long
  sessions are summarised automatically before they hit the context limit.
- **Sessions** saved as JSONL; resume one with `--resume ID` or `-c`.
- **Two providers**: Anthropic (adaptive thinking, prompt caching, effort levels,
  server-side refusal fallback) and any OpenAI-compatible endpoint (OpenAI, Ollama,
  vLLM, LM Studio and so on).
- **MCP client**: tools from MCP servers you configure (stdio or HTTP) show up next to the
  built-in ones.
- **Task suite**: 15 small coding tasks with hidden checkers, run with `tagent eval`,
  which reports a pass rate, cost and steps per task.
- **Cost reporting** per turn and per session.

What it does not have: a full-screen TUI, image input, web search, sub-agents, or a
sandbox. See [Limitations](#limitations).

## Quick start

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```sh
git clone <this repo> && cd terminal-agent
uv tool install .                 # puts `tagent` on your PATH
export ANTHROPIC_API_KEY=sk-ant-...
cd ~/some/project && tagent
```

Or run it from the checkout without installing: `uv run tagent --workspace ~/some/project`.

## Usage

```sh
tagent                              # interactive session in the current directory
tagent -p "what does src/app.py do?"  # one prompt, answer on stdout, then exit
tagent -c                           # continue the latest session for this directory
tagent --resume 20261128-093016-af5070
tagent sessions                     # list saved sessions
tagent --mode accept-edits          # see the modes below
```

`-p` mode can't ask questions, so anything that would need approval is refused and the
model is told why. Pass `--mode accept-edits` or `--mode full-auto` to let it act. The
exit code is 0 only if the turn completed, which makes it usable in scripts.

Inside a session:

| Command | |
|---|---|
| `/help` | list commands |
| `/cost` | tokens and cost so far, and the current context size |
| `/compact` | summarise the conversation now to free context |
| `/mode [MODE]` | show or change the permission mode |
| `/session` | session id and file |
| `/new` | start a fresh session |
| `/exit` | quit (Ctrl-D works too) |

Ctrl-C while the agent works interrupts the turn. Unfinished tool calls are recorded as
interrupted, so the next prompt continues from a valid state.

### Permission modes

| Mode | Reads | File edits | Commands | MCP tools |
|---|---|---|---|---|
| `read-only` | run | refused | read-only ones run, others refused | refused |
| `default` | run | ask | read-only ones run, others ask | ask |
| `accept-edits` | run | run | read-only ones run, others ask | ask |
| `full-auto` | run | run | run | run |

In every mode, a command that matches a destructive pattern (`rm -rf /`, `sudo`,
`git push --force`, `curl … | sh`, `git reset --hard` and others) asks, and can't be
"always allowed".

A command counts as read-only only if every part of it is on an allowlist of reading
programs (`ls`, `cat`, `grep`, `rg`, `git status`, `git diff`, …) used without an option
that writes or runs something (`sort -o`, `rg --pre`, `find -exec`, `git diff --output`,
…), and it has no command substitution, output redirect or environment override.
Anything the classifier can't parse needs approval.

"Always allow" remembers the command words, so allowing `pytest -q` also allows
`pytest -x tests/`. For `pytest && rm -r build` it asks you to allow both `pytest` and
`rm`. A command with redirects, substitutions or environment overrides can only be
remembered as that exact command.

## Configuration

One optional TOML file at `~/.config/terminal-agent/config.toml` (or
`$XDG_CONFIG_HOME/terminal-agent/config.toml`, or `--config PATH`). Every key is
optional and unknown keys are an error.

```toml
provider = "anthropic"          # or "openai"
model = "claude-opus-5-5"
permission_mode = "default"

[anthropic]
effort = "high"                 # low | medium | high | xhigh | max
thinking_display = "summarized" # summarized | updates | omitted
refusal_fallback = true         # retry refused requests on a fallback model server-side
max_tokens = 64000

[openai]                        # used when provider = "openai"
base_url = "http://localhost:11434/v1"   # Ollama; leave out for OpenAI itself
api_key_env = "OPENAI_API_KEY"

[context]
compact_at_tokens = 150000      # summarise once the prompt passes this size

[limits]
max_steps_per_turn = 100
shell_timeout_seconds = 120

[pricing."my-local-model"]      # USD per million tokens, for models the price table lacks
input = 0
output = 0

[mcp_servers.github]
command = "npx"
args = ["-y", "@modelcontextprotocol/server-github"]
env = { GITHUB_TOKEN = "..." }

[mcp_servers.docs]
url = "https://example.com/mcp"
```

The config is only ever read from your own config directory, never from the project
you're working in. A repository you cloned can't add MCP servers or switch the
permission mode.

The agent does read `AGENTS.md` (or `CLAUDE.md`) from the workspace root into its system
prompt, because that's how projects tell agents about their conventions. That file is
untrusted input from whoever wrote the repo. See [Security model](#security-model).

## How it works

```
cli        terminal UI, approval prompts, `tagent eval` and `tagent sessions`
 │
evals      task loader, runner, hidden checkers, report
 │
bootstrap  composition root: builds everything from Settings
 │
agent ─ config
 │      the loop: call model → run tools → repeat; compaction; events
 │
permissions ─ mcp_tools ─ context ─ session
 │            policy + gate, MCP client, compaction, JSONL store
 │
tools      file, search and shell tools, workspace confinement, shell classifier
 │
llm        Provider protocol, Anthropic and OpenAI-compatible adapters, pricing
 │
domain     messages, content blocks, usage: plain frozen data
```

Each layer imports only from layers below it. `import-linter` enforces this in CI, so
for example `agent` can't reach into the terminal UI and `tools` can't know about
permissions.

**One turn** of `Agent.run_turn`:

1. Compact the history first if the next prompt would be too large.
2. Append the user's message.
3. Stream a completion. Text and thinking deltas go to the UI as they arrive.
4. If the model called tools, check each call with the permission gate, run the allowed
   ones, and append one message with every result (denials and errors included, so the
   model can adapt).
5. Repeat from 3 until the model stops calling tools, refuses, runs out of output tokens,
   or hits the step limit.

The history is append-only, and the system prompt and tool list are fixed for the
lifetime of a session. This is deliberate. It keeps the prompt cache warm, which makes
calls after the first much cheaper. It also keeps Anthropic's thinking blocks valid,
because they are bound to the exact conversation that produced them. The only time the
history is rewritten is compaction, which replaces all of it with a summary.

The reasoning behind these and the other main choices is in
[docs/design.md](docs/design.md).

## Security model

**This is a set of guard rails, not a sandbox.** Commands run as you, with your files,
your network and your credentials.

What it does protect against:

- File tools can't read or write outside the workspace. Paths are resolved, symlinks
  included, before the check.
- File edits refuse to overwrite a file that changed since the model last read it.
- Writes and non-read-only commands ask first in `default` mode.
- Destructive-looking commands always ask, in every mode.
- Project files can't change the agent's configuration.

What it does not protect against:

- **Read-only commands read anything you can.** `cat ~/.ssh/id_rsa` is read-only and runs
  without asking in `default` mode. The file tools are confined to the workspace; the
  shell is not.
- **Anything you approve can do anything.** Allowing `pytest` lets the code in the repo
  run. Allowing `npm install` runs install scripts. That is what those commands do.
- **The destructive patterns can be evaded.** They catch accidents, not a model that's
  trying to get around them. Writing a script and running it gets past any pattern
  list.
- **Git configuration can run programs.** A repository whose `.git/config` sets
  `core.fsmonitor` or a diff driver can run code on `git status` or `git diff`. A cloned
  repo doesn't carry `.git/config`, but a copied directory or archive can.
- **Prompt injection.** Text in files the agent reads (including `AGENTS.md`) can try to
  steer the model. The permission prompts are the defence. `full-auto` removes them.
- **MCP servers are programs you chose to run.** Their tools always count as external
  and ask outside `full-auto`, but the servers themselves run with your permissions.

Use `full-auto` and `tagent eval` only in a container or VM, or on a repository you
trust and have committed.

## Evals

`evals/tasks/` holds 15 small, realistic coding tasks: fixing bugs, implementing a
function to spec, refactors, writing tests that must catch planted mutants, reading
logs, git housekeeping and so on. Each task has a starting repo, a prompt, a hidden
checker and a reference solution. [evals/README.md](evals/README.md) has the format and
how to add a task.

```sh
uv run tagent eval --self-test         # validate the checkers, no model calls
uv run tagent eval --jobs 4            # run the suite with the configured model
uv run tagent eval --only 01-fix-pagination,12-fix-async --model claude-sonnet-5-5
```

A run writes `results.jsonl`, a Markdown report and every session transcript to
`eval-results/<time>/`. The self-test checks that each checker fails on the untouched
repo and passes on the reference solution, so a broken checker can't quietly count as a
pass.

**No pass rate is published here yet.** The suite has only been run against a scripted
model in the tests. A full run with the default model should cost a few dollars, but
that is an estimate, not a measurement.

The tasks are small, single-repo and Python-only. A high score shows the loop and tools
work. It does not show the agent is good at large, messy codebases.

## Development

```sh
uv sync
uv run pytest                  # everything, about 20 s
uv run pytest -m "not slow"    # skip the task self-tests, about 4 s
uv run ruff check . && uv run ruff format --check .
uv run mypy                    # strict, src and tests
uv run lint-imports            # the layer contract above
```

The tests never call a real API. Provider adapters are tested against recorded
server-sent event streams through a mock HTTP transport, and the agent loop runs against
a scripted provider that replays canned completions. That covers tool calls, refusals,
truncation, malformed tool input, interruption and compaction.

```
src/terminal_agent/
  domain.py        messages, content blocks, usage
  llm/             Provider protocol, anthropic.py, openai_compat.py, pricing, scripted
  tools/           base contract, files, search, shell, shell_risk, workspace, registry
  permissions/     policy (pure function) and gate (asks, remembers)
  context/         token budget and compaction
  session/         JSONL session store
  mcp_tools/       MCP client and tool adapter
  agent/           loop, events, system prompt
  config.py        Settings and TOML loading
  bootstrap.py     composition root
  evals/           task format, runner, report, `tagent eval`
  cli/             REPL, -p mode, renderer, approver, argument parsing
tests/             one file per area, plus shared builders in helpers.py
evals/tasks/       the task suite
docs/design.md     design decisions and trade-offs
```

## Limitations

- No sandbox (see above). Container support would be the next step for `full-auto`.
- Line-based UI. No full-screen layout, no mouse, no inline diff review before applying.
- Tools run one at a time. Read-only calls could run in parallel; they don't yet.
- Compaction is all-or-nothing. After a summary, details the summary left out are gone.
  Raise `compact_at_tokens` if your model has a larger context window.
- The OpenAI-compatible adapter is the lowest common denominator: no thinking, no cache
  control, and the model must support function calling.
- Prices for unlisted models are unknown, so cost shows as "n/a" until you add them under
  `[pricing]`.
- Linux and macOS only (`run_shell` uses bash and process groups).

## License

MIT, see [LICENSE](LICENSE).
