import os
import socket
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    config_dir: str
    database_url: str
    local: bool
    dev: bool
    tick_s: int
    worker_id: str = field(default_factory=socket.gethostname)
    lease_s: int = 180
    runner_concurrency: int = 4
    kafka_bootstrap: str = "redpanda.ops:9092"
    llm_mode: str = "fake"          # anthropic | fake | off
    llm_model: str = "claude-sonnet-5-5"
    llm_effort: str = "medium"
    llm_max_runs_per_day: int = 10

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ
        return cls(
            config_dir=e.get("OPS_CONFIG_DIR", "./config"),
            database_url=e["OPS_DATABASE_URL"],
            local=e.get("OPS_LOCAL") == "1",
            dev=e.get("OPS_DEV") == "1",
            tick_s=int(e.get("OPS_TICK_S", "300")),
            worker_id=e.get("OPS_WORKER_ID", socket.gethostname()),
            lease_s=int(e.get("OPS_LEASE_S", "180")),
            runner_concurrency=int(e.get("OPS_RUNNER_CONCURRENCY", "4")),
            kafka_bootstrap=e.get("OPS_KAFKA_BOOTSTRAP", "redpanda.ops:9092"),
            llm_mode=e.get("OPS_LLM_MODE", "fake"),
            llm_model=e.get("OPS_LLM_MODEL", "claude-sonnet-5-5"),
            llm_effort=e.get("OPS_LLM_EFFORT", "medium"),
            llm_max_runs_per_day=int(e.get("OPS_LLM_MAX_RUNS_PER_DAY", "10")),
        )
