# Models tested

Living log, newest first. A model counts only after it ran on our own eval set. Fill one row per model per device.

| Date | Model (exact file) | Size | Device | Role | Pass rate | Tokens/s | Notes |
|---|---|---|---|---|---|---|---|
| 2026-12-21 | qwen3.5:9b (Q4_K_M, `56671c2ab938`) | 6.6 GB | RTX 4060 laptop, 8 GB | planner and worker | 14/18 hidden | 33 | **Picked** (D30). Whole runs with hidden tests, 8192 context, 88% on the GPU. |
| 2026-12-20 | qwen2.5-coder:7b (Q4_K_M, `dae161e27b0e`) | 4.7 GB | RTX 4060 laptop, 8 GB | worker, whole files | 12/18 | see below | **Now does both roles** (D25). A usable change every time; all 6 misses were the same `slugify` bug with accents. |
| 2026-12-20 | granite4.2:3b (Q4_K_M, `40577dc168a3`) | 2.2 GB | RTX 4060 laptop, 8 GB | worker, whole files | 6/18 | see below | Good pages, but no correct bug fix or `slugify`. Suggested only for small devices. |
| 2026-12-20 | qwen2.5-coder:7b (Q4_K_M, `dae161e27b0e`) | 4.7 GB | RTX 4060 laptop, 8 GB | planner | 8/15 | 49 | **Picked as planner.** Every plan right, fits fully on the GPU. Its diffs replaced a line with the same line, so they applied but fixed nothing. |
| 2026-12-20 | granite4.2:3b (Q4_K_M, `40577dc168a3`) | 2.2 GB | RTX 4060 laptop, 8 GB | worker | 9/15 | 83 | **Picked as worker.** The only model with correct `slugify` code and a correct diff every time. Weak at plans, and rambles on harder functions. |
| 2026-12-20 | granite4.2:8b (Q4_K_M, `f586c02fdecd`) | 5.3 GB | RTX 4060 laptop, 8 GB | planner | 7/15 | 31 | Every plan right, but rambles in its answers, and 9% ran on the CPU. |
| 2026-12-20 | qwen3.5:4b (Q4_K_M, `d8b0f5e9760c`) | 3.3 GB | RTX 4060 laptop, 8 GB | worker | 6/15 | 62 | Every plan right. Diffs had the right fix but wrong line counts (`git apply --recount` accepts them). Forgot imports. |
| 2026-12-20 | qwen2.5-coder:3b (Q4_K_M, `f72c60cabf62`) | 1.9 GB | RTX 4060 laptop, 8 GB | worker | 4/15 | 93 | Fastest, but no correct Python function and no diff that applied. |
| 2026-12-20 | mimo-v2.6:9b (Q4_K_M) | 6.6 GB | RTX 4060 laptop, 8 GB | planner | not tested |  | Newest coding model this size. Needs Ollama 0.40.15 or newer; this laptop has 0.40.6. Worth testing after an update. |

## How the 2026-12-20 test worked

`benchmarks/compare_models.py` asked every model the same five short prompts, three times each (15 answers), with thinking off, temperature 0.2 and 8192 tokens of context on Ollama 0.40.6. Tokens/s includes reading the prompt.

| Prompt | qwen2.5-coder 7B | granite4.2 3B | granite4.2 8B | qwen3.5 4B | qwen2.5-coder 3B |
|---|---|---|---|---|---|
| `slugify()` | 2/3 | **3/3** | 0/3 | 0/3 | 0/3 |
| `parse_duration()` | 0/3 | 0/3 | 0/3 | 0/3 | 0/3 |
| Fix a bug, as a diff | 0/3 | **3/3** | 1/3 | 0/3 | 0/3 |
| Signup page (HTML and CSS) | 3/3 | 3/3 | 3/3 | 3/3 | 3/3 |
| Plan a request, as JSON | **3/3** | 0/3 | **3/3** | **3/3** | 1/3 |

**How answers were judged.** The sandbox arrives on Day 3, so nothing the models wrote was run. Diffs were applied with git and the result compared with the known fix, pages and plans were parsed and checked, and the Python functions were reviewed by reading them.

**What to keep in mind**
- This is a small test: 15 answers per model, and scores moved by one between runs. It's enough to choose a starting point. The Day 4 benchmark gives the real numbers.
- Granite 4.2 and Qwen 3.5 are built to think before answering. They may do better with `thinking = true`, at the cost of many more tokens.
- The prompt wording and two of the checks were fixed after trying them on granite4.2 3B, then frozen before any other model ran.

**What Day 3 should do about it**
- Refuse diffs that change nothing. They apply cleanly and look like success.
- Allow `git apply --recount`. Small models often get the fix right and the line counts wrong.

## Second test, as a worker (Day 3)

The Day 1 test asked for diffs. On Day 3 we compared that with asking for whole files (D24), then ran TOTO's real worker code on three jobs, six times each. Nothing the models wrote was run: the bug fix was compared with the known fix, the page was checked for its required parts, and `slugify` was read.

| Job | qwen2.5-coder 7B | granite4.2 3B |
|---|---|---|
| Usable change | **18/18** | 17/18 |
| `slugify()` correct at the first try | 0/6 | 0/6 |
| Bug fix correct | **6/6** | 0/6 |
| Signup page correct | **6/6** | **6/6** |
| Time for all 18 | 72 s | 78 s |

## Third test, whole runs with hidden tests (Day 3)

Each run is a complete `toto run`: plan, jobs, checks in the Docker sandbox, review, then the hidden tests. The first three tasks are the starter tasks; the other three were written only for this test and aren't in the benchmark. One model did everything, without thinking, with the Day 3 prompts.

| Task | qwen2.5-coder 7B (16384 context) | qwen3.5 9B (8192 context) |
|---|---|---|
| `slugify` | 0/8 | 3/3 |
| bug fix | 1/1 | 3/3 |
| signup page | 1/1 | 3/3 |
| `parse_duration` | 0/8 | 1/3 |
| `merge_ranges` | 3/4 | 3/3 |
| `shorten` | 0/4 | 1/3 |
| Time per run | about 20 to 75 s | about 30 to 440 s |

The 7B column mixes runs from two prompt versions, so read it as "rarely passes" rather than as exact numbers. The 9B is slower because about 12% of it doesn't fit on an 8 GB GPU.
