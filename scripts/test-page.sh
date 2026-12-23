#!/bin/sh
# Runs the web page's tests in a container that has a browser, against the database of
# docker-compose. For machines where Playwright cannot run directly.
set -eu
cd "$(dirname "$0")/.."
version=$(sed -n '/^name = "playwright"$/{n;s/version = "\(.*\)"/\1/p}' backend/uv.lock)
exec docker run --rm --network host --ipc host --user "$(id -u):$(id -g)" \
    -e HOME=/tmp -e UV_CACHE_DIR=/uv-cache -e UV_PROJECT_ENVIRONMENT=/venv/page \
    -e PYTHONDONTWRITEBYTECODE=1 -e AGENT_TEST_DATABASE=agent_page_test \
    -v "$PWD:/repo:ro" -v "$(command -v uv):/usr/local/bin/uv:ro" \
    -v "$(uv cache dir):/uv-cache" -v "${PAGE_VENV:-/tmp/personal-agent-page-venv}:/venv" \
    -w /repo/backend "mcr.microsoft.com/playwright/python:v${version}-noble" \
    uv run --frozen --group browser pytest -q -p no:cacheprovider tests/test_page.py "$@"
