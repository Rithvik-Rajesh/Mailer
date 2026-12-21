import shutil
from pathlib import Path

import pytest

from mailer.config import Settings, load_settings
from mailer.service import Mailer
from mailer.transport import DryRunTransport

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def settings(tmp_path) -> Settings:
    shutil.copytree(ROOT / "templates", tmp_path / "templates")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "resume.pdf").write_bytes(b"%PDF-1.4 fake resume")
    cfg = tmp_path / "config.yaml"
    cfg.write_text((ROOT / "config.example.yaml").read_text().replace("transport: gmail", "transport: dry_run"))
    return load_settings(cfg)


@pytest.fixture
def mailer(settings) -> Mailer:
    return Mailer(settings, transport=DryRunTransport(settings.data_path / "outbox"))
