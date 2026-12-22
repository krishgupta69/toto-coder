#!/data/data/com.termux/files/usr/bin/bash
# Set up TOTO on an Android phone, in Termux. Run it from the project folder:
#   bash scripts/termux-setup.sh
# It can be run again: finished steps are skipped. docs/DEVICES.md has the whole guide.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "1/4 Installing Termux packages..."
# rpds-py comes from Termux because it's written in Rust, and PyPI has no Android build of it.
apt-get update -qq
apt-get install -y -qq git ollama python python-pip python-rpds-py >/dev/null

echo "2/4 Creating the Python environment..."
[ -d .venv ] || python -m venv --system-site-packages .venv
. .venv/bin/activate

# The versions TOTO is tested with, from uv.lock.
python - <<'PY'
import tomllib
from pathlib import Path

packages = tomllib.loads(Path("uv.lock").read_text(encoding="utf-8"))["package"]
pins = [f"{p['name']}=={p['version']}" for p in packages if "registry" in p.get("source", {})]
Path(".venv/constraints.txt").write_text(
    "\n".join(pin for pin in pins if not pin.startswith("rpds-py==")) + "\n", encoding="utf-8"
)
core = next(p for p in packages if p["name"] == "pydantic-core")
Path(".venv/core.txt").write_text(
    f"{core['version']} {core['sdist']['url']} {core['sdist']['hash'].removeprefix('sha256:')}\n",
    encoding="utf-8",
)
PY
read -r version url sha256 <.venv/core.txt

if [ "$(python -c 'import pydantic_core; print(pydantic_core.__version__)' 2>/dev/null)" = "$version" ]; then
    echo "3/4 pydantic-core $version is already built."
else
    echo "3/4 Building pydantic-core $version. This is the slow step: keep the screen on."
    echo "    (If Termux gets killed, try again with: CARGO_BUILD_JOBS=1 bash scripts/termux-setup.sh)"
    apt-get install -y -qq maturin rust >/dev/null
    rm -rf .venv/core && mkdir .venv/core
    python -c 'import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], sys.argv[2])' \
        "$url" .venv/core.tar.gz
    echo "$sha256  .venv/core.tar.gz" | sha256sum --check --quiet
    tar -xzf .venv/core.tar.gz -C .venv/core --strip-components=1
    (cd .venv/core && ANDROID_API_LEVEL=24 maturin build --release --quiet --interpreter python --out dist)
    pip install --quiet .venv/core/dist/*.whl
    rm -rf .venv/core .venv/core.tar.gz
fi

echo "4/4 Installing TOTO..."
# zeroconf works without its compiled parts, only a little slower.
SKIP_CYTHON=1 pip install --quiet --constraint .venv/constraints.txt --editable .
toto --help >/dev/null
echo "Done. Next: . .venv/bin/activate, then start ollama and toto worker (docs/DEVICES.md)."
