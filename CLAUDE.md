# TOTO Coder

**Team Of Tiny Offline coders.** A fully local AI coding tool. A planner model splits a coding request into small jobs, small specialist models write the code in parallel on the devices you own (laptops, old laptops, phones, a friend's PC on the same Wi-Fi), and tests check every change. Nothing goes to the cloud.

Read these before you start any work:
- `docs/PLAN.md`: the one-week build plan, day by day, with "Done when" checks. **Only work on the current day.**
- `docs/ARCHITECTURE.md`: components, data formats and how a run flows.
- `docs/DECISIONS.md`: every decision made so far and why. Add to it.
- `docs/MODELS.md`: every model tested, with date, hardware and results.

## Non-negotiables

1. **No cloud at runtime.** Never call a hosted LLM API, analytics or telemetry from product code. Network traffic goes only to the local network or to addresses the user configured. The one internet exception: **downloading model files** from the model registry in `toto.toml` (Hugging Face by default). Nothing is ever uploaded, and once models are cached TOTO works fully offline.
2. **Runs on modest hardware.** Everything must work CPU-only on an 8 GB laptop with a small model (slow is fine). GPUs are a bonus, never a requirement.
3. **Cross-platform.** Windows, macOS and Linux. Use `pathlib`, no shell-only tricks in product code.
4. **Generated code is untrusted.** Model-written code and tests run only inside the sandbox (see ARCHITECTURE.md). A worker never reads or writes outside its job workspace.
5. **Tests never need a model or GPU.** Use `FakeModelClient` with scripted responses so `pytest` runs anywhere in seconds.
6. **Krish must be able to explain every choice.** Any non-trivial decision (library, protocol, algorithm, trade-off) gets an entry in `docs/DECISIONS.md`: what, why, what else was considered. Keep it in plain words.

## Stack

- Python 3.11+, managed with `uv`. Package lives in `toto/`.
- Inference: `llama.cpp` (`llama-server`, OpenAI-compatible API, parallel slots, JSON-schema output, LoRA adapters). Ollama works as an alternative backend through the same OpenAI-compatible client. Never hardcode model names; they come from `toto.toml`.
- Coordinator and worker APIs: FastAPI + uvicorn, `httpx` for clients, `pydantic` v2 for every wire format.
- LAN discovery: `zeroconf` (mDNS, service `_toto._tcp.local.`).
- CLI: Typer. Logging: stdlib `logging`, no `print` in library code.
- Lint and format: `ruff`. Tests: `pytest`, `pytest-asyncio`.

## Commands

```bash
uv sync                      # install
uv run pytest                # tests (must pass before every commit)
uv run ruff check . && uv run ruff format .
uv run toto scan             # hardware scan + recommended model tier
uv run toto run "add a signup page" --repo ./some-project
```

## Repo layout

```
index.html        landing page (static). Do not edit unless asked.
toto/             the product package
tests/            unit and integration tests (no real models)
benchmarks/       benchmark tasks and harness
training/         LoRA / fine-tuning notebooks and scripts (own requirements)
docs/             PLAN, ARCHITECTURE, DECISIONS, RESULTS
```

## How to work here

- Start each day in plan mode: read the day in `docs/PLAN.md`, propose a short plan, wait for a go-ahead, then build.
- **Use what's current.** Names and versions in these docs are starting points from December 2026, not limits. Before picking a model, library or tool, search for what's newest and best right now, test the top 2 or 3 on our own eval set, and record the date and results in `docs/MODELS.md` or `docs/DECISIONS.md`.
- Build in small steps. After each step: run tests and ruff, then commit.
- When a day is done: tick its boxes in `docs/PLAN.md`, update `docs/DECISIONS.md` and `CHANGELOG.md`, save any demo clip the day asks for in `docs/demos/`, commit and push, and summarise what changed and how to try it. Tag `v0.1.0` on Day 7.
- Ask before adding heavy dependencies (torch, transformers, etc.) to `toto/`. Training-only libraries go in `training/`.
- Prefer boring, well-known libraries over clever ones. Keep functions small and typed.
- If a requirement in this file blocks you, stop and ask. Don't quietly work around it.

## Training runs (Colab)

Training happens on Google Colab, driven by you. Follow `training/README.md`.
- **Route A, Colab CLI** (macOS, Linux, or WSL on Windows): `colab run --gpu T4 training/train_lora.py --specialist <name>`.
- **Route B, Chrome** (works on Windows): use the Chrome integration (`claude --chrome`) to open the training notebook in Colab, set the runtime to T4, run all cells, watch the logs, and confirm the adapter appeared on Hugging Face.
- Compute units are limited (about 200 a month). Use a T4 unless Krish says otherwise, and always stop the runtime when a run ends or fails.
- Never type passwords or tokens into web pages. If Google or Hugging Face asks for a sign-in, stop and ask Krish to do it. The Hugging Face token lives only in Colab Secrets as `HF_TOKEN`.

## Git

- Small commits with clear messages (`feat:`, `fix:`, `test:`, `docs:`, `refactor:`).
- **No AI attribution anywhere:** no `Co-Authored-By` trailers, no "Generated with" lines in commits, PRs or files. Commits are authored by Krish only.
- Never commit model files (`*.gguf`, `*.safetensors`), `.toto/` run data or secrets. Hugging Face tokens come from the `HF_TOKEN` environment variable or the OS keyring, never from files in the repo.
