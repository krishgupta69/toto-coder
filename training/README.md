# Training specialists on Colab

Pipeline: **Colab GPU -> LoRA adapter -> GGUF -> private Hugging Face repo -> devices pull on demand.**

## One-time setup
1. In Colab, open "Colab paid products" and link your Google AI plan so your compute units show up.
2. On Hugging Face: Settings -> Access Tokens -> create a **write** token. In Colab, add it under Secrets as `HF_TOKEN` (never paste it into a cell).
3. Mount Google Drive in the notebook and save checkpoints there, so a disconnect doesn't lose the run.

## Per specialist (css, html, js, python, tests, docs)
1. Load the shared 3B base with Unsloth in 4-bit and add a LoRA (rank 16 is a good start).
2. Train on that specialist's data (exported from TOTO runs, see PLAN.md Phase 7). A T4 is enough.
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
