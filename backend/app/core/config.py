"""Settings, read from the environment (AGENT_...) or a .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AGENT_", env_file=ENV_FILE, extra="ignore")

    database_url: str

    # Any service that speaks the OpenAI chat-completions protocol.
    llm_base_url: str = "https://api.deepseek.com"
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "deepseek-v4.1-flash"
    llm_reasoning_effort: Literal["low", "high", "max"] | None = "low"
    llm_max_tokens: int = Field(default=8192, ge=256, le=32768)

    search_url: str = "https://api.deepseek.com/v1/tools/search"
    # Without a key the assistant has no web search and says so.
    search_api_key: SecretStr = SecretStr("")

    # The folder of the small model that finds notes by what they mean (scripts/get-meanings.sh).
    # Without it they are found by the words they share.
    meanings: Path | None = None

    # Where new versions of the Android app are put for the phones to find. See android/.
    phone_releases: Path | None = None

    # Names this server answers to. Anything else is refused, so that a web page elsewhere
    # cannot reach a server on the user's own machine under a name of its choosing.
    allowed_hosts: list[str] = ["localhost", "127.0.0.1"]
    # Turn on when the page is served over HTTPS.
    cookie_secure: bool = False
    # Whether anyone who can open the page may make an account. By default only while that takes
    # access to this machine: one with a name of its own is within reach of strangers.
    sign_up: bool | None = None

    @property
    def sign_up_open(self) -> bool:
        if self.sign_up is not None:
            return self.sign_up
        return not self.cookie_secure and set(self.allowed_hosts) <= {"localhost", "127.0.0.1"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
