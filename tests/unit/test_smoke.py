"""Smoke tests for package import, settings defaults, and CLI."""

from typer.testing import CliRunner

import herbrx
from herbrx.cli import app
from herbrx.common.settings import Settings

runner = CliRunner()


def test_package_imports() -> None:
    assert herbrx.__version__


def test_settings_load_with_defaults() -> None:
    settings = Settings(_env_file=None)
    assert settings.EMBEDDING_MODEL == "BAAI/bge-m3"
    assert settings.RERANKER_MODEL == "BAAI/bge-reranker-v2-m3"
    assert settings.NEO4J_URI.startswith("bolt://")
    assert settings.QDRANT_URL.startswith("http")


def test_cli_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert "herbrx" in result.stdout
