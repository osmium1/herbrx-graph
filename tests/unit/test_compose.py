"""docker-compose.yml sanity checks."""

from __future__ import annotations

from pathlib import Path

import yaml


def test_qdrant_healthcheck_uses_only_tools_in_the_image() -> None:
    compose = yaml.safe_load(Path("docker-compose.yml").read_text(encoding="utf-8"))
    test = compose["services"]["qdrant"]["healthcheck"]["test"]
    joined = " ".join(test)
    assert "curl" not in joined and "wget" not in joined  # not present in qdrant/qdrant
    assert "/dev/tcp/127.0.0.1/6333" in joined and "/readyz" in joined
