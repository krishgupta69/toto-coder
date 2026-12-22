# A TOTO worker on Android's userland, for trying a "phone" that runs its own small model without
# having one. Termux's official image has the same packages, Python and C library as Termux on a
# real phone, but it runs on this computer's processor and Linux kernel. So it shows that TOTO
# installs and works on Android, not how fast a phone is or whether Android stops it in the
# background.
#
# Build it from the committed files only, so nothing local (models, .toto, keys) goes in:
#   git archive --format=tar HEAD | docker build -t toto-android -f benchmarks/android-worker.Dockerfile -
# How to use it: docs/DEVICES.md, "Trying an Android worker without a phone".
ARG TERMUX=termux/termux-docker:x86_64@sha256:828fff1205f91d55b54ff9c6dd9e4db144dda318ef27220ced85f7d6d7edb848

FROM ${TERMUX} AS build
# The image's own entrypoint switches from root to Termux's user, as in the app.
SHELL ["/entrypoint.sh", "bash", "-c"]
RUN apt-get update && apt-get -y -o Dpkg::Options::=--force-confnew upgrade \
    && apt-get install -y git ollama python python-pip python-rpds-py maturin rust && mkdir ~/toto-coder
WORKDIR /data/data/com.termux/files/home/toto-coder
COPY --chown=1000:1000 . .
# The same script as on a phone. Three jobs keep the build from filling this computer's memory.
RUN CARGO_BUILD_JOBS=3 bash scripts/termux-setup.sh

# Without the 700 MB of build tools.
FROM ${TERMUX}
SHELL ["/entrypoint.sh", "bash", "-c"]
RUN apt-get update && apt-get -y -o Dpkg::Options::=--force-confnew upgrade \
    && apt-get install -y ollama python python-rpds-py && mkdir -p ~/.ollama/models
COPY --from=build --chown=1000:1000 /data/data/com.termux/files/home/toto-coder /data/data/com.termux/files/home/toto-coder
WORKDIR /data/data/com.termux/files/home/toto-coder
COPY --chown=1000:1000 <<'TOML' toto.toml
[models.worker]
backend = "ollama"
model = "granite4.2:3b"
context = 8192
TOML
COPY --chown=1000:1000 <<'SH' start.sh
# The model server and the worker, like the two Termux sessions on a phone.
# Without OLLAMA_NO_CLOUD, Ollama also contacts ollama.com by itself. A phone has its own list of
# certificate authorities, which Ollama needs for downloads; this image only has Termux's.
export OLLAMA_NO_CLOUD=1 SSL_CERT_FILE="$PREFIX/etc/tls/cert.pem"
ollama serve >ollama.log 2>&1 &
until ollama list >/dev/null 2>&1; do sleep 1; done
ollama show granite4.2:3b >/dev/null 2>&1 || ollama pull granite4.2:3b
. .venv/bin/activate
exec toto "$@"
SH
STOPSIGNAL SIGINT
ENTRYPOINT ["/entrypoint.sh", "bash", "start.sh"]
