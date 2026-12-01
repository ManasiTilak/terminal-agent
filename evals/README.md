# Eval tasks

Fifteen small coding tasks for measuring the agent end to end: the model, the tools, the
permission plumbing and the loop together. Each run starts from a fresh copy of the
task's repo, gives the agent the prompt in `full-auto` mode, and then runs a checker the
agent never saw.

| Task | What it tests | Tags |
|---|---|---|
| 01-fix-pagination | Fix an off-by-one bug in pagination | bugfix |
| 02-implement-slugify | Implement a function from its docstring | feature |
| 03-add-cli-flag | Add a command-line option | feature, cli |
| 04-rename-function | Rename a function across several files | refactor, multi-file |
| 05-fix-csv-quoting | Fix broken CSV output | bugfix |
| 06-write-tests | Write tests that catch real bugs (checked against planted mutants) | tests |
| 07-log-summary | Write a log-processing script (checked on a log it never saw) | scripting |
| 08-ini-to-json | Migrate a config file and its loader | migration, multi-file |
| 09-speed-up-fib | Make a slow function fast | performance |
| 10-find-the-writer | Answer a question about a codebase | navigation |
| 11-extract-helper | Remove duplication without changing behaviour | refactor |
| 12-fix-async | Fix an async concurrency bug | bugfix, async |
| 13-git-housekeeping | Use git from the shell | shell, git |
| 14-add-discount | Add a feature across several modules | feature, multi-file |
| 15-fix-crash | Debug a crash by running the program | bugfix, shell |

## Running

```sh
uv run tagent eval --self-test               # check the checkers; no model calls
uv run tagent eval                           # all tasks, configured model
uv run tagent eval --jobs 4 --model claude-sonnet-5-5
uv run tagent eval --only 06-write-tests,13-git-housekeeping
```

Results go to `eval-results/<UTC time>/`:

- `report.md`: pass rate, then one row per task with status, steps, tool calls, tokens,
  cost and time, then the checker output for each failure.
- `results.jsonl`: the same data, one JSON object per task.
- `transcripts/`: the full session file for every task, readable with any JSON tool.

The exit code is 0 only if every task passed.

**Run evals in a container or VM.** The agent runs in `full-auto` mode with no prompts.
Each task gets its own temporary directory, but nothing stops a command from reaching
outside it.

## Task format

```
evals/tasks/NN-name/
  task.toml      title, prompt and limits
  repo/          the starting workspace
  check/         the checker; check.py exits 0 on success
  solution/      a reference solution: files laid over repo/, and optionally solve.sh
```

`task.toml`:

```toml
title = "Fix an off-by-one bug in pagination"
tags = ["bugfix"]
prompt = """
The tests in tests/test_pager.py fail. Find and fix the bug in pager.py.
"""
setup = "git init -q -b main && git add -A && git commit -q -m initial"  # optional
timeout_seconds = 900   # optional, default 900
max_steps = 60          # optional, default 60 model calls
```

After the agent finishes, `check/` is copied to `.eval-check/` in the workspace and run
there with the same Python that runs `tagent`. Anything the agent left at that path is
deleted first. Checkers use only the standard library, so tasks need nothing installed
beyond Python and git.

`setup` and `solve.sh` run with a fixed git identity and with your global git config
ignored, so they behave the same on every machine.

## Adding a task

1. Create the directory and write `task.toml` and `repo/`. Phrase the prompt the way a
   person would, and don't mention the checker.
2. Write `check/check.py`. Check behaviour, not wording: run the code, compare outputs,
   and use inputs the agent can't see where possible. 06 runs the agent's tests against
   mutants it never saw, and 07 runs the agent's script on a different log.
3. Write `solution/`, the smallest change that should pass.
4. Run `uv run tagent eval --self-test --only NN-name`. It must report `ok`: the check
   fails on the untouched repo and passes on the solution. The same self-test runs in CI
   for every task.

## Limits

- The tasks are small (one to five files) and all Python. A high score means the loop
  and the tools work on well-posed problems, not that the agent handles large codebases.
- Fifteen tasks is too few to compare two models that score close together. Treat a
  difference of one or two tasks as noise.
- A model trying to game the checker could, for example by shadowing a module the checker
  imports from the workspace. The transcripts are saved so a suspicious pass can be
  audited.
