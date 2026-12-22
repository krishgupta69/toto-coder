# TOTO Coder v0.1.0

The first version of TOTO Coder: a coding tool that runs small AI models on your own computers. You describe a change; it plans small jobs, writes the code, tests every change in a sandbox and leaves the result on a new git branch. Nothing goes to the cloud.

## What's in it

- `toto run "<request>"` plans, writes, checks and reviews a change to a git project.
- `toto scan` shows your hardware and the size of model that fits it.
- `toto serve` and `toto worker` share the jobs with other computers on your Wi-Fi. Traffic is encrypted, devices pair once with a 6-digit code, and a job moves to another device if one disappears.
- `toto bench` measures TOTO against the same model working alone, on eleven tasks with hidden tests.
- A Docker sandbox without network or access to your files for all code that models write.

## Results

<!-- results:start -->
| | One model alone | TOTO |
|---|---|---|
| Hidden tests passed | 23 of 33 | 23 of 33 |
| Passed, on the 5 tasks never used to tune the prompts | 11 of 15 | 11 of 15 |
| Median time | 52 s | 56 s |
| Cloud calls by TOTO | 0 | 0 |
<!-- results:end -->

In this run it was a tie: splitting the work passed as many hidden tests as one model doing everything, and took slightly longer. Two earlier versions of TOTO were 3 and 5 runs ahead on the same tasks.

Every number, including the tasks TOTO fails, is in [RESULTS.md](RESULTS.md).

## Know before you use it

- It suits small, specific changes to small projects. Read every branch before you merge it.
- It needs git, uv, Ollama and Docker. An 8 GB GPU is comfortable; without one it's slow.
- Sharing jobs was tested on one computer, with Docker containers as the other devices, one of them with Android's Termux packages and its own model. It hasn't been tried on a second real computer or a real phone yet.
- [SECURITY.md](SECURITY.md) lists the risks that are still open.

## License

PolyForm Noncommercial 1.0.0: free for any noncommercial use. You may not sell it, or anything built on it.
