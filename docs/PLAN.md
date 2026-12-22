# Build plan: one week

Seven days, one goal per day. A day is done only when its "Done when" checks pass. Tick boxes as you go.

**Current day: 7** (Day 5's check on a real second device is still open)

## Rules for every day

**Use what's best at the time.** Model names, library versions and tools in these docs are starting points written in December 2026. Before picking a model or tool, check what's current, test the top 2 or 3 on our own tasks, and pick by results. Log models in `docs/MODELS.md` and other choices in `docs/DECISIONS.md`.

**Every day ends green.** Tests and ruff pass, work is committed and pushed, `CHANGELOG.md` has a line for the day, and `docs/DECISIONS.md` explains anything new.

## Open decisions (Krish)

- [x] License: PolyForm Noncommercial 1.0.0, source-available (Krish, 2026-12-22, D50).
- [ ] When to make the repo public (needed for GitHub Pages, stars and the resume link). It stays private until Krish approves it.
- [ ] Always write the full name "TOTO Coder" in public, because Datadog already has an AI model called Toto.

---

## Day 1: Setup, hardware scan, models

- [x] `pyproject.toml` (uv), `toto/` package, `tests/`, ruff config, `.gitignore`, `CHANGELOG.md`, version `0.1.0.dev0`
- [x] Typer CLI `toto` with subcommands: `scan`, `models`, `serve`, `worker`, `run`, `devices`, `bench`
- [x] Config loader for `toto.toml` (pydantic settings) + commented `toto.example.toml`
- [x] `toto scan`: OS, CPU cores, RAM, GPU (NVIDIA via `nvidia-smi`, Apple Silicon unified memory, else none), free disk, and the recommended role (planner, specialist or test runner) from the tier table in ARCHITECTURE.md
- [x] `ModelClient` (OpenAI-compatible chat, optional JSON schema) + `FakeModelClient` for tests
- [x] Model manager: registry in `toto.toml`, `toto models list | pull | prune`, download with `huggingface_hub`, pinned revision + sha256 check, `cache_max_gb` with least-recently-used deletion, offline once cached
- [x] Never store the same model twice: when the backend is Ollama, the model manager pulls through Ollama and reuses its store instead of keeping a second GGUF copy. `toto models list` shows total disk used
- [x] CI: GitHub Actions running ruff + pytest on Windows, macOS and Linux; pre-commit with ruff and gitleaks (secret scanner)

Done when: `toto scan` prints a readable report, `toto models pull` downloads a small coder model into the cache, and CI is green.

## Day 2: Planner and scheduler

- [x] Repo context builder: file tree + short per-file summary (function and class names) under a token budget
- [x] Planner: request + repo context -> `TaskGraph` JSON, forced with a JSON schema
- [x] Graph validation: unique ids, no cycles, every task has a specialist, files and a check
- [x] Scheduler: up to N jobs at once, respects `depends_on`, never lets two running jobs edit the same file
- [x] Shared repo context goes first in every job prompt so the model server's prompt cache reuses it

Done when: unit tests (with `FakeModelClient`) cover valid and broken graphs, dependency order and file locks.

## Day 3: One-laptop swarm works end to end

- [x] Worker prompt: job + only the files it needs -> unified diff; an invalid diff gets one retry
- [x] Apply diffs on branch `toto/run-<id>` with `git apply --3way`; on conflict, re-queue the job with the conflict attached
- [x] Sandbox: run each job's check in Docker (`--network none`, CPU and memory limits) or, on your own machine only, a temp-dir subprocess with a timeout and a warning
- [x] Failed check -> job goes back with the error, max 2 retries
- [x] Planner reviews the final diff; report at `.toto/runs/<id>/report.md` (jobs, retries, timings, tokens)
- [x] `toto run "<request>" --repo <path>`
- [x] 3 starter tasks in `benchmarks/tasks/`

Done when: with a 3B coder model on CPU, `toto run` finishes the 3 starter tasks with their tests passing. Save a demo clip to `docs/demos/day3.gif`.

## Day 4: Benchmark (your resume numbers)

- [x] At least 10 small tasks in `benchmarks/tasks/<name>/` (starter repo, request, hidden tests); grow to 20 when time allows (11 so far, each with a reference answer)
- [x] `toto bench`: each task run as **baseline** (planner model alone) and **TOTO** (swarm)
- [x] Record pass rate, wall time, tokens per device, retries, cloud calls (must be 0), energy where measurable (Linux RAPL; else an estimate) (GPU energy from nvidia-smi; CPU energy is n/a on Windows)
- [x] `docs/RESULTS.md` with exact hardware and model versions

Done when: anyone can rerun the numbers with one command.

## Day 5: Many devices on one Wi-Fi

- [x] `toto worker`: daemon that announces itself over mDNS with its capabilities (RAM, GPU, model, roles) (the coordinator announces itself; workers find it and register their capabilities)
- [x] Pairing: coordinator shows a 6-digit code; the worker joins once and gets a token for later requests (a key that signs every request, D35)
- [x] Jobs leased with a timeout; heartbeats; a lost worker's jobs go back in the queue
- [x] Capability-aware scheduling, plus a test-runner-only role for devices too weak for AI
- [x] LAN model sharing: workers fetch model files from the coordinator's cache first, Hugging Face only as a fallback
- [x] `toto devices` lists devices, roles and current jobs

Done when: two machines on one Wi-Fi finish a benchmark task together, and unplugging a worker mid-job still ends in a finished run. Save `docs/demos/day5.mp4`.

So far (2026-12-21): two worker processes on one computer finish a 4-job run after one is killed mid-job (tests/test_net_swarm.py), and a Docker container as a second device paired, took the coordinator's model, lost its network mid-job and rejoined, and the run passed. On 2026-12-22 an Android (Termux) container with its own `granite4.2:3b` wrote one job of a 4-job run that passed, and two runs finished after it was cut off mid-job (D51). Still to do: a real second device (Krish's Android phone, docs/DEVICES.md) and the demo, which will be an animation (Krish, 2026-12-22).

## Day 6: Specialists and PR agent

- [x] Prompt profiles per specialist: html, css, js/ts, python, tests, docs (system prompt, examples, allowed file types)
- [x] Planner picks a specialist per job; scheduler routes to devices that have it
- [ ] (waits until an adapter exists, D47) Workers can load `base model + LoRA adapter` per specialist (`llama-server --lora`); an adapter is used only if it beats the prompted base on that specialist's tasks
- [x] PR agent: reviews each job's diff and the final diff; problems become new jobs
- [x] `.toto/mistakes.jsonl`: every fixed failure saved as {pattern, bad, fix, specialist}; matching past mistakes added to worker prompts
- [ ] Stretch: train one CSS adapter on Colab (see `training/README.md`), upload it, and load it on a worker

Done when: `toto bench` runs with specialists on, and the results table shows the before and after.

Result (2026-12-22): neither the specialist profiles nor the PR agent helped, so both stay off by default (docs/RESULTS_FEATURES.md, D46).

## Day 7: Ship v0.1

- [x] Re-run `toto bench` on the final build and update `docs/RESULTS.md`
- [x] README: what TOTO Coder does, install, quick start, the results table, and the film (an animation in place of recorded clips, Krish, 2026-12-22)
- [x] 60-second demo video: one request built by several devices, tests passing, "0 requests to the cloud" (a 69-second animation, `docs/demos/toto-coder-film-phone.mp4`, D53)
- [ ] `CHANGELOG.md` for v0.1.0 and the tag `v0.1.0` (done); a GitHub release (waits until Krish makes the repo public)
- [x] Not touched: ask Krish before touching `index.html` (for example, adding the demo video or results to the landing page)

Done when: a fresh clone + `uv sync` + `toto scan` + `toto run` works on a second machine by following only the README. (Works from a fresh clone on the first laptop. Not tried on a second machine yet.)

---

## After the week

Not in the 7 days. Pick these up once v0.1 ships.

**Training your own specialists (Colab -> Hugging Face -> devices)**
- [ ] Export finished runs as training data (job + context -> accepted diff, mistakes as before/after pairs) to a private Hugging Face dataset
- [ ] `training/train_lora.py`: load the shared 3B base with Unsloth (4-bit), train the LoRA, save to Drive, convert to GGUF, upload. Args: `--specialist`, `--data`, `--repo`, `--steps`
- [ ] `training/toto_lora.ipynb`: thin notebook wrapper for the Chrome route, checkpoints to Google Drive
- [ ] Route A, Colab CLI: `training/run_on_colab.sh <specialist>` runs `colab run --gpu T4 training/train_lora.py ...`
- [ ] Route B, Chrome: the runbook in `training/README.md`, followed with `claude --chrome`
- [ ] `toto models publish` prints the registry entry (repo, file, revision, sha256) for `toto.toml`
- [ ] Train all six specialists; keep each only if it beats the prompted base

**Lending a PC and remote friends**
- [ ] Lend mode: max hours, max RAM/GPU share, only-when-idle, one-click stop
- [ ] Workers over Tailscale, still with pairing + token
- [ ] Lent devices require Docker: no network, read-only base, CPU/memory limits

**Speed and integrations**
- [ ] Local dashboard (`toto serve` web UI): live task graph, devices, logs, in the landing page style
- [ ] Speculative decoding for the planner with a tiny draft model; keep only if `toto bench` shows a speed-up
- [ ] Phone worker on Android through Termux + llama.cpp, with a docs page
- [ ] MCP server (`toto_run`, `toto_status`) so Claude Code, Cursor or Antigravity can hand jobs to the swarm
- [ ] OpenAI-compatible endpoint for the whole swarm
- [ ] `uv tool install toto-coder`, later a one-click Windows installer
- [ ] A few dozen tasks from a well-known public coding benchmark, for comparable numbers

---

## Prompts to drive Claude Code

Start a day:
> Read CLAUDE.md, docs/PLAN.md and docs/ARCHITECTURE.md. We're on Day N. Propose a step-by-step plan for today, then wait for my go-ahead.

Keep going:
> Do the next step. Run the tests and ruff, then commit.

Finish a day:
> Check every "Done when" item for Day N and show me the proof. Tick the boxes in PLAN.md, update DECISIONS.md and CHANGELOG.md, set "Current day" to the next one, commit and push.

Check for something better:
> Before we start today, search for the newest and best models and tools for what it needs. Test the top 2 or 3 on our tasks and log the results in docs/MODELS.md. Recommend one.

Interview prep:
> Explain today's decisions in DECISIONS.md like an interviewer is asking me "why did you do it this way?"
