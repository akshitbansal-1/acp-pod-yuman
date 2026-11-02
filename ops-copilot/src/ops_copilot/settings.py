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
    llm_mode: str = "fake"          # anthropic | fake | off
    llm_model: str = "claude-sonnet-5-5"
    llm_effort: str = "medium"
    llm_max_runs_per_day: int = 10

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ
        return cls(
            config_dir=e.get("OPS_CONFIG_DIR", "./config"),
            db_path=e.get("OPS_DB_PATH", "/data/ops.db"),
            local=e.get("OPS_LOCAL") == "1",
            dev=e.get("OPS_DEV") == "1",
            tick_s=int(e.get("OPS_TICK_S", "300")),
            llm_mode=e.get("OPS_LLM_MODE", "fake"),
            llm_model=e.get("OPS_LLM_MODEL", "claude-sonnet-5-5"),
            llm_effort=e.get("OPS_LLM_EFFORT", "medium"),
            llm_max_runs_per_day=int(e.get("OPS_LLM_MAX_RUNS_PER_DAY", "10")),
        )
