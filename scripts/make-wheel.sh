#!/usr/bin/env bash
# scripts/make-wheel.sh
#
# Rebuild the overseer wheel and copy it into cub/dist/ (the bundled wheel
# that ships with the plugin for offline, non-technical-user installs).
#
# Run this whenever overseer source changes and you want to cut a new release:
#
#   ./scripts/make-wheel.sh
#
# The resulting cub/dist/overseer-*.whl must be committed so it ships with
# the plugin and /cub-setup can install it offline (no git, no PyPI).
#
# Prerequisites: Python 3.11+ on PATH (or active virtualenv).
#   Works both locally (with a .venv) and in CI (no .venv, python3 on PATH).

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# Resolve the Python interpreter:
#   1. .venv/bin/python   -- local dev virtualenv
#   2. $VIRTUAL_ENV/bin/python -- any active virtualenv (CI, tox, etc.)
#   3. python3            -- system Python on PATH (typical CI)
#   4. python             -- last-resort fallback
if [[ -x ".venv/bin/python" ]]; then
    PYTHON=".venv/bin/python"
elif [[ -n "${VIRTUAL_ENV:-}" && -x "${VIRTUAL_ENV}/bin/python" ]]; then
    PYTHON="${VIRTUAL_ENV}/bin/python"
elif command -v python3 &>/dev/null; then
    PYTHON="python3"
elif command -v python &>/dev/null; then
    PYTHON="python"
else
    echo "ERROR: no Python interpreter found (tried .venv, \$VIRTUAL_ENV, python3, python)" >&2
    exit 1
fi

echo "==> Using Python: $PYTHON ($(${PYTHON} --version))"

echo "==> Installing build (idempotent)..."
"$PYTHON" -m pip install build --quiet

echo "==> Building wheel..."
"$PYTHON" -m build --wheel

WHEEL=$(ls dist/overseer-*.whl | sort -V | tail -1)
if [[ -z "$WHEEL" ]]; then
    echo "ERROR: wheel not found in dist/" >&2
    exit 1
fi

echo "==> Copying $WHEEL to cub/dist/ ..."
mkdir -p cub/dist
cp "$WHEEL" cub/dist/

echo ""
echo "Done. Bundled wheel:"
ls -lh cub/dist/overseer-*.whl
echo ""
echo "Next steps:"
echo "  1. Verify the wheel: python3 -c \"import zipfile; z=zipfile.ZipFile('cub/dist/overseer-0.1.0-py3-none-any.whl'); print(z.namelist()[:5])\""
echo "  2. Commit cub/dist/overseer-*.whl so it ships with the plugin."
