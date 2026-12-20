# Changelog

All notable changes to TOTO Coder. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- `toto` command line tool. `toto scan` shows this device's hardware and suggests a role and model size (`--json` for the raw report). The other commands say which day they arrive.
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

### Security

- Model-written code never runs outside the sandbox. Git hooks are off during a run, a cloned project can't turn off the sandbox or redirect prompts, and control codes are removed from everything models and checks print.
