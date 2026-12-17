"""Settings. Read once from v1/.env (wins) and the environment, with safe defaults."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # v1/
FRONTEND_DIR = ROOT / "frontend"


def _load_dotenv(path: Path) -> dict:
    env = {}
    if path.exists():
        # utf-8-sig: Notepad and PowerShell often start the file with a BOM, which would hide the first setting
        for raw in path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def _int(v, default: int, lo: int = 0, hi: int = 10**9) -> int:
    try:
        return max(lo, min(hi, int(str(v).strip())))
    except (TypeError, ValueError):
        return default


def _list(v) -> tuple:
    return tuple(x.strip() for x in str(v or "").split(",") if x.strip())


@dataclass(frozen=True)
class Settings:
    api_key: str = ""
    model: str = "gemini-3.1-flash-lite"
    research_model: str = "gemini-flash-latest"   # web search for certifications and projects (flash-lite does not search)
    thinking: str = "low"
    host: str = "127.0.0.1"
    port: int = 4200
    data_dir: Path = ROOT / "data"
    log_dir: Path = ROOT / "logs"
    turso_url: str = ""
    turso_token: str = ""
    tidb_host: str = ""          # TiDB Cloud (MySQL protocol). When set it wins over Turso and local SQLite.
    tidb_port: int = 4000
    tidb_user: str = ""
    tidb_password: str = ""
    tidb_database: str = "aligned"
    tidb_ca: str = ""            # path to the CA file (isrgrootx1.pem), relative to v1/
    promo_codes: tuple = ()
    paid_promo_codes: tuple = ()
    pro_days: int = 30
    owner_emails: tuple = ()
    contact_email: str = ""
    free_checks_per_account: int = 1
    checks_per_user_day: int = 5
    checks_per_day_total: int = 300
    max_concurrent_checks: int = 3
    retention_days: int = 90
    session_days: int = 7
    signups_per_hour: int = 10
    trust_proxy: bool = False
    allowed_origins: tuple = ()
    usd_inr: float = 88.0
    fake_ai: bool = False        # tests only: answer from tests/fixtures instead of calling Gemini
    warnings: tuple = field(default_factory=tuple)

    @property
    def fallback_models(self) -> list:
        return list(dict.fromkeys([self.model, "gemini-3.1-flash-lite", "gemini-2.5-flash-lite", "gemini-flash-lite-latest"]))


def load(env_file: Path | None = None, overrides: dict | None = None) -> Settings:
    # ALIGNED_ENV_FILE lets tests run a server that never reads your real v1/.env
    file_env = _load_dotenv(env_file or Path(os.environ.get("ALIGNED_ENV_FILE") or ROOT / ".env"))

    def get(name: str, default: str = "") -> str:
        if overrides and name in overrides:
            return str(overrides[name])
        return file_env.get(name) or os.environ.get(name) or default

    data_dir = Path(get("DATA_DIR") or ROOT / "data")
    if not data_dir.is_absolute():
        data_dir = (ROOT / data_dir).resolve()
    turso_url = get("TURSO_DATABASE_URL").strip().rstrip("/")
    if turso_url.lower().startswith("libsql://"):
        turso_url = "https://" + turso_url[9:]
    turso_token = get("TURSO_AUTH_TOKEN").strip()
    tidb_host = get("TIDB_HOST").strip()
    tidb_ca = get("TIDB_CA_PATH").strip()
    if tidb_ca and not Path(tidb_ca).is_absolute():
        tidb_ca = str((ROOT / tidb_ca).resolve())
    promo = tuple(c.upper() for c in _list(get("PROMO_CODES")))
    paid_promo = tuple(c.upper() for c in _list(get("PAID_PROMO_CODES")))
    warnings = []
    if not get("GEMINI_API_KEY") and get("FAKE_AI") != "1":
        warnings.append("GEMINI_API_KEY is not set: checks will fail until you add it to v1/.env")
    if get("FAKE_AI") == "1":
        warnings.append("FAKE_AI=1: checks use the test answer in tests/fixtures, NOT Gemini. Never use this for real users.")
    if turso_url and not turso_token and not turso_url.startswith(("http://127.0.0.1", "http://localhost")):
        warnings.append("TURSO_DATABASE_URL is set without TURSO_AUTH_TOKEN: Turso requests will fail")
    if tidb_host and not (get("TIDB_USER") and get("TIDB_PASSWORD")):
        warnings.append("TIDB_HOST is set without TIDB_USER / TIDB_PASSWORD: database connections will fail")
    if tidb_host and tidb_ca and not Path(tidb_ca).is_file():
        warnings.append(f"TIDB_CA_PATH file not found: {tidb_ca}")
    weak = [c for c in promo if len(c) < 8]
    if weak:
        warnings.append(f"{len(weak)} promo code(s) are shorter than 8 characters and easy to guess")
    return Settings(
        api_key=get("GEMINI_API_KEY"),
        model=get("GEMINI_MODEL", "gemini-3.1-flash-lite"),
        research_model=get("GEMINI_RESEARCH_MODEL", "gemini-flash-latest"),
        thinking=get("GEMINI_THINKING", "low").lower(),
        host=get("HOST", "127.0.0.1"),
        port=_int(get("PORT"), 4200, 1, 65535),
        data_dir=data_dir,
        log_dir=ROOT / "logs",
        turso_url=turso_url,
        turso_token=turso_token,
        tidb_host=tidb_host,
        tidb_port=_int(get("TIDB_PORT"), 4000, 1, 65535),
        tidb_user=get("TIDB_USER").strip(),
        tidb_password=get("TIDB_PASSWORD"),
        tidb_database=get("TIDB_DATABASE", "aligned").strip() or "aligned",
        tidb_ca=tidb_ca,
        promo_codes=promo,
        paid_promo_codes=paid_promo,
        pro_days=_int(get("PRO_DAYS"), 30, 1, 3650),
        owner_emails=tuple(e.lower() for e in _list(get("OWNER_EMAILS"))),
        contact_email=get("CONTACT_EMAIL").strip(),
        free_checks_per_account=_int(get("FREE_CHECKS_PER_ACCOUNT"), 1, 1),
        checks_per_user_day=_int(get("CHECKS_PER_USER_PER_DAY"), 5, 0),
        checks_per_day_total=_int(get("CHECKS_PER_DAY_TOTAL"), 300, 0),
        max_concurrent_checks=_int(get("MAX_CONCURRENT_CHECKS"), 3, 1, 50),
        retention_days=_int(get("RETENTION_DAYS"), 90, 1, 3650),
        session_days=_int(get("SESSION_DAYS"), 7, 1, 90),
        signups_per_hour=_int(get("SIGNUPS_PER_HOUR"), 10, 0),
        trust_proxy=get("TRUST_PROXY") == "1",
        allowed_origins=tuple(o.rstrip("/").lower() for o in _list(get("ALLOWED_ORIGINS"))),
        usd_inr=float(get("USD_INR", "88") or 88),
        fake_ai=get("FAKE_AI") == "1",
        warnings=tuple(warnings),
    )
