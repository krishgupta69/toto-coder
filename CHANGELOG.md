# Changelog

All notable changes to TOTO Coder. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- A 69-second animated film about TOTO at the top of the README, with its source files in `docs/demos/film/`.
- The film, the benchmark result and the current limits on the landing page, which also has a picture for shared links.

- How to report a security problem, in `docs/SECURITY.md`.

### Changed

- The repo is public, and the landing page has the install steps and links to GitHub.
- The landing page describes what v0.1 does. It no longer promises a model for each language, or lending a PC for a set time.

## [0.1.0] - 2026-12-22

### Added

- `toto` command line tool. `toto scan` shows this device's hardware and suggests a role and model size (`--json` for the raw report).
- `toto models list`, `pull` and `prune` for models in `toto.toml`. Ollama models stay in Ollama's store; GGUF files are downloaded from Hugging Face at a pinned version, checked against their sha256 and kept under `cache_max_gb`.
- A model client for Ollama and llama-server with checked JSON output, and a fake one for tests.
- `benchmarks/compare_models.py` compares models on five short coding prompts without running any code they write.
- Settings from `toto.toml` or `TOTO_*` environment variables, with every option explained in `toto.example.toml`.
- CI on Windows, macOS and Linux, plus ruff and a gitleaks secret scan before every commit.
- A planner that turns a request into a checked job graph, with one retry when the plan has mistakes.
- A scheduler that runs jobs in the right order and in parallel, and never lets two jobs edit the same file.
- A short, repeatable description of a repo that fits a token budget and starts every prompt.
- `toto run "<request>"` plans a request, does the jobs, checks and reviews them, and leaves the result on a new branch with a report. Your own files and branch aren't touched.
- A Docker sandbox for every check, set up once with `toto sandbox build`.
- Three starter tasks with hidden tests, run with `benchmarks/try_task.py`.
- `qwen3.5:9b` is the suggested model for an 8 GB GPU. It plans and writes the code.
- `toto bench` runs eleven tasks as a one-job baseline and as TOTO, judges both with hidden tests, measures time, tokens, tries, cloud calls and GPU energy, and writes `docs/RESULTS.md`.
- `toto serve` lets devices on the same Wi-Fi pair with a 6-digit code and fetch models from this computer. `toto worker` finds it with mDNS (or `--coordinator`), pairs once and does jobs with its own model and sandbox. `toto devices` shows them; `toto devices remove` unpairs one.
- `toto run --devices` and `toto bench --devices` share the jobs with paired devices. A job only goes to a device that fits it, and a device that disappears mid-job gives its job back to another one.
- The run report says which device wrote each job.
- Everything between devices is encrypted. The worker shows the coordinator's fingerprint to compare before you type the pairing code.
- A license: PolyForm Noncommercial 1.0.0.
- A README with what TOTO does, how to install it, a quick start, results and limits.
- Specialist profiles for html, css, js, python, tests and docs in `toto/specialists/`, a PR agent that reviews each job's change and the whole change, and a mistakes log in `.toto/mistakes.jsonl`. Each is switched in `[features]` and stays off until the benchmark shows it helps.
- `toto bench --specialists on|off --review on|off --mistakes on|off`, and `--compare-features` to run TOTO with each mix side by side.
- The benchmark compared specialists and the PR agent with plain TOTO. Neither passed more hidden tests, so both are off by default (`[features]` in `toto.toml`).
- `toto bench` saves each finished run as it goes, and `toto bench --resume` carries on a benchmark that stopped. A run during which the computer slept is measured again.
- Android, in Termux: `scripts/termux-setup.sh` sets up a phone as a worker. Tested in Termux's Docker image (`benchmarks/android-worker.Dockerfile`), not yet on a real phone.

### Security

- Model-written code never runs outside the sandbox. Git hooks are off during a run, a cloned project can't turn off the sandbox or redirect prompts, and control codes are removed from everything models and checks print.
- Devices sign every request and the coordinator signs every reply, so keys never cross the Wi-Fi after pairing and a fake coordinator can't hand out jobs. The coordinator only listens on the home network, limits request sizes and only serves models named in its config.
