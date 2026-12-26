"""Real models, real questions. With EVALS_APP=<dir>, the questions and the judging are these here,
and the product is the `app` in that directory: that is how two versions are asked the same."""

import os
import sys
from pathlib import Path

if _home := os.environ.get("EVALS_APP"):
    sys.path.insert(0, _home)
    from app.core.config import Settings

    # It looks for the settings beside itself, where there are none.
    Settings.model_config["env_file"] = Path(__file__).resolve().parents[2] / ".env"
