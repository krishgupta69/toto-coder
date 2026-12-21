# A TOTO worker in a container: a stand-in "second computer" for trying devices on one machine.
# Build it from the committed files only, so nothing local (models, .toto, keys) goes in:
#   git archive --format=tar HEAD | docker build -t toto-worker -f benchmarks/docker-worker.Dockerfile -
# How to use it: docs/DEVICES.md, "Trying it without a second device".
FROM python:3.12-slim
COPY . /src
RUN pip install --no-cache-dir /src && useradd --create-home toto
USER toto
WORKDIR /home/toto
# As the container's first process, Python ignores SIGTERM, so stop it like Ctrl+C instead.
STOPSIGNAL SIGINT
ENTRYPOINT ["toto"]
