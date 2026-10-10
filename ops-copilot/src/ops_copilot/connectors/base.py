from typing import Protocol


class Connector(Protocol):
    async def healthcheck(self) -> tuple[bool, str]: ...
