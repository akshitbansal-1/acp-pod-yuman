# acp-pod-yuman

A local ops-copilot lab for deployment verification, alert triage and read-only investigation.
The v2 design uses capture plugins, Kafka-compatible intake, Postgres jobs and a React dashboard,
running on kind inside Colima.

Start with [CLAUDE.md](CLAUDE.md) and [PROGRESS.md](PROGRESS.md) for setup, safety rules and current
implementation status. The target design and phase acceptance checks live in
[ARCHITECTURE-V2.md](docs/ARCHITECTURE-V2.md) and [PLAN-V2.md](docs/PLAN-V2.md).

Use `.env.example` as the configuration template. Actual credentials belong in the ignored
`.env` file or the operating system's Keychain; do not commit them.
