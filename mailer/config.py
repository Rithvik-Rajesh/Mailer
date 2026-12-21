"""Loads config.yaml into typed settings."""
from __future__ import annotations

import os
from datetime import time
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Sender(BaseModel):
    name: str
    email: str
    reply_to: str | None = None


class SendWindow(BaseModel):
    enabled: bool = True
    start: time = time(9, 0)
    end: time = time(19, 0)
    weekdays_only: bool = True


class Throttle(BaseModel):
    daily_cap: int = Field(50, ge=1)
    min_gap_seconds: int = Field(60, ge=0)
    max_gap_seconds: int = Field(180, ge=0)
    send_window: SendWindow = SendWindow()

    @model_validator(mode="after")
    def _gap_order(self) -> "Throttle":
        if self.max_gap_seconds < self.min_gap_seconds:
            raise ValueError("throttle.max_gap_seconds must be >= min_gap_seconds")
        return self


class Dashboard(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765


class Settings(BaseModel):
    sender: Sender
    profile: dict[str, str | None] = {}
    templates_dir: Path = Path("templates")
    default_template: str = "cold_outreach"
    attachments: dict[str, Path] = {}
    transport: Literal["gmail", "dry_run"] = "gmail"
    throttle: Throttle = Throttle()
    dashboard: Dashboard = Dashboard()
    data_dir: Path = Path("data")

    # Folder the config file lives in; relative paths resolve against it.
    base_dir: Path = PROJECT_ROOT
    config_path: Path | None = None

    def resolve(self, p: Path) -> Path:
        return p if p.is_absolute() else (self.base_dir / p).resolve()

    @property
    def templates_path(self) -> Path:
        return self.resolve(self.templates_dir)

    @property
    def data_path(self) -> Path:
        path = self.resolve(self.data_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def db_path(self) -> Path:
        return self.data_path / "mailer.db"

    @property
    def credentials_path(self) -> Path:
        return self.data_path / "credentials.json"

    @property
    def token_path(self) -> Path:
        return self.data_path / "token.json"

    def attachment_path(self, key: str) -> Path:
        if key not in self.attachments:
            raise KeyError(f"attachment '{key}' is not defined under `attachments:` in config.yaml")
        return self.resolve(self.attachments[key])


def find_config() -> Path:
    """MAILER_CONFIG env var, then ./config.yaml, then the project folder."""
    if env := os.environ.get("MAILER_CONFIG"):
        return Path(env).expanduser().resolve()
    for candidate in (Path.cwd() / "config.yaml", PROJECT_ROOT / "config.yaml"):
        if candidate.exists():
            return candidate.resolve()
    raise FileNotFoundError(
        "config.yaml not found. Copy config.example.yaml to config.yaml and fill it in, "
        "or set MAILER_CONFIG to its path."
    )


def load_settings(path: Path | None = None) -> Settings:
    path = path or find_config()
    data = yaml.safe_load(path.read_text()) or {}
    return Settings(**data, base_dir=path.parent, config_path=path)
