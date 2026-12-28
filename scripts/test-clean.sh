#!/bin/bash
# The backend tests as GitHub runs them: only what git knows, without .env, model or data of this
# folder. To be run before a push. Changes that are not committed count, new files after `git add`.
#
#   scripts/test-clean.sh            all but the page tests, which are for scripts/test-page.sh
#   scripts/test-clean.sh -k notes   what follows goes to pytest
set -euo pipefail
cd "$(dirname "$0")/.."
clean=$(mktemp -d)
trap 'rm -rf "$clean"' EXIT
git ls-files -z | tar -c --null -T - | tar -x -C "$clean"
cd backend
AGENT_TEST_DATABASE_URL=$(uv run python -c '
from sqlalchemy.engine import make_url
from app.core.config import get_settings
url = make_url(get_settings().database_url).set(database="agent_clean_test")
print(url.render_as_string(False))')
export AGENT_TEST_DATABASE_URL
export UV_PROJECT_ENVIRONMENT=$PWD/.venv PYTHONDONTWRITEBYTECODE=1
cd "$clean/backend"
uv run --no-sync pytest -q -p no:cacheprovider "$@"
