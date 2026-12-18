# Training specialists on Colab

Pipeline: **Colab GPU -> LoRA adapter -> GGUF -> private Hugging Face repo -> devices pull on demand.**

## One-time setup
1. In Colab, open "Colab paid products" and link your Google AI plan so your compute units show up.
2. On Hugging Face: Settings -> Access Tokens -> create a **write** token. In Colab, add it under Secrets as `HF_TOKEN` (never paste it into a cell).
3. Mount Google Drive in the notebook and save checkpoints there, so a disconnect doesn't lose the run.

## Two ways to launch a run

Both run the same script, `training/train_lora.py`.

**Route A: Colab CLI** (macOS, Linux, or WSL on Windows)
```bash
uv tool install google-colab-cli        # once; then sign in when it asks
colab run --gpu T4 training/train_lora.py --specialist css --repo krishgupta69/toto-lora-css
```
The VM is released when the script ends.

**Route B: Claude Code + your Chrome** (works on Windows)
1. Install the Claude in Chrome extension, then start Claude Code with `claude --chrome`.
2. Make sure you're signed in to Google and Hugging Face in Chrome yourself.
3. Give Claude Code this:
   > Using Chrome, open training/toto_lora.ipynb in Colab. Set the runtime to T4 GPU. Set SPECIALIST to css in the first cell. Run all cells and watch the output until it finishes. Then open huggingface.co/krishgupta69/toto-lora-css and confirm the new GGUF file is there. Disconnect and delete the runtime at the end. If anything asks me to sign in, stop and tell me.

## Per specialist (css, html, js, python, tests, docs)
1. Load the shared 3B base with Unsloth in 4-bit and add a LoRA (rank 16 is a good start).
2. Train on that specialist's data (exported from TOTO runs, see "After the week" in PLAN.md). A T4 is enough.
3. Save the adapter as safetensors to Drive.
4. Convert it for llama.cpp:
   ```bash
   python llama.cpp/convert_lora_to_gguf.py <adapter_dir> --outfile toto-lora-css-f16.gguf --outtype f16
   ```
5. Upload to a private repo:
   ```python
   from huggingface_hub import HfApi
   api = HfApi()
   api.create_repo("krishgupta69/toto-lora-css", private=True, exist_ok=True)
   api.upload_file(path_or_fileobj="toto-lora-css-f16.gguf",
                   path_in_repo="toto-lora-css-f16.gguf",
                   repo_id="krishgupta69/toto-lora-css")
   ```
6. Run the specialist's eval set. Only add the adapter to `toto.toml` if it beats the prompted base model.

## Notes
- Don't re-upload the base model. Point the registry at the upstream GGUF repo, pinned to a commit.
- Keep training data and adapters private if they contain your own or anyone else's code.
- Avoid hosted "convert my LoRA" tools for private adapters if they publish the result as a public repo.
- Check the current Unsloth notebook for exact training code; its API changes often.
