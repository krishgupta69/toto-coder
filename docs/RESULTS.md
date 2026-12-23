# Results

Measured on 2026-12-22 with `uv run toto bench --repeat 3`, which also writes this file. Raw numbers are in `.toto/bench/`.

**Baseline:** the model plans, then does the whole request as one job. **TOTO:** the plan's jobs run separately, then everything is checked together and reviewed. Both use the same model, the same three tries per job and the same sandbox. A run counts as passed only if the task's hidden tests pass.

## Setup

- Computer: Windows 11, AMD Ryzen 7 7840HS w/ Radeon 780M Graphics (16 logical cores), 15.3 GB RAM, NVIDIA GeForce RTX 4060 Laptop GPU (8.0 GB)
- Model for planner: qwen3.5:9b (Ollama id 56671c2ab938, 8192 context, thinking off)
- Ollama 0.40.6, sandbox: docker (toto-sandbox:075f7afdea76)
- TOTO 0.1.0 at commit `b9491fe`
- TOTO: no extra features

## Summary

| | Baseline | TOTO |
|---|---|---|
| Hidden tests passed | 23/33 (70%) | 23/33 (70%) |
| Passed, unseen tasks only | 11/15 (73%) | 11/15 (73%) |
| Median time | 52 s | 56 s |
| Median tokens | 2,656 | 3,254 |
| Jobs per run | 1.0 | 1.5 |
| Tries per job | 1.73 | 1.45 |
| Cloud calls by TOTO | 0 | 0 |
| GPU energy per run | 1.72 Wh | 1.86 Wh |
| CPU energy per run | n/a | n/a |

## Per task

| Task | Kind | Baseline passed | TOTO passed | Baseline time | TOTO time |
|---|---|---|---|---|---|
| extract-helper | refactor | 2/3 (67%) | 1/3 (33%) | 20 s | 132 s |
| fix-batches * | bug fix | 3/3 (100%) | 2/3 (67%) | 15 s | 278 s |
| fix-word-count | bug fix | 3/3 (100%) | 3/3 (100%) | 14 s | 16 s |
| merge-ranges * | feature | 3/3 (100%) | 3/3 (100%) | 73 s | 42 s |
| parse-duration * | feature | 0/3 (0%) | 0/3 (0%) | 137 s | 207 s |
| pricing-page | web page | 3/3 (100%) | 3/3 (100%) | 60 s | 58 s |
| rename-function | refactor | 3/3 (100%) | 3/3 (100%) | 19 s | 23 s |
| shorten * | feature | 2/3 (67%) | 2/3 (67%) | 142 s | 115 s |
| signup-page * | web page | 3/3 (100%) | 3/3 (100%) | 53 s | 31 s |
| slugify * | feature | 1/3 (33%) | 2/3 (67%) | 422 s | 109 s |
| stack-tests | tests only | 0/3 (0%) | 1/3 (33%) | 20 s | 32 s |

\* Used while the prompts were being developed, so not unseen.

## What this shows

- TOTO and the baseline passed the same number of runs, out of 33 each.
- TOTO's median run took 1.1 times as long as the baseline's.
- On the 5 tasks not used while developing the prompts, the baseline passed 11 of 15 runs and TOTO 11 of 15.
- Only TOTO ever passed: stack-tests.
- TOTO connected to nothing outside this computer and its network. (Measured in TOTO's own process. Ollama is a separate program that looks for its own updates.)
- Each mode ran every task 3 times. Small models vary from run to run, so a difference of one or two runs can be chance.
