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

Rules: ids unique, no cycles, `files` relative to repo root, every task has a check.

Device registration (worker -> coordinator):

```json
{"device_id": "old-thinkpad", "os": "linux", "ram_gb": 8, "gpu": null,
 "roles": ["specialist"], "specialists": ["html", "css"],
 "model": {"name": "from toto.toml", "context": 8192, "slots": 2},
 "lend": {"until": "2026-12-20T18:00:00Z", "max_ram_gb": 6, "idle_only": false}}
```

Job lease (coordinator -> worker) and result (worker -> coordinator):

```json
{"lease_id": "L42", "task_id": "t2", "expires_in_s": 180,
 "specialist": "css", "instructions": "...", "files": {"signup.html": "<...>"},
 "past_mistakes": ["Use relative units for spacing; fixed px broke mobile in run 17"]}
```

```json
{"lease_id": "L42", "status": "ok", "diff": "--- a/signup.css\n+++ b/signup.css\n@@ ...",
 "tokens_out": 812, "seconds": 41.2}
```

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

## Sandbox

- Preferred: Docker, `--network none`, CPU and memory limits, the job workspace mounted, everything else unreachable.
- Fallback (your own devices only): temp directory copy + subprocess with timeout. Print a clear warning.
- Lent devices (friend's PC) require Docker. No Docker, no code execution there; that device can still write code.

## Security on the LAN

- Pairing code once, then a per-device token on every request.
- Coordinator and workers bind to the LAN interface, never `0.0.0.0` on public networks by default.
- Workers accept jobs only from the coordinator they paired with.
