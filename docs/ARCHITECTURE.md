# Architecture

## Pieces

```
            your request
                 |
        +--------v---------+          LAN (mDNS + HTTP/JSON)
        |   Coordinator    |  <------------------------------+
        |  (toto serve)    |                                 |
        |  planner model   |     +-----------+   +-----------+-----+
        |  task graph      | --> | Worker A  |   | Worker B        |
        |  scheduler       | --> | python    |   | html, css       |
        |  diff applier    |     | llama-srv |   | llama-srv + LoRA|
        |  PR agent        |     +-----------+   +-----------------+
        |  report          | --> +-----------------------------+
        +------------------+     | Test runner (no AI needed)  |
                                 | sandbox: Docker or temp dir |
                                 +-----------------------------+
```

- **Coordinator** runs on the strongest device. It owns the repo, runs the planner, keeps the task graph, hands out jobs, applies diffs and writes the report.
- **Worker** runs on every device. It serves one small model (or none, for test runners), takes a job, returns a diff or a check result.
- **Model server** is `llama-server` (or Ollama) on each device, OpenAI-compatible. One model with several parallel slots beats several loaded models: same speed-up, far less memory.

Only small text travels over the network (job text, file snippets, diffs). Models never move between devices at run time.

## A run, step by step

1. `toto run "<request>"` -> coordinator builds repo context (tree + summaries).
2. Planner returns a `TaskGraph` (JSON schema enforced). Coordinator validates it.
3. Scheduler leases ready jobs (dependencies done, files not locked) to free devices that fit.
4. Worker gets job + needed files, asks its model, returns a unified diff.
5. Coordinator applies the diff on `toto/run-<id>`. Conflict -> job re-queued with the conflict.
6. Job's check runs in the sandbox on a test runner. Fail -> job goes back with the error (max 2 retries). Fixed failures are saved to the mistakes log.
7. When all jobs pass, the PR agent reviews the full diff, then the planner signs off. Report written.

## Data formats (pydantic models, JSON on the wire)

TaskGraph (planner output):

```json
{
  "goal": "Add a signup page with email confirmation",
  "tasks": [
    {"id": "t1", "specialist": "html", "title": "Signup page structure",
     "files": ["signup.html"], "depends_on": [], "check": {"type": "command", "run": "npx html-validate signup.html"}},
    {"id": "t2", "specialist": "css", "title": "Style signup page",
     "files": ["signup.css"], "depends_on": ["t1"], "check": {"type": "lint"}},
    {"id": "t3", "specialist": "python", "title": "POST /signup endpoint",
     "files": ["api/signup.py", "tests/test_signup.py"], "depends_on": [], "check": {"type": "pytest", "path": "tests/test_signup.py"}}
  ]
}
```

Rules: ids unique and made of letters, digits, `-` and `_`; no cycles; `files` relative to the repo root, never a folder and never inside `.git` or `.toto`; every task has a check; a `pytest` check only uses tests that exist or that this job or an earlier one writes.

Every connection is TLS 1.3 to a certificate the coordinator makes for itself; the worker remembers it when it pairs and accepts no other (D49).

Pairing, once per device (`POST /pair`, the only unsigned request): the code from the coordinator's screen in, a device id and a 256-bit key out. After that every request is signed with the key and every reply is signed back (D35).

Device registration (worker -> coordinator, `POST /register`):

```json
{"name": "old-thinkpad", "os": "Linux", "cpu_cores": 4, "ram_gb": 8, "gpus": [],
 "roles": ["coder"], "specialists": ["html", "css"],
 "model": {"name": "granite4.2:3b", "context": 16384},
 "sandbox": null, "slots": 1, "toto_version": "0.1.0"}
```

Job lease (`POST /lease`, long-poll) and result (`POST /result`). A check job carries the project as a gzipped tar instead of `task`/`files`:

```json
{"lease_id": "L-3f9a0c1d2e4b5a6c", "lease_timeout_s": 180,
 "job": {"kind": "code", "task": {"id": "t2", "specialist": "css", "...": "..."},
         "request": "...", "files": {"signup.css": null}, "earlier": ["--- a/signup.html ..."],
         "feedback": "", "attempt": 1, "context": "..."}}
```

```json
{"lease_id": "L-3f9a0c1d2e4b5a6c",
 "done": {"kind": "code", "result": {"diff": "--- /dev/null\n+++ b/signup.css\n@@ ...",
          "tokens_in": 1900, "tokens_out": 812, "seconds": 41.2}}}
```

Heartbeat (`POST /heartbeat`, every 10 s): the leases the worker is still on in, the ones the coordinator took back out. `GET /devices` lists devices for `toto devices`; `GET /models` and `GET /models/{name}` share models (D41).

Mistake log line (`.toto/mistakes.jsonl`):

```json
{"specialist": "python", "pattern": "email sent before user saved",
 "bad": "send_email(user); db.save(user)", "fix": "db.save(user); send_email(user)", "run": "r17"}
```

## Model tiers (starting point; check current releases)

| Free memory | Role | Example model class (quantised Q4) |
|---|---|---|
| under 4 GB | test runner only | none |
| 4 to 8 GB | specialist | 1.5B to 3B coder model |
| 8 to 16 GB | specialist or small planner | 7B to 8B coder, or a ~20B mixture-of-experts model |
| 24 GB and up | planner | 24B to 32B coder model |

Model names live in `toto.toml`, never in code.

## Models: trained on Colab, stored on Hugging Face, fetched on demand

```
Colab (GPU)                    Hugging Face (private repos)         Your devices
train LoRA per specialist  ->  toto-lora-css.gguf  (tens of MB)  ->  toto models pull
convert to GGUF adapter        toto-lora-python.gguf ...            cache with a size cap
upload                         base model: pinned upstream repo     llama-server -m base --lora css
```

- **One base model + small adapters.** Every specialist shares one base GGUF (about 2 GB for 3B). Each specialist is a LoRA adapter of tens of MB. Six merged models would cost about 12 GB per device; base + six adapters costs about 2.3 GB.
- **Registry in `toto.toml`.** Each model entry pins a repo, a file, a revision (commit hash) and a sha256. TOTO refuses files whose hash doesn't match.
- **Fetch on demand.** A device downloads only the base model and the adapters for its roles, when it first needs them (`huggingface_hub.hf_hub_download`). Then `llama-server -m base.gguf --lora <adapter>.gguf`. Adapters can be swapped at runtime through the server's `/lora-adapters` endpoint.
- **Cache with a cap.** `cache_max_gb` per device. Least-recently-used files are deleted first. `toto models list | pull | prune`.
- **Download once, share on the LAN.** The coordinator caches models and serves them to workers over the local network, so a friend's PC never needs your Hugging Face token or internet.
- **Offline after the first pull.** With everything cached, TOTO runs with `HF_HUB_OFFLINE=1`.
- **Safe formats only.** GGUF and safetensors. Never load pickle (`.bin`, `.pt`) weights.

Example registry entries. `backend = "ollama"` models are pulled, stored and run by Ollama; `backend = "gguf"` files go into TOTO's own cache for `llama-server`:

```toml
[models.planner]
backend = "ollama"
model = "<name>:<tag>"
context = 8192

[models.base]
backend = "gguf"
repo = "<publisher>/<3B-coder-model>-GGUF"   # upstream, not re-uploaded
file = "<model>-Q4_K_M.gguf"
revision = "<commit hash>"
sha256 = "<hash>"

[models.lora_css]
repo = "krishgupta69/toto-lora-css"           # private
file = "toto-lora-css-f16.gguf"
revision = "<commit hash>"
sha256 = "<hash>"
base = "base"
```

## Sandbox

- Preferred: Docker with no network, no mounts, no rights, a read-only system, and limits on memory, CPU, processes, disk and time. The project is streamed into memory inside the container. Build the image once with `toto sandbox build`.
- Fallback (your own devices only): temp directory copy + subprocess with timeout. Print a clear warning.
- Checks only have Python, its standard library and pytest. If a check needs a program the sandbox doesn't have, the job is linted instead.
- Lent devices (friend's PC) require Docker. No Docker, no code execution there; that device can still write code.

## Security on the LAN

- Everything between devices is encrypted with TLS 1.3 and the coordinator's own certificate, which a person compares by its fingerprint at the first pairing.
- Pairing code once (6 digits, 5 minutes, one device, 5 tries), then a per-device key that never crosses the network again: requests and replies are signed with HMAC-SHA256, with a time and a nonce against replays.
- The coordinator listens on its private home-network address only, never `0.0.0.0` unless the user sets it.
- Workers only accept replies signed with their own key, so they only take jobs from the coordinator they paired with.
- Bodies have size limits; the model endpoint only serves models named in `toto.toml`.
- The checks of the finished branch always run on the coordinator.
- Full review and open risks: [SECURITY.md](SECURITY.md). Setting devices up: [DEVICES.md](DEVICES.md).
