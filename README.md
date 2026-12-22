# TOTO Coder

**Team Of Tiny Offline coders.** A coding tool that runs small AI models on the computers you already own. No cloud and no token bill: your code never leaves your network.

<p align="center">
  <a href="docs/demos/toto-coder-film-phone.mp4"><img src="docs/demos/toto-coder-film.gif" width="270" alt="Scenes from the TOTO film: a guide in green goggles says there is no cloud, snaps his fingers and the street turns into code, three computers test their changes, and the TOTO logo appears"></a>
  <br>
  <a href="docs/demos/toto-coder-film-phone.mp4"><b>▶ Watch the film</b></a> (69 seconds, with sound)
  <br>
  <sub>It's an animation, not a recording of the tool. <a href="docs/demos/film/README.md">How it was made and where its numbers come from</a>.</sub>
</p>

You describe a change. A planner model splits it into small jobs, small models write the code, and every change has to pass its checks before it counts. The result is a new git branch for you to read. Your own files and branch aren't touched.

> **Early version (v0.1).** It handles small, well-described changes to small projects. It doesn't replace a large cloud model, and the numbers below show where it fails.

**Why?** Cloud coding tools send your code to someone else's computer and charge for every token. Many people already own hardware that can run a small model: a gaming laptop, an old laptop, a phone. TOTO puts them to work together, so coding help stays private, has no token bill and works offline.

## How it works

1. **Plan.** The model reads a short summary of your repo and writes a list of jobs: which files each one may change, what it depends on and how to check it. Python code validates the plan before anything runs.
2. **Write.** Jobs that don't depend on each other run at the same time, on this computer or on others on your Wi-Fi. Two jobs never edit the same file at once.
3. **Check.** Each change is tested in a Docker sandbox with no network and no access to your files. If a check fails, the model sees the error and tries again, up to three tries.
4. **Review.** The finished branch is checked as a whole and reviewed, and any fixes are checked again.

```mermaid
flowchart LR
    you([Your request]) --> planner[Planner model]
    planner --> board[Job board]
    board --> here[This computer]
    board --> other[Other devices<br/>on your Wi-Fi]
    here --> sandbox[Sandbox checks]
    other --> sandbox
    sandbox -- failed: try again --> board
    sandbox -- passed --> review[Final checks<br/>and review]
    review --> branch([New git branch])
```

## Results

Eleven small coding tasks, three runs each, judged by hidden tests the models never see. The baseline is the same model doing the whole request as one job, with the same tries and sandbox.

<!-- results:start -->
| | One model alone | TOTO |
|---|---|---|
| Hidden tests passed | 23 of 33 | 23 of 33 |
| Passed, on the 5 tasks never used to tune the prompts | 11 of 15 | 11 of 15 |
| Median time | 52 s | 56 s |
| Cloud calls by TOTO | 0 | 0 |
<!-- results:end -->

Measured with `qwen3.5:9b` on a laptop with an 8 GB RTX 4060. In this run it was a tie: splitting the work passed as many hidden tests as one model doing everything, and took slightly longer. Two earlier versions of TOTO were 3 and 5 runs ahead on the same tasks. Small models vary from run to run, so don't expect better results than one model alone. What TOTO adds is a checked plan, tests for every change, a separate branch and help from your other devices. Every task, including the ones TOTO fails, is in [docs/RESULTS.md](docs/RESULTS.md), and `uv run toto bench --repeat 3` measures it again on your computer.

## Install

You need [git](https://git-scm.com), [uv](https://docs.astral.sh/uv/), [Ollama](https://ollama.com) and [Docker](https://www.docker.com/products/docker-desktop/) (Docker Desktop on Windows and macOS). It works on Windows, macOS and Linux. An 8 GB GPU is comfortable; without one it works, but slowly.

```bash
git clone https://github.com/krishgupta69/toto-coder.git
cd toto-coder
uv sync
uv run toto scan
```

`toto scan` shows your hardware and the size of model that fits it.

## Quick start

1. **Choose a model.** Copy `toto.example.toml` to `toto.toml`. It starts with `qwen3.5:9b`, for an 8 GB GPU. On a smaller computer, change `model` to one that fits, such as `granite4.2:3b`.
2. **Download it** (6.6 GB for `qwen3.5:9b`):

   ```bash
   uv run toto models pull
   ```

3. **Build the sandbox**, once, with Docker running:

   ```bash
   uv run toto sandbox build
   ```

4. **Ask for a change** in any project that is a git repository:

   ```bash
   uv run toto run "add a slugify function to textutils.py, with tests" --repo ../my-project
   ```

TOTO prints each step, then the name of the new branch and where its report is. Read the branch before you merge it: code that passes its tests can still be wrong.

## Add more devices

Any computer on the same Wi-Fi can take jobs, with its own model.

On your main computer:

```bash
uv run toto serve
```

On the other one, after the same install:

```bash
uv run toto worker
```

It finds your main computer, shows a fingerprint to compare and asks for a 6-digit code. Stop `toto serve`, then add `--devices` to any run. If a device disappears mid-job, its job goes to another one.

[docs/DEVICES.md](docs/DEVICES.md) has the details, including firewall rules and Android.

## Privacy and safety

- **Nothing is uploaded.** TOTO uses the internet only to download models, and works offline after that. Ollama is a separate program that looks for its own updates; `OLLAMA_NO_CLOUD=1` turns off its cloud features.
- **Generated code runs only in the sandbox:** no network, no access to your files, and limits on time and memory.
- **Traffic between devices is encrypted**, and each device pairs once with a code.

[docs/SECURITY.md](docs/SECURITY.md) lists each risk, how it's handled, and what is still open.

## Limits

- It does best with small, specific requests. Ask for one feature, not an app.
- Checks run Python tests, look for mistakes in Python code, and make sure HTML, CSS and JSON files are well formed. JavaScript and other languages have no checks of their own yet.
- Sharing jobs was tested on one computer, with Docker containers as the other devices. One of them ran Android's Termux packages and its own model. It hasn't been tried on a second real computer or a real phone yet, so there are no speed numbers for several devices.

## Roadmap

Planned, roughly in this order:

- Test on real phones and measure how much a second device helps
- Small models trained for one kind of job each (HTML, CSS, tests), kept only if they beat the general model
- A local dashboard that shows jobs moving between devices
- An MCP server, so other coding tools can hand jobs to TOTO
- Results on a well-known public benchmark, for numbers you can compare

## Learn more

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): the parts and how a run flows through them
- [docs/DECISIONS.md](docs/DECISIONS.md): every design decision, why, and what else was considered
- [docs/MODELS.md](docs/MODELS.md): the models tested and how they did
- [docs/RESULTS_FEATURES.md](docs/RESULTS_FEATURES.md): two features that didn't help, and the numbers that show it
- [CHANGELOG.md](CHANGELOG.md): what changed

To work on TOTO itself, run `git config core.hooksPath .githooks` once, then `uv run pytest`. The tests need no model and no GPU. `index.html` is the project's landing page: one static page with its film and pictures in `assets/`, and no build step.

## License

[PolyForm Noncommercial 1.0.0](LICENSE.md). You may use, change and share TOTO Coder for any noncommercial purpose. You may not sell it, or anything built on it. The source is available to read, but this is not an open-source license.

Copyright 2026 Krish Gupta
