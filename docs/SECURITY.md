# Network security review

The question: someone else on the same Wi-Fi is hostile. What can they do to a TOTO coordinator or worker, and what stops them? Reviewed on 2026-12-21 against `toto/net/`, and again on 2026-12-22 when encryption was added. Every "Handled" row has a test, named in brackets.

## Report a security problem

Please don't open a public issue. Use the [private report form](https://github.com/krishgupta69/toto-coder/security/advisories/new) instead: only the maintainer can read it. You need a GitHub account. Say what you did, what happened and which version you used. TOTO Coder is made by one person, so an answer can take a few days. Fixes go into the newest version only.

## Risks and how each is handled

| Risk | What stops it | Status |
|---|---|---|
| **Guessing the pairing code** | 6 random digits, valid 5 minutes, one device only, cancelled after 5 wrong tries. A new code needs the person at the coordinator to press Enter, so there are 5 guesses in a million per code. Compared in constant time. [`test_the_pairing_code_works_once_and_stops_after_wrong_guesses`, `test_a_pairing_code_expires`] | Handled |
| **Reading the traffic** (job text has parts of your code in it) | Everything between devices is TLS 1.3, pairing included. The coordinator makes its own certificate, and a paired worker accepts that exact certificate and no other (D49). Plain HTTP gets no answer. [`test_someone_listening_on_the_wifi_learns_nothing`, `test_a_worker_only_talks_to_the_coordinator_it_paired_with`, `test_plain_http_gets_no_answer`] | Handled |
| **Stealing a device's key from the air** | The key is sent once, at pairing, inside TLS to the certificate you checked, and never again. Each request carries an HMAC of its method, path, time, nonce and body, made with the key (D35). [`test_requests_without_a_valid_signature_get_401`] | Handled |
| **Recording a request and sending it again** | A request more than 60 s off the coordinator's clock is refused, and a nonce is only accepted once. Changing any part of a recorded request breaks its signature. [`test_a_recorded_request_cannot_be_sent_again`, `test_nonces_and_times_stop_replays`] | Handled |
| **A fake coordinator** (announced with mDNS, or at a spoofed address) | Every reply is signed with the device's key and bound to the request, so a fake can't hand a paired worker a job or change a real reply. mDNS only gives an address, and addresses outside private ranges are ignored. Its certificate wouldn't match either, so a paired worker doesn't even send it a request. Before pairing, the worker shows the certificate's fingerprint so you can compare it with the screen that shows the code. [`test_a_worker_refuses_replies_its_coordinator_did_not_sign`, `test_odd_announcements_are_ignored`] | Handled for paired workers; see open risks for first pairing |
| **A worker sending a malicious change** | A change may only touch its job's own files, never `.git`, `.toto`, `.gitattributes` or `.gitmodules` (Day 3). It lands only after its check passes, on a separate branch that is never merged for you. The checks of the finished branch always run on the coordinator, so a test runner that lies about a check can't make a run pass (D38). The report says which device wrote each job. [`test_a_run_finishes_when_a_worker_dies_mid_job` checks the report] | Handled, but a change that passes the tests can still be bad: read the branch before merging, as always |
| **Huge or endless requests** | Bodies are counted as they arrive and refused past 64 KB (4 MB for results), with or without a Content-Length. Workers refuse replies over 64 MB; a project sent for a check is refused over 20 MB packed or 400 MB unpacked. Lists in messages have length limits. [`test_huge_bodies_are_refused_before_anything_reads_them`] | Handled |
| **A project archive that escapes its folder** | Only plain files and folders are accepted; `..`, links and absolute names are refused or kept inside by Python's `data` filter. [`test_a_check_s_project_cannot_reach_outside_its_folder`] | Handled |
| **Reading any file through the model endpoint** | `/models/{name}` only serves a model whose name is a key in the coordinator's `toto.toml`, from the cache folder for that model's sha256. Names with `/`, `..` or encoded versions of them get 404. [`test_the_model_endpoint_only_serves_models_named_in_the_config`] | Handled |
| **Listening on the wrong network** | The coordinator listens on its private home-network address only, never 0.0.0.0 unless you set it, and refuses a public address. A cloned project's `toto.toml` can't set the address. mDNS is announced on that interface only. [`test_the_server_listens_only_on_a_private_address`, `test_a_cloned_project_cannot_choose_where_toto_listens`] | Handled |
| **A removed or unknown device** | Every request is checked against the current device list, which is read again when it changes; a removed device gets 401 and its jobs go back on the board. [`test_a_removed_device_is_shut_out`] | Handled |
| **Running jobs from the network on a worker** | A worker writes code with its own model (text in, text out). It only runs checks if it has a sandbox: Docker, or `sandbox = "local"` that the device's owner set themselves. | Handled |
| **Telemetry from the web framework** | FastAPI's OpenTelemetry support is switched off in code, whatever the environment says (D40). [`test_fastapi_telemetry_is_off_whatever_the_environment_says`] | Handled |
| **Proxies and redirects** | Workers ignore proxy settings from the environment and don't follow redirects, so they only ever talk to the coordinator's own address. | Handled |

## Open risks

These aren't fixed, and you should know them before you use TOTO on a network you don't control.

1. **First pairing trusts the person comparing fingerprints.** A fake coordinator could answer a new worker first. Its fingerprint would be different, because it can't have the real one's private key, but nothing except you compares them. So check that the fingerprint on the worker matches the coordinator's screen before you type the code. If you type it anyway, the fake gets the code and could pair with the real coordinator itself.
2. **A paired device is trusted to write code.** It can't touch other files or skip the checks, but a change that passes the tests can still do something you don't want. Pair only devices you own or trust, and read the branch before you merge it.
3. **No limit on how many requests a paired device makes.** A paired device could keep the coordinator busy. On a home network this is a nuisance at worst; unpair it.
4. **Ollama is a separate program with its own internet use.** It looks for updates and model suggestions at ollama.com. TOTO sends it prompts only on this computer, uses only local models and refuses Ollama's cloud models. To turn off Ollama's cloud features, set `OLLAMA_NO_CLOUD=1` where Ollama starts.
