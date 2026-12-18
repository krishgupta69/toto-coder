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

