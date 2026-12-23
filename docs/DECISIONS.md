# Decisions

One entry per decision: what we chose, why, and what else we looked at. Newest at the bottom. Write it so you could explain it out loud.

---

### D1. Fully local, no cloud model at all
- **Chose:** every model runs on the user's own devices.
- **Why:** privacy (code never leaves the network), no per-token cost, works offline.
- **Trade-off:** quality is capped by the hardware. We make up for it with small jobs, specialists and tests as the judge.
- **Considered:** cloud planner + local workers (better plans, but breaks the privacy and cost promise).

### D2. One model with parallel slots, not ten models
- **Chose:** each device loads one model and serves several requests at once.
- **Why:** memory is the bottleneck. Ten loaded models would need ten times the RAM; parallel slots give the same speed-up for one copy.
- **Considered:** one model per specialist per device (too much memory on 8 GB machines).

### D3. Devices work as separate workers, not one model split across devices
- **Chose:** each device runs its own small model and takes whole jobs.
- **Why:** splitting one model's layers across devices (like exo) sends data between devices on every token, so slow Wi-Fi and weak devices slow everything down. Separate workers only send job text and diffs.
- **Considered:** layer splitting for the planner only, later, if a single device can't fit it.

### D4. Tests are the first reviewer
- **Chose:** every job has a check that runs in a sandbox before any model reviews it.
- **Why:** small models make more mistakes. Running code is free and objective; model review costs time.

### D5. Workers return unified diffs
- **Chose:** workers return diffs, the coordinator applies them with `git apply --3way`.
- **Why:** diffs are small, easy to validate, easy to retry, and git already handles merging and conflicts.
- **Considered:** workers editing a shared folder (race conditions, harder to undo).

### D6. Python + llama.cpp
- **Chose:** Python for the coordinator and workers, `llama-server` for inference.
- **Why:** best ecosystem for LLM tooling; llama.cpp runs on CPU, Apple Silicon, NVIDIA, AMD and even phones, speaks the OpenAI API, supports parallel slots, JSON-schema output and LoRA adapters.
- **Considered:** Ollama only (simpler, less control over slots and adapters; still supported as a backend), Rust/Go (faster, slower to build).

### D7. Specialists start as prompts, LoRA only when it measurably wins
- **Chose:** prompt profiles first; a LoRA adapter replaces one only if it beats it on that specialist's eval set.
- **Why:** prompting is free and often good enough; training without measurement is guessing.

### D8. Train on Colab, store on Hugging Face, fetch on demand
- **Chose:** train adapters on Colab GPUs, keep them in private Hugging Face repos, and let each device download only what its roles need into a capped cache.
- **Why:** no GPU needed at home for training, devices with small disks stay usable, and updating a specialist is just a new revision. Downloading model files is the only internet use; no user code is ever uploaded.
- **Trade-off:** first run needs internet and takes time per download. Fixed by LAN sharing from the coordinator and offline mode after the first pull.
- **Considered:** shipping models with the app (huge installs), Google Drive as the model store (no versioning, awkward downloads).

### D9. One shared base model + LoRA adapters, not one full model per specialist
- **Chose:** all specialists share one base GGUF; each specialist is a small LoRA adapter loaded with `--lora`.
- **Why:** about 2.3 GB per device for six specialists instead of about 12 GB, and adapters can be swapped without reloading the base.
- **Trade-off:** all specialists must be trained on the same base model; changing the base means retraining every adapter.

### D10. Claude Code drives training on Colab: Colab CLI first, Chrome second
- **Chose:** training is one script (`training/train_lora.py`). Claude Code launches it with the official Colab CLI where it runs (macOS, Linux, WSL), or by driving the Colab notebook in Krish's Chrome through the Chrome integration (works on Windows).
- **Why:** one-command training runs on the GPUs included in the Google AI Pro plan, without babysitting a notebook. Same script either way, so results don't depend on the route.
- **Trade-off:** the Chrome route is slower and can break when the Colab UI changes; the CLI route doesn't run natively on Windows. Sign-ins always stay with Krish.
- **Considered:** training inside the browser with WebGPU (far too slow for 3B models), renting GPUs elsewhere (costs extra when Colab units are already paid for).

### D11. Re-pick models and tools when it matters
- **Chose:** the docs name starting points only. Before picking a model or tool, we check what's newest, testing the best candidates on our own eval set, and logging the result in `docs/MODELS.md`.
- **Why:** small open models improve every few months. Locking in a model chosen in December 2026 would make TOTO worse over time, and a dated test log shows how the choice was made.
- **Trade-off:** a little extra time on the days that pick models or tools.

### D12. How `toto scan` turns hardware into a role and model size
- **Chose:** use the memory of the biggest GPU if it has at least 4 GB, otherwise half the RAM. Round to whole GB, then look it up in the model tiers table.
- **Why:** an "8 GB" RTX 4060 reports 7.996 GB, so without rounding it would be told to run a 3B model. Half the RAM leaves room for the OS, the editor and the sandbox, so an 8 GB laptop gets a 3B model instead of a 7B one that would make it swap.
- **In the 8 to 16 GB tier:** a GPU makes the device a planner, a CPU-only device is a specialist. The table allows both, and a 7B model on a CPU is slow to plan with.
- **Apple Silicon:** we count two thirds of the shared memory, about what macOS lets the GPU use.
- **Trade-off:** it's a rule of thumb from total memory. It doesn't measure speed or what is free right now, and the table has no row for 16 to 24 GB, so that range gets the 7B to 8B advice.
- **Considered:** adding up several GPUs (one model would have to be split across them), using free memory (the advice would change whenever Chrome is open), the `psutil` library (one more dependency for two numbers the OS already gives us).

### D13. The first `toto.toml` found wins
- **Chose:** look in the current folder, then the user config folder, and use only the first file. `TOTO_*` environment variables override it. Unknown keys are an error.
- **Why:** with one file you can see every setting in one place. Rejecting unknown keys turns a typo like `cache_max_bg` into a clear message instead of a setting that silently does nothing.
- **Trade-off:** a project file has to repeat any user setting it wants to keep.
- **Considered:** merging both files (shorter project files, but harder to tell where a value came from).

### D14. Pre-commit runs from `.githooks`, and CI tests the oldest Python
- **Chose:** a small `.githooks/pre-commit` script that calls `pre-commit run`. CI runs on Python 3.11 and runs the real `toto scan` once per OS.
- **Why:** this repo already points git at `.githooks` to keep commits in Krish's name, and `pre-commit install` refuses to work when that is set. This way one setup command turns on both. CI uses 3.11 because laptops usually have something newer, so only CI would notice code that needs 3.12. The tests fake the hardware, so the real scan is the only check of the macOS and Linux detection code.
- **Considered:** dropping `.githooks` for `pre-commit install` (every clone would need the commit message hook installed separately).

### D15. Ollama requests use its native endpoint, llama-server uses the OpenAI one
- **Chose:** one client class. When a model has a `context` size (every Ollama model in `toto.toml` does), requests go to Ollama's `/api/chat` with that size and `truncate: false`. Otherwise they go to `/v1/chat/completions`.
- **Why:** Ollama gives GPUs under 24 GB only 4096 tokens of context, and its `/v1` endpoint ignores attempts to change that. We sent a 7253-token prompt to `llama3.2` on Ollama 0.40.6: it kept 2050 tokens, dropped the rest without an error and answered wrongly. Other models returned an error. A planner that silently loses most of the repo would be very hard to debug, so we use the endpoint that always fails loudly.
- **Trade-off:** two request formats to maintain, and Ollama reloads the model (about 10 seconds) when the context size changes, so a model should keep one size.
- **Considered:** creating a copy of each model with a bigger context through Ollama (works, but still cuts prompts that are too long), asking every user to change a setting in the Ollama app (easy to forget).

### D16. Check every JSON reply ourselves, and treat a cut-off reply as a failure
- **Chose:** the client validates JSON against the schema with the `jsonschema` library even when the server promises to follow it. A reply that stopped at `max_tokens` raises an error.
- **Why:** servers and models differ in how well they enforce schemas, and the planner's output drives everything after it. Half a diff or half a JSON object is never useful, so failing early lets the caller retry.
- **Considered:** trusting the server (breaks quietly), writing our own validator (more code and more bugs than a well-known library).

### D17. Small "thinking" models answer directly by default
- **Chose:** `thinking = false` unless a model's entry in `toto.toml` turns it on.
- **Why:** most new small models can reason at length before answering. That uses many more tokens for jobs that are meant to be small, and tests are our judge of quality.
- **Trade-off:** thinking may help the planner. Day 4's benchmark can measure that, and switching it on is one line.

### D18. How TOTO stores and deletes models
- **Chose:** Ollama models stay in Ollama's store. GGUF files go in TOTO's cache as `<sha256>/<file>`, moved there only after the hash matches. `toto models prune` cleans only that cache. Ollama models are deleted only when you name them, and only if they are in `toto.toml`.
- **Why:** a file in the cache is already verified, so it can be used offline without checking again. Naming folders by hash means the same file is never stored twice. People have their own models in Ollama, so a cleanup command must never guess which ones to delete.
- **Trade-off:** `cache_max_gb` doesn't limit Ollama models, and they have to be deleted by name.
- **Considered:** Hugging Face's own cache layout (harder to cap and to see what's in it), deleting old Ollama models automatically (could delete something you use elsewhere).

### D19. Two models: Qwen2.5-Coder 7B plans, Granite 4.2 3B writes the code
*Changed on Day 3, see D25: on one computer the 7B now does both.*
- **Chose:** `qwen2.5-coder:7b` as the planner and `granite4.2:3b` as the worker, both with 16384 tokens of context.
- **Why:** we ran five models on the same five prompts (see `docs/MODELS.md`). The 7B got every plan right and fits fully on an 8 GB GPU. The 3B was the only model that wrote correct code and working diffs every time, and it was the second fastest.
- **Surprise:** bigger wasn't better at diffs. The 7B changed a line into the same line, so its diff applied and fixed nothing.
- **Trade-off:** the two together are about 9 GB, more than the GPU has, so Ollama may have to swap them. The planner only runs at the start and end of a run, so that should happen rarely. One model for both roles is still possible: use the same model in both tables.
- **Considered:** Granite 4.2 8B (good plans, but slower, rambling and slightly too big for the GPU), MiMo V2.6 9B (newest, but needs a newer Ollama than this laptop has).

### D20. One coroutine makes every scheduling decision
- **Chose:** the scheduler is a single asyncio loop. It starts the jobs that are ready, waits for one to end, records it and repeats. Jobs run side by side, but only the loop changes the state.
- **Why:** with one decision-maker there are no race conditions to find and no locks that can be left closed. "Is this file free?" is worked out from the list of running jobs each time, so a crashed job can't keep a file locked.
- **How we know:** 30 random job graphs check that order, file locks, the parallel limit and failures always hold. Graphs that could wait forever are refused before anything starts.
- **Considered:** an `asyncio.Lock` per file (two jobs that each hold one file and want the other's would wait forever), threads (harder to test and to cancel).

### D21. File locks compare cleaned-up names
- **Chose:** `./a.py`, `a.py`, `A.py` and `api\a.py` style spellings are reduced to one name before comparing. Folders can't be listed as files.
- **Why:** on Windows and macOS those are the same file, so comparing the raw text would let two jobs edit it at once.
- **Trade-off:** on Linux `A.py` and `a.py` are different files, and we run their jobs one after the other anyway. That costs a little time and is never wrong.

### D22. The plan is checked by code, and some mistakes are caught by meaning
- **Chose:** the planner is forced into the JSON schema, then `validate` lists every other problem in plain words. The planner gets one retry with that list.
- **Why:** a schema can't see cycles, missing dependencies or paths outside the repo. Two extra rules earn their place: paths inside `.git` are refused, because git runs hooks from there outside the sandbox, and a job can't be checked with tests that a later job writes, because it could never pass.
- **Trade-off:** it can't tell whether a plan is *good*. In one trial the planner checked a rename with a `grep` that passes only if the old name is still there.
- **Considered:** more retries (slower, and a model that fails twice rarely gets it on the third try).

### D23. The repo description is one line per file, and over budget tests go first
- **Chose:** full paths with function and class names, sorted, and no dates or sizes. Over budget, summaries are dropped before files, starting with tests and the deepest folders.
- **Why:** the same repo gives exactly the same text, so the model server can reuse its work on it for every job. Full paths are what the planner has to write back, so it never has to join up an indented tree.
- **Trade-off:** tokens are estimated as four characters each. That's rough, but it needs no tokenizer and works for every model.

### D24. Ask small models for whole files, and work out the diff ourselves
- **Chose:** for files up to 8000 characters, the worker asks for the complete new file and compares it with the old one. For bigger files it asks for a diff. Either way the worker still returns a unified diff (D5).
- **Why:** we tried both with Qwen2.5-Coder 7B, four times on each of three jobs. Diffs gave a change we could use 6 times out of 12, whole files 12 out of 12. The bug fix was right 0 out of 4 times as a diff and 4 out of 4 as a whole file. Small models know what to write but lose track of `+`, `-` and line numbers.
- **Trade-off:** rewriting a file costs as many tokens as the file is long, and a model could change something it shouldn't. Tests and the review are there to catch that, and an answer with "... rest of the code" in it is refused.
- **Considered:** diffs only, as first planned (too many failed tries), search-and-replace blocks (still needs exact copying).

### D25. On one computer, one model does everything
*The model changed later, see D30.*
- **Chose:** the example config has only `[models.planner]`, and that model also writes the code. A separate `[models.worker]` is for small devices.
- **Why:** with whole files (D24), the 7B made a usable change 18 times out of 18 and fixed the bug 6 out of 6 times. Granite 4.2 3B managed 17 of 18, but got the fix right 0 out of 6 times. One model also means nothing has to be swapped in and out of an 8 GB GPU.
- **What we learned:** the Day 1 test asked for diffs, which is the format Granite happened to be good at. How you ask a model matters as much as which model you pick.

### D26. A change is checked before it joins the branch
- **Chose:** each try is applied to a private copy of git's index, exported, and checked. Only a change that passed is merged into the run's branch, with `git apply --3way`. When all jobs are done, every check runs once more on the result.
- **Why:** a bad try never gets in the way of other jobs, there is nothing to undo, and the branch only ever holds accepted work. A merge conflict is shown to the model, which tries again from the new state.
- **Also:** git hooks are switched off for every git command TOTO runs. Many projects run their tests in a hook, and that would be model-written code running outside the sandbox.
- **Considered:** letting the workers edit one shared folder (tries would see each other's half-finished work).

### D27. The sandbox mounts nothing
- **Chose:** the project is streamed into memory inside the container. The code runs as a user without rights, on a read-only system, without network, with limits on memory, processes, disk and time.
- **Why:** with a mounted folder, a runaway check could fill the real disk, and on Windows it is slow. This way the container never sees a file from the computer, and nothing is left over afterwards.
- **Trade-off:** projects over 400 MB can't be checked, and checks only have Python, its standard library and pytest. Docker shares the computer's kernel, so a kernel bug could still be a way out. A virtual machine per check would be stronger and much slower.
- **Setup:** `toto sandbox build` makes the image once and needs the internet. Runs never download anything.

### D28. A project can't weaken your settings
- **Chose:** if `toto.toml` is part of the project (git tracks it), it may not turn off the sandbox or point `base_url` at another computer.
- **Why:** otherwise cloning a project and running TOTO in it could be enough to run its code on your computer, or to send your code to someone else.
- **Trade-off:** a team that shares such a setting on purpose has to put it in the user config folder or an environment variable.

### D29. Code and its tests are one job
- **Chose:** when the planner makes a separate tests job for one code job, TOTO merges the two.
- **Why:** a tests job may only change the tests. If it finds a bug in the code, nobody can fix it and the run fails. Telling the planner in its prompt didn't work, so the code does it.
- **Trade-off:** one bigger job instead of two that could be shared out. The model also marks its own homework, which is why the benchmark uses hidden tests.

### D30. Qwen 3.5 9B does everything, with 8192 tokens of context
- **Chose:** `qwen3.5:9b` for planning and writing code, without thinking, with an 8192-token context.
- **Why:** in whole runs checked by hidden tests it passed 14 of 18, against about 1 in 8 for Qwen2.5-Coder 7B. The 7B couldn't write a correct `slugify`, even when the failing test told it what was wrong.
- **Trade-off:** it is slower. At 8192 tokens about 88% of it fits on an 8 GB GPU and it writes about 33 tokens a second, against 50 for the 7B. With 16384 tokens only 77% fits and it drops to 24. Bigger repos may not fit in 8192 tokens; TOTO then stops with a clear error instead of losing text.
- **Considered:** MiMo V2.6 9B, which is built on it (needs a newer Ollama than this laptop has), thinking mode (many more tokens per job; not tested yet).

### D31. What the baseline is
- **Chose:** the baseline is the same model, planning the same way, but doing the whole request as one job, without the final checks and the review. Same three tries per job, same sandbox, same hidden tests.
- **Why:** that isolates what TOTO adds on top of one model: splitting the work, checking the jobs together and reviewing. A baseline without a plan would also need some other way to know which files to change, which would make it a different program instead of a fair comparison.
- **Fairness:** the model is loaded before anything is timed, the two modes take turns going first, and every run starts from a fresh copy of the task.

### D32. Hidden tests decide, and every task has a known answer
- **Chose:** a run passes only if the task's hidden tests pass on its branch. The hidden tests are copied in after the run, and run with settings that files on the branch can't change. Every task also has a `reference/` answer that passes its hidden tests, checked by our own tests.
- **Why:** TOTO's own checks are written by the same model that writes the code, so they can be wrong in the same way. A task that nobody can pass would be unfair to both modes, so we prove each one can be passed before looking at any results.
- **Rule:** prompts and hidden tests aren't changed after seeing benchmark results. Six tasks were used while the prompts were developed (the three Day 3 starter tasks and three extras); the report marks them and gives the pass rate on the other five on its own line.
- **Correction:** the first full run marked only the three extras. The starter tasks had also shaped the prompts and the planner's merge rule, so they are marked now, and the benchmark was run again from scratch rather than relabelling old numbers.

### D33. Cloud calls and energy are measured, not assumed
- **What it doesn't cover (2026-12-22):** Ollama. Its log on the test laptop shows it asking ollama.com for updates and model suggestions by itself. Those requests come from Ollama, hold nothing from TOTO, and `OLLAMA_NO_CLOUD=1` stopped them in the Android container. So the results say "cloud calls by TOTO".
- **Chose:** Python's audit hook records every network connection the TOTO process opens, and anything outside this computer and the local network counts as a cloud call. GPU energy comes from reading `nvidia-smi` once a second and adding it up. CPU energy comes from Linux RAPL where it can be read, and is n/a elsewhere.
- **Why:** "0 cloud calls" is a claim people will check, so it should come from a measurement that would catch our own mistakes too.
- **Limits:** programs TOTO starts, such as git, docker and Ollama itself, aren't covered by the hook. The GPU figure is an estimate from samples, and includes anything else using the GPU at the time.

### D34. The coordinator lives inside the command that does the work
- **Chose:** `toto serve` runs the coordinator so devices can pair, fetch models and show up in `toto devices`. `toto run --devices` and `toto bench --devices` start the same coordinator for as long as they take. Workers keep trying to reconnect, so they join whichever one is up within about 10 seconds.
- **Why:** the run, its jobs and the job board share one asyncio loop, the same "one place decides" rule as the scheduler (D21). The benchmark also measures cloud calls inside its own process (D33), which only works if the run happens there.
- **Trade-off:** `toto serve` has to be stopped before a run with `--devices`, because both want the same port. TOTO says so if you forget.
- **Considered:** `toto serve` running every run, with `toto run` sending it the request. Nicer to use, but it needs a second, local-only API and moves the run out of the process that measures it.

### D35. Signed requests instead of bearer tokens
- **Chose:** pairing gives each device a random 256-bit key. Every request carries an HMAC-SHA256 of its method, path, time, a random nonce and a hash of its body; every reply carries an HMAC of the request's signature, the status, the coordinator's time and the reply's body. A request more than 60 s off, or one seen before, is refused.
- **Why:** with a bearer token, anyone who records the Wi-Fi sees the token on every request and can use it. With signatures the key crosses the network once, at pairing, and never again. Signed replies also mean a fake coordinator can't hand a worker jobs, because it can't sign them.
- **Trade-off:** the Day 5 prompt asked for bearer tokens with only a hash stored on the coordinator. To check signatures the coordinator has to keep the keys themselves, so they are in a file only this user can read. Someone who can read your files can already read your code, so the hash protected little; the network is the real risk.
- **Fixed later:** on its own this left job text, and the key at the moment of pairing, readable on the Wi-Fi. TLS fixes both since 2026-12-22 (D49). The signatures stay: they say which device is asking, which the coordinator's certificate can't.
- **Considered:** bearer tokens (above), TLS with self-signed certificates (later), a home-made key exchange (rolling our own crypto, no).

### D36. Pairing codes
- **Chose:** 6 digits from `secrets`, valid for 5 minutes, good for one device, cancelled after 5 wrong tries. A new code only appears when someone presses Enter in `toto serve`.
- **Why:** a guesser gets 5 tries out of a million per code, and can't get a new code without the person at the coordinator. Short enough to type on a phone.
- **Considered:** QR codes (need a camera and a library), a longer code (harder to type, little gain with the lockout).

### D37. Leases and heartbeats
- **Chose:** a job taken by a device is a lease. Workers send a heartbeat every 10 s that lists the leases they're working on; each one that's listed is renewed, and a lease that isn't renewed for 180 s comes back. A device that misses 3 heartbeats (30 s) is lost and all its jobs come back at once. An answer for a lease that came back is ignored. A device whose model or sandbox fails rests for 30 s, and a job that fails on 3 devices fails.
- **Why:** a closed laptop or a phone that leaves the Wi-Fi says nothing; the heartbeat is how we notice. Listing leases in the heartbeat also catches a worker that restarted and forgot its job. Ignoring late answers means a job can't finish twice.
- **Trade-off:** a device that is merely slow but still heartbeating keeps its job. That is on purpose: a 3B model on a CPU can take minutes.

### D38. One job board for every device, this computer included
- **Chose:** jobs wait on one board. A device only gets a job that fits it: the right role (coder or test runner), one of its specialists if it lists any, a model with enough context for the prompt, and a free slot. This computer takes jobs from the same board, in-process. Checks of the finished branch always run on the coordinator.
- **Why:** one code path for one device or ten. A test runner on another device could lie about a check, so the final say stays at home: a run only passes if the checks pass here.
- **Considered:** pushing jobs to chosen devices (needs the coordinator to guess speeds; pulling lets fast devices simply take more).

### D39. Listening only on the home network
- **Chose:** the coordinator listens on this computer's address on its local network, found from the route the operating system would use (no packet is sent). A public address is refused, 0.0.0.0 is only used if you set it, and a project's own `toto.toml` can't set it. mDNS (`_toto._tcp`) only finds an address; addresses outside private ranges are ignored.
- **Why:** nothing on the internet should be able to reach a coordinator, and an announcement shouldn't be able to send a worker anywhere else.

### D40. FastAPI's built-in telemetry is switched off
- **Chose:** FastAPI 0.168 depends on `opentelemetry-api` and records traces by default. Nothing that sends them anywhere is installed, but we pass `telemetry=` with every part off, so no environment variable can turn it on. A test checks this.
- **Why:** "no telemetry" is a non-negotiable, and it should hold whatever is set on the computer.
- **Considered:** plain Starlette without FastAPI (FastAPI is the agreed stack, and we read every body by hand anyway).

### D41. Sharing models on the Wi-Fi
- **Chose:** a worker with no model of its own asks the coordinator. A GGUF file comes from the coordinator's cache, found by its name in `toto.toml` only (never a path), and goes through the same sha256 check as a Hugging Face download; if the coordinator hasn't got it, the worker downloads it from Hugging Face. For Ollama models the coordinator says which model to pull, and the worker's own Ollama pulls it.
- **Why:** one download for the whole house, and a friend's PC never needs a Hugging Face token.
- **Considered:** serving Ollama's own blob files (they're Ollama's internal format and could change).

### D42. Where a worker keeps its key
- **Chose:** the OS keyring (Windows Credential Manager, macOS Keychain, Secret Service on Linux) through `keyring`, and a file only this user can read where there is none (a phone, a container).

### D43. Specialist profiles are Markdown files with TOML settings
- **Chose:** one file per specialist in `toto/specialists/`: settings between `+++` lines (file types, temperature), then the rules and one short example a worker is given. Python reads TOML itself, so no YAML library. The six names match what the planner may choose, and a test keeps them in step. If the planner gives a job to a specialist none of its files suit (a Python job for `index.html`), the job goes to the one specialist that clearly fits, and the report says so.
- **Why:** prompts are easier to read, review and change as text files than as strings in code, and the same files ship to every worker.
- **Fairness:** the profiles were written from general practice for each language. They were written after the Day 4 results were seen, so on purpose they contain nothing aimed at a benchmark task.

### D44. The PR agent: one review per job, one for the whole change
- **Chose:** after a job's check passes, the planner model reviews its change and answers `{approve, issues: [{file, line, problem, fix}]}`. If it lists issues, the same job gets one more try with them; that try is kept only if it passes the check too. At the end the whole change is reviewed the same way, and each changed file with issues becomes a fix job, checked like the job that made the file. Fix jobs are kept only if no check breaks.
- **Why:** a reviewer catches problems a weak test doesn't. One round per job keeps the cost bounded, and keeping only changes that still pass means a wrong review can't make things worse.
- **Considered:** letting the reviewer write fix jobs itself (the old final review, still used when the feature is off). Issues tied to files are more reliable for a small model than whole job descriptions.

### D45. The mistakes log matches by words and files
- **Chose:** each time a try fails and a later try of the same job passes, `.toto/mistakes.jsonl` gets the specialist, the line that said what was wrong, the bad and the good change, the run and the files. A new job gets up to 3 past mistakes of the same specialist that share files or words (of 4+ letters, without common ones) with its title and the request.
- **Why:** no model, no embeddings and no new library: it's fast, gives the same answer every time and anyone can read why a mistake matched.
- **Limit:** the benchmark starts every run from a fresh copy of a task, so it can't measure this; the log only helps over many runs on one project. Mistakes are always written down; adding them to prompts is off by default until it can be shown to help.

### D46. New features are off until the benchmark says they help
- **Chose:** `[features]` in `toto.toml` switches specialists, the PR agent and the mistakes log. `toto bench --compare-features` runs TOTO with each mix of the first two next to the baseline, and a feature is switched on by default only if it passes more hidden tests without costing much more time.
- **Why:** each feature costs tokens and time. Keeping one that doesn't help would make TOTO slower for nothing.
- **Result (2026-12-22, 33 runs each, `docs/RESULTS_FEATURES.md`):** plain TOTO passed 26, with the PR agent 24, with specialists 21, with both 22. On the tasks not used for tuning it was 14 of 15 against 10 of 15 for each of the others. The PR agent also made the median run 3.4 times as long. So all of them stay off by default. The code stays in, because a better reviewer model or a trained specialist can be measured the same way.
- **Best guess at why:** a 9B model reviewing its own work asks for changes that weren't needed, and each extra change is another chance to break something. This is a guess: the benchmark shows that it happens, not why.

### D47. LoRA adapters wait for an adapter
- **Chose:** not built yet. Loading an adapter per specialist only makes sense once one exists and beats its prompted base model on that specialist's tasks, and training was out of scope today.
- **Next:** train the CSS adapter on Colab (training/README.md), add it as a pinned file in `toto.toml` with a `passed_eval` flag, and send llama-server the adapter for jobs of that specialist.

### D48. The benchmark saves every run and can carry on after a stop
- **Chose:** `toto bench` saves the record to `.toto/bench/unfinished.json` after every finished run, writing a new file and then swapping it in, so a crash never leaves half a file. `toto bench --resume` carries on from there and skips the runs already done; the run that was in progress is done again from the start. A normal `toto bench` refuses to start while an unfinished one is saved, so it's never lost by accident.
- **Why:** the first `--compare-features` run takes about 7 hours. On 2026-12-21 the laptop slept and was then turned off partway through, and every result was lost, because they were only saved at the end.
- **Fair numbers:** a benchmark is carried on only if the commit, models, Ollama version, sandbox, tasks, variants and number of runs are all the same as when it started, so numbers measured two different ways are never mixed. RESULTS.md says how many times it was stopped.
- **Sleep:** a run during which the computer slept is measured again, whether it passed or not, because its time and energy mean nothing. On 2026-12-22 the laptop slept for about 3 hours in one run of the Day 6 benchmark (slugify, TOTO + specialists, run 2). It was taken out by hand and measured again; the slept run had passed and the new one failed, and the new one counts. Since then `toto bench` does this by itself.
- **Considered:** one file per run (more files to put back together), or saving only every few runs (loses more when it stops). One file rewritten each time is simplest; it's at most a few hundred KB.

### D49. Traffic between devices is encrypted with a pinned certificate
- **Chose:** TLS 1.3 for everything between devices. The coordinator makes a certificate for itself the first time it starts. A worker remembers that exact certificate when it pairs and accepts no other. Both screens show a 20-character fingerprint of it to compare before the code is typed, like SSH does.
- **Why:** job text has parts of your code in it, and TOTO is meant to be used with a friend's PC, maybe on a network you don't control. There's no certificate authority for a home network, so remembering the certificate is how the worker knows it's the same computer.
- **New dependency:** `cryptography`, only to make the certificate, so only on the coordinator (Krish was fine either way, 2026-12-21). It was already installed on Linux through `keyring`. Workers check the certificate with Python's own `ssl`, so a phone doesn't need it.
- **Trade-off:** the first pairing still depends on a person comparing the fingerprint. A password-based key exchange (PAKE) would check it with the 6-digit code alone, but there's no well-known Python library for one, and writing our own crypto is a bad idea.
- **Considered:** a VPN such as Tailscale (another program on every device), pinning only the certificate's hash (the same safety, but Python's `ssl` has no simple way to do it), and asking people to trust their Wi-Fi.

### D50. License: PolyForm Noncommercial 1.0.0
- **Chose:** anyone may read, use and change TOTO Coder for noncommercial purposes; nobody may sell it or what they build on it. Decided by Krish on 2026-12-22. It's in `LICENSE.md`, word for word, with the copyright line in `NOTICE`.
- **Why:** Krish wants people to be able to use it, but not to build on it and sell it.
- **What it means:** the project is "source-available", not "open source", so the docs never call it open source.
- **Considered:** MIT and Apache-2.0 (both allow selling), PolyForm Shield (companies may use it at work; only competing products are banned), no license at all (nobody may use it).

### D51. Android runs in Termux, set up by a script
- **Chose:** `scripts/termux-setup.sh` installs TOTO on a phone. Python, Ollama and `rpds-py` come from Termux's packages, `pydantic-core` is built on the phone from the exact version and sha256 in `uv.lock`, and the rest comes from PyPI. TOTO leaves out `huggingface-hub` and `cryptography` on Android, because a worker doesn't need them.
- **Why:** PyPI has no Android builds of the parts written in Rust, and `uv sync` tries to build all of them, which takes long and often runs a phone out of memory. This way there is one build.
- **How it was tested (2026-12-22):** in a container from Termux's official image, built with the same script. It ran `granite4.2:3b` on the CPU (10.6 tokens/s with 6 threads of a Ryzen 7 7840HS), paired over TLS, wrote one job of four, and the run passed. It was also cut off mid-job twice, and both runs still finished. That shows TOTO works with Android's packages. It says nothing about a phone's speed, memory or battery limits.
- **Considered:** an Android app (far too much for now), a full Linux inside Termux with `proot-distro` (ready-made packages, but slower and larger), and an online phone emulator (someone else's computer, and it can't join the Wi-Fi).

### D52. v0.1.0 ships with a tied benchmark
- **Chose:** tag v0.1.0. The rule was fixed before the final run: all 66 runs finish, TOTO makes no cloud calls, and TOTO passes at least as many hidden tests as one model alone. The result was 23 of 33 for both, so it passed the rule with nothing to spare.
- **What it means:** on these small tasks, splitting the work did not raise the pass rate. Earlier versions were ahead (25 against 22 on Day 4, 26 against 21 on Day 6), so the difference between runs is as large as the gap we hoped to measure. The README says it was a tie and makes no claim that TOTO scores higher.
- **Weak spots:** `parse-duration` failed in all 6 runs, and TOTO did worse than one model on `extract-helper` and `fix-batches`, by one run each.
- **Also considered:** running it again until TOTO is ahead (that is picking the result we like), or adding all three runs together (they measured different versions).
- **Next:** more and larger tasks, where splitting has more to offer, before claiming any gain in quality.

### D53. The demo is an animated film, made on this computer
- **Chose:** a 69-second animation in place of a screen recording. The pictures are drawn by code in a browser, the two voices come from Kokoro (a small speech model, Apache 2.0), and the effects and music are made in Python. Nothing used a cloud AI service.
- **Why:** Krish asked for an animation. A real run is mostly waiting, and it can't show several devices at once. The README says it is an animation, so nobody takes it for a recording.
- **Numbers in it:** 23 of 33 test runs and 0 cloud calls come from `docs/RESULTS.md`. The market share (86% for two companies) is an outside estimate and is marked as one on screen. The prices come from an official price page. All sources are in `docs/demos/film/README.md`. The film names no company.
- **Considered:** recording a run on real devices (still useful once a real phone and a second computer have been tested), and an online voice service (it would break the point of the project).
- **Size:** the repo gets the 28 MB copy, not the 67 MB one, because GitHub warns above 50 MB and git keeps every version for good.

### D54. The landing page is uploaded by hand and has one release switch
- **Chose:** upload only `index.html` and `assets/` to Netlify, first as a draft, then publish that same draft. The page has one setting, `data-release` on the `<html>` tag: `soon` hides every GitHub link and the install steps, `out` shows them.
- **Why:** while the repo was private, a GitHub link led visitors to an error page. One switch means launch day is a one-word change that has already been tested.
- **Why not connect Netlify to GitHub:** every push would go live at once, and Netlify would serve the whole repo folder, private notes included, unless it was set up with care.
- **What the page says:** the tie (23 of 33 for both), the tests on one laptop only, and that the film is an animation. Claims from before the build that v0.1 doesn't meet were removed.
- **Size:** the page uses a 15.5 MB copy of the film, loaded only when someone presses play.

### D55. The repo is public under the same license
- **Chose:** make the repo public on 2026-12-23, as an early v0.1. Approved by Krish.
- **Checked first:** the license text matches the official one word for word, no secrets in the whole git history, all tests pass on three systems, and every link in the docs works.
- **Changed for it:** removed two files of step-by-step build notes, added a private way to report security problems, and deleted the `day-1` to `day-7` branches, whose work is all in `main`.
- **What the license means in practice:** personal use, study and noncommercial groups are fine, and so are changed copies under the same terms. A company needs Krish's permission to use it for business. Krish holds the copyright, so Krish can still sell it or give someone a paid license.
- **Worth knowing:** code from other people stays theirs. Before merging someone's contribution, agree in writing that it may be used under this license and in paid ones.
