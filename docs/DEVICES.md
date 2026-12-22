# Adding devices

TOTO can share a run's jobs with other devices on your Wi-Fi: an old laptop, a friend's PC, a phone. One computer is the **coordinator** (your strongest one: it plans, keeps the branch and checks everything at the end). Every other device is a **worker**: it writes code with its own model, runs checks in its own sandbox, or both.

Nothing here goes through the internet. Devices talk to each other on your local network only, and every request is signed (see [SECURITY.md](SECURITY.md)).

## Before you start

- **Same main Wi-Fi.** All devices must be on the same network, and it must be your main one, **not a guest network**: guest networks usually stop devices from seeing each other.
- **A network you're allowed to use for this.** Traffic between your devices is encrypted, so others on the same Wi-Fi can't read it. Your home Wi-Fi is still the best place: many public and college networks stop devices from seeing each other.
- **The coordinator** has TOTO set up already (`uv sync`, a model in `toto.toml`, `toto sandbox build`).

## 1. Let workers reach the coordinator (Windows)

Windows blocks incoming connections unless you allow them. Do this once, on the coordinator, in **PowerShell as administrator**.

Check that Windows treats your Wi-Fi as a private network (it should say `Private`):

```powershell
Get-NetConnectionProfile
```

If it says `Public`, and this is your home Wi-Fi, make it private (use the `InterfaceAlias` the command above showed, usually `Wi-Fi`):

```powershell
Set-NetConnectionProfile -InterfaceAlias "Wi-Fi" -NetworkCategory Private
```

Allow TOTO's port, on private networks only:

```powershell
New-NetFirewallRule -DisplayName "TOTO coordinator" -Direction Inbound -Protocol TCP -LocalPort 47821 -Profile Private -Action Allow
```

So workers can find the coordinator by themselves (mDNS), also allow:

```powershell
New-NetFirewallRule -DisplayName "TOTO discovery" -Direction Inbound -Protocol UDP -LocalPort 5353 -Profile Private -Action Allow
```

If Windows later asks whether Python may communicate on networks, tick **Private** only.

On macOS, allow incoming connections for Python if the firewall asks. On Linux with `ufw`: `sudo ufw allow from 192.168.0.0/16 to any port 47821 proto tcp` (use your network's range).

## 2. Start the coordinator

```powershell
uv run toto serve
```

It prints its address and a pairing code:

```
TOTO coordinator 'omen' is listening at https://192.168.1.5:47821
Its fingerprint: 3F2A 91C0 77DE 1B04 A6E9
Pairing code: 482913   (works once, for 5 minutes)
```

Each code works for one device, for 5 minutes, and stops after 5 wrong tries. Press Enter for a new one.

## 3. Add a laptop (Windows, macOS or Linux)

On the laptop, install [git](https://git-scm.com) and [uv](https://docs.astral.sh/uv/), then:

```powershell
git clone https://github.com/krishgupta69/toto-coder.git
cd toto-coder
uv sync
```

Give it a model. Either:

- **Its own:** install [Ollama](https://ollama.com), copy `toto.example.toml` to `toto.toml` and set `[models.worker]` to a model that fits (`uv run toto scan` suggests a size; `granite4.2:3b` suits an 8 GB laptop). Then `uv run toto models pull worker`.
- **The coordinator's:** install Ollama and leave `toto.toml` out. The worker asks the coordinator which model to use. A GGUF file comes from the coordinator over the Wi-Fi; an Ollama model is pulled by the laptop's own Ollama. Pick one of the coordinator's models with `--model worker`.

If it should also run checks, install Docker and run `uv run toto sandbox build`. Without Docker it only writes code.

Then start the worker:

```powershell
uv run toto worker
```

It finds the coordinator on the Wi-Fi, shows its fingerprint, and asks for the code. **Check that the fingerprint is the same as on the coordinator's screen**, then type the code. The fingerprint proves it's really your computer that answered. It pairs once; next time `toto worker` just starts working. If it can't find the coordinator, give the address: `uv run toto worker --coordinator 192.168.1.5:47821`.

## 4. Add an Android phone (Termux)

This hasn't been tried yet on a real phone. Expect it to be slow: a phone runs a small model on its CPU.

1. Install **Termux from F-Droid** (the Play Store version is outdated).
2. In Termux:

   ```bash
   pkg update && pkg upgrade
   pkg install git python ollama
   termux-wake-lock          # stops Android from killing it when the screen is off
   ```

3. Python packages. pydantic's core is written in Rust and there are no ready-made Android builds on PyPI, so pick one:
   - **Build it on the phone:** `pkg install rust binutils-is-llvm`, then install as below. It takes a long time and can run out of memory on small phones.
   - **Use prebuilt wheels** from the Termux User Repository's package index (a third party, not PyPI; decide whether you trust it): add `--extra-index-url https://termux-user-repository.github.io/pypi/` to the `pip install` below.

   ```bash
   git clone https://github.com/krishgupta69/toto-coder.git
   cd toto-coder
   python -m venv .venv && . .venv/bin/activate
   pip install -e .
   ```

4. Start Ollama in a second Termux session (swipe from the left, New session): `ollama serve`.
5. Back in the first session, use a small model: `ollama pull granite4.2:3b` (or smaller), copy `toto.example.toml` to `toto.toml` and set `[models.worker]` to it.
6. Start the worker. Phones often can't hear mDNS, so give the address:

   ```bash
   toto worker --coordinator 192.168.1.5:47821 --roles coder --name phone
   ```

A phone has no Docker, so it writes code only.

## 5. Use them

Stop `toto serve` with Ctrl+C (a run starts its own coordinator on the same port), then:

```powershell
uv run toto run "add a signup page" --repo ./some-project --devices
```

Running workers notice the new coordinator within about 10 seconds and join in. This computer takes jobs too. If a device disappears mid-job (closed lid, out of Wi-Fi), its job goes to another device after 30 seconds without a heartbeat.

The benchmark can use them the same way: `uv run toto bench --devices`.

## 6. See and remove devices

```powershell
uv run toto devices
```

```
Device         Status   Roles               Model          Job            Last heartbeat  Address
this computer  working  coder, test-runner  qwen3.5:9b     t1 (try 1)
old-laptop     working  coder               granite4.2:3b  t2 (try 1)     3 s ago         192.168.1.23
```

To unpair a device (it can't connect again without a new code):

```powershell
uv run toto devices remove old-laptop
```

## Trying it without a second device

A Docker container can act as a second computer: it has its own address and can be cut off mid-job. On Windows with Docker Desktop, containers reach the host's own services at `host.docker.internal`. Set the coordinator to listen on 127.0.0.1 for this test, so no firewall rule is needed:

```powershell
git archive --format=tar HEAD | docker build -t toto-worker -f benchmarks/docker-worker.Dockerfile -
$env:TOTO_NETWORK = '{"host": "127.0.0.1"}'
uv run toto serve
```

In a second terminal, with the code from the first:

```powershell
docker run --rm --name toto-box -e TOTO_BASE_URL=http://host.docker.internal:11434 toto-worker worker --coordinator https://host.docker.internal:47821 --name docker-box --code 123456
```

The container uses the computer's own Ollama, so it's a test of the protocol, not of speed. Stop `toto serve`, start a run with `--devices` (with the same `TOTO_NETWORK`), and `docker kill toto-box` mid-job to see the run finish anyway.

## When something doesn't work

| Problem | Try |
|---|---|
| `No coordinator found on this Wi-Fi` | Give the address with `--coordinator`. Check both devices are on the same, main Wi-Fi, and the UDP 5353 rule above. |
| The worker keeps saying it can't reach the coordinator | Is `toto serve` or a run with `--devices` running? Is the firewall rule there, and is the network Private? Can the worker open `https://IP:47821/devices` in a browser (it warns about the certificate, which is expected, then says the request isn't signed)? |
| `Can't listen on ...` | `toto serve` is already running, or another program uses port 47821. Stop it, or set `[network] port`. |
| `This device's clock is ... off` | Set both devices' clocks to update automatically. |
| `another computer answered` | The address belongs to a different computer now, or the coordinator was set up again. If it was set up again, delete `pairing.json` in the worker's TOTO settings folder (`worker` inside it) and pair again. |
| `The coordinator refused this device` | It was removed. Run `toto worker` again and pair with a new code. |
| `isn't on a private network` | Your computer's address isn't a home-network address. If you're sure, set `[network] host` in your own `toto.toml`. |
