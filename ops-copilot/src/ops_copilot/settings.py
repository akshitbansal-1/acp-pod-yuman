import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    config_dir: str
    db_path: str
    local: bool
    dev: bool
    tick_s: int
    workers: int = 4

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ
        return cls(
            config_dir=e.get("OPS_CONFIG_DIR", "./config"),
            db_path=e.get("OPS_DB_PATH", "/data/ops.db"),
            local=e.get("OPS_LOCAL") == "1",
            dev=e.get("OPS_DEV") == "1",
            tick_s=int(e.get("OPS_TICK_S", "300")),
        )
