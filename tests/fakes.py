"""Shared in-memory fakes."""

from __future__ import annotations

import json


class FakeStateGateway:
    """Serves Terraform state JSON and records reads."""

    def __init__(self, outputs: dict[str, dict] | None = None) -> None:
        self.state = json.dumps({"outputs": outputs or {}}).encode()
        self.calls: list[tuple[str, str, str | None, str | None]] = []

    def read(self, bucket, key, profile, region) -> bytes:
        self.calls.append((bucket, key, profile, region))
        return self.state
