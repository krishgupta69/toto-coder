# Build plan

Work one phase at a time. A phase is done only when every acceptance check passes. Tick boxes as you go.

**Current phase: 0**

## Ground rules for every phase

**Use what's best at the time.** Model names, library versions and tools in these docs are starting points written in December 2026. At the start of each phase, check what's current (new model releases, new versions of llama.cpp, Unsloth, the Colab CLI and the libraries in CLAUDE.md), test the top 2 or 3 candidates on our own eval set, and pick by results. Record the date, what was tested and the winner in `docs/MODELS.md` (models) or `docs/DECISIONS.md` (everything else).

**Every phase ships.** A phase isn't done until:
- tests and ruff pass in CI on Windows, macOS and Linux
- the README says what works now and how to try it
- a 30 to 60 second demo clip or GIF is saved in `docs/demos/` (for posts and the resume)
- `CHANGELOG.md` has an entry and the version is tagged `v0.<phase>.0`

**Time budget** (rough, building with an agent a few hours a day):

| Phase | Effort |
|---|---|
| 0 Scaffold | 1 to 2 days |
| 1 One-machine swarm | 1 to 2 weeks |
| 2 Benchmark | 3 to 5 days |
| 3 Many devices | 1 to 2 weeks |
| 4 Specialists | 1 week |
| 5 PR agent | 1 week |
| 6 Lending | 1 week |
| 7 Training | 1 to 2 weeks |
| 8 Speed and integrations | 1 to 2 weeks |

**Resume-ready version = Phases 0 to 3:** a working one-laptop swarm, real benchmark numbers, and a two-device demo video.

## Open decisions (Krish)

- [ ] License: open source (MIT or Apache-2.0) or closed? Decide before the repo goes public.
- [ ] When to make the repo public (needed for GitHub Pages, stars and the resume link).
- [ ] Always write the full name "TOTO Coder" in public, because Datadog already has an AI model called Toto.

---

## Phase 0: Scaffold and hardware scan

Goal: a clean package that installs, has a CLI, and tells you what your machine can run.

- [ ] `pyproject.toml` (uv), `toto/` package, `tests/`, ruff config, `.gitignore`
- [ ] Typer CLI `toto` with subcommands stubbed: `scan`, `serve`, `worker`, `run`, `devices`, `bench`
- [ ] Config loader for `toto.toml` (pydantic settings) with a commented example file `toto.example.toml`
- [ ] `toto scan`: OS, CPU cores, RAM, GPU (NVIDIA via `nvidia-smi`, Apple Silicon unified memory, otherwise "none"), free disk
- [ ] Model tier recommendation from available memory (table in ARCHITECTURE.md), printed as a role: planner, specialist, or test runner only
- [ ] `ModelClient` interface (OpenAI-compatible chat completions with optional JSON schema) + `FakeModelClient` for tests
- [ ] CI: GitHub Actions running ruff + pytest on Windows, macOS and Linux for every push
- [ ] pre-commit hooks: ruff, and a secret scanner (gitleaks) so tokens can never be committed
- [ ] `CHANGELOG.md`, version in `pyproject.toml`, empty `docs/MODELS.md` log

Acceptance:
- `uv run toto scan` prints a readable report on Windows, macOS and Linux
- `uv run pytest` passes with no network and no model

## Phase 1: One-machine swarm (v0)

Goal: one laptop, one local model server with parallel slots, several workers at once. This is the core loop.

- [ ] Repo context builder: file tree + short per-file summary (names of functions/classes) under a token budget
- [ ] Planner: request + repo context -> `TaskGraph` JSON, forced with a JSON schema. Validate: no cycles, every task has a specialist, files and a check
- [ ] Scheduler: runs up to N jobs at once, respects `depends_on`, never lets two running jobs edit the same file
- [ ] Worker prompt: job + only the files it needs -> unified diff. Reject anything that isn't a valid diff and retry once
- [ ] Apply diffs on a new branch `toto/run-<id>` with `git apply --3way`. On conflict, re-queue the job with the conflict attached
- [ ] Run each job's check (tests, lint, or command) in the sandbox. On failure, send the job back with the error, max 2 retries
- [ ] Planner review of the final combined diff; write `.toto/runs/<id>/report.md` (jobs, retries, timings, tokens)
- [ ] Speed: put the shared repo context first in every job prompt so the model server's prompt cache reuses it instead of re-reading it for each job
- [ ] Model manager: registry in `toto.toml`, `toto models list | pull | prune`, download with `huggingface_hub`, pinned revision + sha256 check, `cache_max_gb` with least-recently-used deletion, offline mode once cached
- [ ] `toto run "<request>" --repo <path>`

Acceptance:
- With a 3B coder model on CPU, `toto run` completes the 3 starter tasks in `benchmarks/tasks/` with their tests passing
- Scheduler, graph validation and diff handling are covered by unit tests using `FakeModelClient`

## Phase 2: Benchmark (your resume numbers)

Goal: honest, repeatable numbers.

- [ ] 20 small tasks in `benchmarks/tasks/<name>/` (starter repo, request text, hidden tests)
- [ ] `toto bench` runs each task twice: **baseline** (the planner model does the whole task alone) vs **TOTO** (swarm)
- [ ] Record pass rate, wall time, tokens generated per device, retries, cloud calls (must be 0), optional energy (Linux RAPL; else estimate)
- [ ] Write results to `docs/RESULTS.md` with the exact hardware and model versions

- [ ] Stretch: run a few dozen tasks from a well-known public coding benchmark so the numbers can be compared with other tools

Acceptance: `docs/RESULTS.md` exists and anyone can rerun it with one command.

## Phase 3: Many devices on one Wi-Fi

Goal: old laptops, a phone and friends' PCs join the team.

- [ ] `toto worker`: daemon that announces itself over mDNS with its capabilities (RAM, GPU, loaded model, roles)
- [ ] Pairing: coordinator shows a 6-digit code; a worker joins once with it and gets a token for later requests
- [ ] Jobs are leased with a timeout; workers send heartbeats; a lost worker's jobs go back in the queue
- [ ] Capability-aware scheduling: big jobs to big devices, tests to the test-runner device, nothing to a device that can't fit the model
- [ ] Test-runner-only role for devices too weak for AI
- [ ] `toto devices` lists connected devices, roles and current jobs
- [ ] LAN model sharing: workers fetch model files from the coordinator's cache first, Hugging Face only as a fallback

Acceptance:
- Two machines on one Wi-Fi finish a benchmark task together
- Unplugging a worker mid-job still ends in a finished run (job reassigned)

## Phase 4: Specialists

- [ ] Prompt profiles per specialist: html, css, js/ts, python, tests, docs (system prompt, examples, allowed file types)
- [ ] The planner picks a specialist per job; the scheduler routes to devices that have it
- [ ] Per-specialist eval set (start with 20 tasks each) and `toto bench --specialist <name>`
- [ ] LoRA adapters: a worker can load `base model + adapter` per specialist (`llama-server --lora`)
- [ ] Eval gate: an adapter is used only if it beats the prompted base model on its eval set

## Phase 5: PR agent and mistake memory

- [ ] Reviewer pass on each job's diff and on the final diff (bugs, missing tests, style), with fixes sent back as new jobs
- [ ] `.toto/mistakes.jsonl`: every failure that got fixed is stored as {pattern, bad example, fix, specialist}
- [ ] Relevant past mistakes are added to worker prompts (simple keyword match first, embeddings later if needed)
- [ ] Local dashboard (`toto serve` web UI): live task graph, devices, logs. Match the landing page look

## Phase 6: Lending a PC and remote friends

- [ ] Lend mode on a worker: max hours, max RAM/GPU share, only-when-idle, one-click stop
- [ ] Workers reachable over Tailscale (just another address), still with pairing + token
- [ ] Sandbox hardening for lent devices: Docker required, no network, read-only base, CPU/memory limits

## Phase 7: Training your own specialists (Colab -> Hugging Face -> devices)

- [ ] Export finished runs into training data: (job + context -> accepted diff), plus mistakes as before/after pairs. Upload datasets to a **private** Hugging Face dataset repo
- [ ] `training/train_lora.py`: one script that does the whole run for a specialist: load the shared 3B base with Unsloth (4-bit), train the LoRA, save to Drive, convert to GGUF, upload to Hugging Face. Args: `--specialist`, `--data`, `--repo`, `--steps`. Works on any GPU machine
- [ ] `training/toto_lora.ipynb`: thin notebook that installs dependencies and calls `train_lora.py` (for the browser route), with checkpoints saved to Google Drive
- [ ] Route A, Colab CLI: `training/run_on_colab.sh <specialist>` runs `colab run --gpu T4 training/train_lora.py ...` and downloads the run log
- [ ] Route B, Chrome: a runbook in `training/README.md` that Claude Code follows with `claude --chrome` (open notebook in Colab, T4 runtime, run all, watch, verify the upload, stop the runtime)
- [ ] Convert each adapter with llama.cpp `convert_lora_to_gguf.py` inside Colab (keeps it private) and upload to `krishgupta69/toto-lora-<specialist>` (private)
- [ ] `toto models publish` helper prints the registry entry (repo, file, revision, sha256) to paste into `toto.toml`
- [ ] Results go through the Phase 4 eval gate before any worker uses them

## Phase 8: Speed and integrations

- [ ] Speculative decoding: a tiny draft model speeds up the planner (`llama-server` draft model option). Keep it only if `toto bench` shows a real speed-up
- [ ] Phone worker: run a worker on Android through Termux with a llama.cpp build; a docs page with the exact steps
- [ ] MCP server: expose tools like `toto_run` and `toto_status` so Claude Code, Cursor or Antigravity can hand jobs to your local swarm
- [ ] OpenAI-compatible endpoint: other tools can talk to the whole swarm as if it were one model
- [ ] Packaging: `uv tool install toto-coder` (and later a one-click Windows installer)
- [ ] Re-run `toto bench` with the newest models and update `docs/RESULTS.md`

---

## Prompts to drive Claude Code

Start a phase:
> Read CLAUDE.md, docs/PLAN.md and docs/ARCHITECTURE.md. We're on Phase N. Propose a step-by-step plan for this phase, then wait for my go-ahead.

Keep going:
> Do the next step. Run the tests and ruff, then commit.

Finish a phase:
> Check every acceptance item for Phase N and show me the proof. Tick the boxes in PLAN.md, update DECISIONS.md, set "Current phase" to the next one, and commit.

Interview prep:
> Explain the decisions in DECISIONS.md for this phase like an interviewer is asking me "why did you do it this way?"

Check for something better:
> Before we start this phase, search for the newest and best models and tools for what it needs. Test the top 2 or 3 on our eval set and log the results in docs/MODELS.md. Recommend one.
