"""Settings, read once from environment variables. Every one has a safe default for local use."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"  # bind to 0.0.0.0 only behind something that adds TLS and authentication
    port: int = 8000
    data_dir: Path = Path("data")  # the journal and the audit log live here
    api_key: str | None = None  # when set, every request that changes anything must send it as X-API-Key
    cors_origins: tuple[str, ...] = ()
    log_level: str = "INFO"
    log_json: bool = True
    network: str = "india"
    trains: int = 400
    seed: int = 1
    max_trains: int = 1500
    on_time_seconds: int = 600  # a train this late or less counts as on time
    persist: bool = True  # keep a journal so a restart rebuilds the same twin
    rate_limit_per_min: int = 120  # per client, for requests that change anything; 0 turns it off
    model_path: Path = Path("models/surrogate.joblib")

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        return cls(
            host=e("AEGIS_HOST", cls.host),
            port=int(e("AEGIS_PORT", cls.port)),
            data_dir=Path(e("AEGIS_DATA_DIR", str(cls.data_dir))),
            api_key=e("AEGIS_API_KEY") or None,
            cors_origins=tuple(x.strip() for x in e("AEGIS_CORS_ORIGINS", "").split(",") if x.strip()),
            log_level=e("AEGIS_LOG_LEVEL", cls.log_level).upper(),
            log_json=_flag("AEGIS_LOG_JSON", cls.log_json),
            network=e("AEGIS_NETWORK", cls.network),
            trains=int(e("AEGIS_TRAINS", cls.trains)),
            seed=int(e("AEGIS_SEED", cls.seed)),
            max_trains=int(e("AEGIS_MAX_TRAINS", cls.max_trains)),
            on_time_seconds=int(e("AEGIS_ON_TIME_SECONDS", cls.on_time_seconds)),
            persist=_flag("AEGIS_PERSIST", cls.persist),
            rate_limit_per_min=int(e("AEGIS_RATE_LIMIT_PER_MIN", cls.rate_limit_per_min)),
            model_path=Path(e("AEGIS_MODEL_PATH", str(cls.model_path))),
        )
