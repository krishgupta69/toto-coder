# Results: do specialists and the PR agent help?

This is the Day 6 comparison, kept from before v0.1.0 was finished. It's why both features are off by default (D46 in [DECISIONS.md](DECISIONS.md)). The results for v0.1.0 are in [RESULTS.md](RESULTS.md).

Measured on 2026-12-21 with `uv run toto bench --repeat 3 --compare-features`. Raw numbers are in `.toto/bench/`.

**Baseline:** the model plans, then does the whole request as one job. **TOTO:** the plan's jobs run separately, then everything is checked together and reviewed. Both use the same model, the same three tries per job and the same sandbox. A run counts as passed only if the task's hidden tests pass.

## Setup

- Computer: Windows 11, AMD Ryzen 7 7840HS w/ Radeon 780M Graphics (16 logical cores), 15.3 GB RAM, NVIDIA GeForce RTX 4060 Laptop GPU (8.0 GB)
- Model for planner: qwen3.5:9b (Ollama id 56671c2ab938, 8192 context, thinking off)
- Ollama 0.40.6, sandbox: docker (toto-sandbox:075f7afdea76)
- TOTO 0.1.0.dev0 at commit `c142513`
- Stopped and carried on with `--resume` 2 times; runs finished before a stop were kept, the one in progress was run again
- TOTO: no extra features
- TOTO + review: with review
- TOTO + specialists: with specialists
- TOTO + specialists + review: with specialists, review

## Summary

| | Baseline | TOTO | TOTO + review | TOTO + specialists | TOTO + specialists + review |
|---|---|---|---|---|---|
| Hidden tests passed | 21/33 (64%) | 26/33 (79%) | 24/33 (73%) | 21/33 (64%) | 22/33 (67%) |
| Passed, unseen tasks only | 12/15 (80%) | 14/15 (93%) | 10/15 (67%) | 10/15 (67%) | 10/15 (67%) |
| Median time | 45 s | 40 s | 138 s | 47 s | 89 s |
| Median tokens | 2,828 | 3,260 | 8,896 | 4,197 | 8,612 |
| Jobs per run | 1.0 | 1.4 | 1.8 | 1.7 | 1.7 |
| Tries per job | 1.70 | 1.36 | 1.87 | 1.53 | 1.70 |
| Cloud calls by TOTO | 0 | 0 | 0 | 0 | 0 |
| GPU energy per run | 1.19 Wh | 1.32 Wh | 3.18 Wh | 2.20 Wh | 2.46 Wh |
| CPU energy per run | n/a | n/a | n/a | n/a | n/a |

## Per task

| Task | Kind | Baseline passed | TOTO passed | TOTO + review passed | TOTO + specialists passed | TOTO + specialists + review passed |
|---|---|---|---|---|---|---|
| extract-helper | refactor | 2/3 (67%) | 2/3 (67%) | 2/3 (67%) | 0/3 (0%) | 0/3 (0%) |
| fix-batches * | bug fix | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) |
| fix-word-count | bug fix | 3/3 (100%) | 3/3 (100%) | 2/3 (67%) | 3/3 (100%) | 2/3 (67%) |
| merge-ranges * | feature | 2/3 (67%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) |
| parse-duration * | feature | 0/3 (0%) | 0/3 (0%) | 2/3 (67%) | 0/3 (0%) | 1/3 (33%) |
| pricing-page | web page | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) |
| rename-function | refactor | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) |
| shorten * | feature | 0/3 (0%) | 1/3 (33%) | 0/3 (0%) | 0/3 (0%) | 0/3 (0%) |
| signup-page * | web page | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) | 3/3 (100%) |
| slugify * | feature | 1/3 (33%) | 2/3 (67%) | 3/3 (100%) | 2/3 (67%) | 2/3 (67%) |
| stack-tests | tests only | 1/3 (33%) | 3/3 (100%) | 0/3 (0%) | 1/3 (33%) | 2/3 (67%) |

\* Used while the prompts were being developed, so not unseen.

## What this shows

- TOTO passed 5 more runs than the baseline, out of 33 each.
- TOTO's median run took 0.9 times as long as the baseline's.
- On the 5 tasks not used while developing the prompts, the baseline passed 12 of 15 runs and TOTO 14 of 15.
- Only TOTO ever passed: shorten.
- TOTO + review passed 24 of 33 runs, against 26 for plain TOTO (10 against 14 on the unseen tasks). Its median run took 3.4 times as long.
- TOTO + specialists passed 21 of 33 runs, against 26 for plain TOTO (10 against 14 on the unseen tasks). Its median run took 1.2 times as long.
- TOTO + specialists + review passed 22 of 33 runs, against 26 for plain TOTO (10 against 14 on the unseen tasks). Its median run took 2.2 times as long.
- TOTO connected to nothing outside this computer and its network. (Measured in TOTO's own process. Ollama is a separate program that looks for its own updates.)
- Each mode ran every task 3 times. Small models vary from run to run, so a difference of one or two runs can be chance.
