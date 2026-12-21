# Results

Measured on 2026-12-21 with `uv run toto bench --repeat 3`, which also writes this file. Raw numbers are in `.toto/bench/`.

**Baseline:** the model plans, then does the whole request as one job. **TOTO:** the plan's jobs run separately, then everything is checked together and reviewed. Both use the same model, the same three tries per job and the same sandbox. A run counts as passed only if the task's hidden tests pass.

## Setup

- Computer: Windows 11, AMD Ryzen 7 7840HS w/ Radeon 780M Graphics (16 logical cores), 15.3 GB RAM, NVIDIA GeForce RTX 4060 Laptop GPU (8.0 GB)
- Model for planner: qwen3.5:9b (Ollama id 56671c2ab938, 8192 context, thinking off)
- Ollama 0.40.6, sandbox: docker (toto-sandbox:075f7afdea76)
- TOTO 0.1.0.dev0 at commit `3907a6b`

## Summary

| | Baseline | TOTO |
|---|---|---|
| Hidden tests passed | 22/33 (67%) | 25/33 (76%) |
| Passed, unseen tasks only | 8/15 (53%) | 12/15 (80%) |
| Median time | 44 s | 51 s |
| Median tokens | 2,511 | 3,206 |
| Jobs per run | 1.0 | 1.4 |
| Tries per job | 1.76 | 1.37 |
| Cloud calls | 0 | 0 |
| GPU energy per run | 1.26 Wh | 1.81 Wh |
| CPU energy per run | n/a | n/a |

## Per task

| Task | Kind | Baseline passed | TOTO passed | Baseline time | TOTO time |
|---|---|---|---|---|---|
| extract-helper | refactor | 1/3 (33%) | 2/3 (67%) | 50 s | 51 s |
| fix-batches * | bug fix | 3/3 (100%) | 3/3 (100%) | 16 s | 28 s |
| fix-word-count | bug fix | 1/3 (33%) | 2/3 (67%) | 14 s | 16 s |
| merge-ranges * | feature | 3/3 (100%) | 3/3 (100%) | 37 s | 36 s |
| parse-duration * | feature | 1/3 (33%) | 0/3 (0%) | 134 s | 149 s |
| pricing-page | web page | 3/3 (100%) | 3/3 (100%) | 36 s | 56 s |
| rename-function | refactor | 3/3 (100%) | 3/3 (100%) | 19 s | 23 s |
| shorten * | feature | 1/3 (33%) | 1/3 (33%) | 106 s | 294 s |
| signup-page * | web page | 3/3 (100%) | 3/3 (100%) | 50 s | 39 s |
| slugify * | feature | 3/3 (100%) | 3/3 (100%) | 58 s | 118 s |
| stack-tests | tests only | 0/3 (0%) | 2/3 (67%) | 44 s | 23 s |

\* Used while the prompts were being developed, so not unseen.

## What this shows

- TOTO passed 3 more runs than the baseline, out of 33 each.
- TOTO's median run took 1.2 times as long as the baseline's.
- On the 5 tasks not used while developing the prompts, the baseline passed 8 of 15 runs and TOTO 12 of 15.
- Only TOTO ever passed: stack-tests.
- Only the baseline ever passed: parse-duration.
- No run connected to anything outside this computer and its network.
- Each mode ran every task 3 times. Small models vary from run to run, so a difference of one or two runs can be chance.
