#!/bin/sh
# Runs the web page's tests in a container that has a browser, against the database of
# docker-compose. For machines where Playwright cannot run directly.
#
#   scripts/test-page.sh -k sheet                     only some of them
#   AGENT_TEST_SLOWER=10 scripts/test-page.sh         as on a machine that is ten times slower
set -eu
cd "$(dirname "$0")/.."
version=$(sed -n '/^name = "playwright"$/{n;s/version = "\(.*\)"/\1/p}' backend/uv.lock)
venv=${PAGE_VENV:-$HOME/.cache/personal-agent-page-venv}
mkdir -p "$venv"  # Docker would make it, but as root.
exec docker run --rm --network host --ipc host --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e UV_CACHE_DIR=/uv-cache -e UV_PROJECT_ENVIRONMENT=/venv/page \
    -e PYTHONDONTWRITEBYTECODE=1 -e AGENT_TEST_DATABASE=agent_page_test \
    -e AGENT_TEST_SLOWER="${AGENT_TEST_SLOWER:-}" \
    -v "$PWD:/repo:ro" -v "$(command -v uv):/usr/local/bin/uv:ro" \
    -v "$(uv cache dir):/uv-cache" -v "$venv:/venv" \
    -w /repo/backend "mcr.microsoft.com/playwright/python:v${version}-noble" \
    uv run --frozen --group browser pytest -q -p no:cacheprovider tests/page "$@"
