# Decisions

One entry per decision: what we chose, why, and what else we looked at. Newest at the bottom. Write it so you could say it out loud in an interview.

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
