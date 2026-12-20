"""Runtime configuration from environment variables and an optional local .env file."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
AI_KEY_VARIABLES = {"claude": "ANTHROPIC_API_KEY", "groq": "GROQ_API_KEY"}


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Read KEY=VALUE lines into the environment without overriding real variables."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Settings:
    online: bool
    public_origin: str | None
    database_url: str | None
    data_dir: Path
    admin_email: str | None
    admin_password: str | None
    ai_provider: str
    ai_api_key: str
    ai_model: str

    @property
    def public_host(self) -> str | None:
        return urlsplit(self.public_origin).netloc if self.public_origin else None

    @property
    def cookie_secure(self) -> bool:
        return self.online

    @classmethod
    def from_environment(cls, data_dir: Path | None = None) -> "Settings":
        env = os.environ.get
        online = env("APP_ENV", "").strip().lower() == "production" or env("VERCEL") == "1"
        origin = env("PUBLIC_ORIGIN", "").strip().strip("'\"").strip().rstrip("/") or None
        if online and not origin and env("VERCEL_PROJECT_PRODUCTION_URL"):
            # Vercel provides the production domain (without https://) to every deployment.
            origin = env("VERCEL_PROJECT_PRODUCTION_URL", "").strip().rstrip("/") or None
        if origin and "://" not in origin:
            origin = f"https://{origin}"
        database_url = env("DATABASE_URL", "").strip() or None
        if database_url and not database_url.startswith(("postgres://", "postgresql://")):
            raise RuntimeError("DATABASE_URL must be a PostgreSQL connection string.")
        if online:
            parsed = urlsplit(origin or "")
            if (parsed.scheme != "https" or not parsed.hostname or parsed.path or parsed.query
                    or parsed.fragment or parsed.username):
                raise RuntimeError("Set PUBLIC_ORIGIN to the exact HTTPS site origin, for example https://your-app.vercel.app "
                                   "(no path, no trailing text), then redeploy.")
            if not database_url:
                raise RuntimeError("Production requires DATABASE_URL for persistent PostgreSQL storage.")

        admin_email = env("ADMIN_EMAIL", "").strip().lower() or None
        admin_password = env("ADMIN_PASSWORD", "") or None
        if admin_email and admin_password and len(admin_password) < 12:
            raise RuntimeError("ADMIN_PASSWORD must be at least 12 characters.")

        provider = env("AI_PROVIDER", "offline").strip().lower() or "offline"
        if provider in {"offline", "mock", "none"}:
            provider = "mock"
        if provider not in {"mock", "claude", "groq"}:
            raise RuntimeError("AI_PROVIDER must be offline, claude, or groq.")
        api_key = env(AI_KEY_VARIABLES[provider], "").strip() if provider != "mock" else ""

        directory = data_dir or Path(env("DATA_DIR") or env("AEGIS_WEB_DATA_DIR") or ROOT / ".runtime")
        return cls(online, origin, database_url, Path(directory), admin_email, admin_password,
                   provider, api_key, env("AI_MODEL", "").strip())
