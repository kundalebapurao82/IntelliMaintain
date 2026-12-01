"""Central configuration.

All settings can be overridden with environment variables or a `.env` file placed in
the `backend/` directory. See `backend/.env.example` for the documented list.
"""
from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(BACKEND_DIR / ".env"), env_file_encoding="utf-8", extra="ignore"
    )

    # ------------------------------------------------------------------ general
    app_name: str = "IntelliMaintain"
    environment: str = "development"
    plant_name: str = "Demo Plant - Ichalkaranji Textile Unit"
    log_level: str = "INFO"

    # ------------------------------------------------------------------ paths
    data_dir: Path = BACKEND_DIR / "data"
    models_dir: Path = BACKEND_DIR / "models"
    certs_dir: Path = BACKEND_DIR / "certs"
    knowledge_base_dir: Path = BACKEND_DIR / "knowledge_base"
    frontend_dist_dir: Path = PROJECT_DIR / "frontend" / "dist"

    # ------------------------------------------------------------------ database
    # SQLite by default. For production use PostgreSQL / TimescaleDB, e.g.
    # postgresql+psycopg://intellimaintain:secret@localhost:5432/intellimaintain
    database_url: str = ""

    # ------------------------------------------------------------------ API / auth
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    jwt_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(48))
    jwt_expire_minutes: int = 60 * 12
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # ------------------------------------------------------------------ MQTT
    mqtt_host: str = "127.0.0.1"
    mqtt_tls_port: int = 8883
    mqtt_plain_port: int = 1883
    mqtt_use_tls: bool = True
    # Plain-text listener is disabled by default. Enable ONLY for first hardware bring-up
    # on an isolated network; the IDS still authenticates every client.
    broker_allow_plaintext: bool = False
    broker_bind: str = "0.0.0.0"
    broker_max_connections_per_ip_per_min: int = 30
    mqtt_topic_root: str = "intellimaintain/v1"
    backend_mqtt_user: str = "svc-backend"
    backend_mqtt_password: str = "change-me-backend"
    simulator_mqtt_user: str = "svc-simulator"
    simulator_mqtt_password: str = "change-me-simulator"
    # enable when running Eclipse Mosquitto with mosquitto-go-auth (deploy/docker-compose.yml)
    broker_auth_webhook: bool = False

    # ------------------------------------------------------------------ IDS
    ids_enabled: bool = True
    ids_max_msgs_per_sec: float = 3.0
    ids_max_payload_bytes: int = 4096
    ids_max_clock_skew_s: int = 300
    ids_auto_block: bool = True
    ids_auto_block_threshold: int = 5          # high/critical events ...
    ids_auto_block_window_s: int = 120         # ... within this window blocks the device
    ids_ml_enabled: bool = True

    # ------------------------------------------------------------------ ML / monitoring
    feature_window: int = 30                   # readings per inference window
    inference_every_n: int = 5                 # run prediction every N readings
    prediction_backend: str = "sklearn"        # sklearn | dl | ensemble
    failure_horizon_hours: int = 168           # "failure within 7 days"
    rul_cap_hours: int = 1000
    device_offline_after_s: int = 60
    reading_retention_days: int = 30

    # ------------------------------------------------------------------ GenAI agent
    # llm_provider: auto | anthropic | groq | openai | ollama | google | offline
    llm_provider: str = "auto"
    llm_model: str = ""                        # blank = provider default
    llm_max_tokens: int = 16000
    anthropic_server_fallbacks: bool = True    # server-side fallback on refusals (Claude Opus 5)
    ollama_base_url: str = "http://localhost:11434"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    rag_top_k: int = 5
    agent_auto_incident_reports: bool = True

    # ------------------------------------------------------------------ notifications
    notify_email_enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    notify_email_to: str = ""                  # comma separated
    notify_telegram_enabled: bool = False
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    notify_webhook_url: str = ""               # e.g. CMMS / ERP / Slack incoming webhook
    notify_min_severity: str = "critical"      # for external channels

    # ------------------------------------------------------------------ simulator
    sim_publish_interval_s: float = 2.0
    sim_time_scale: float = 900.0              # simulated seconds per real second
    sim_seed_history_hours: int = 6

    # ------------------------------------------------------------------ derived
    @property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(self.data_dir / 'intellimaintain.db').as_posix()}"

    @property
    def ca_cert(self) -> Path:
        return self.certs_dir / "ca.crt"

    @property
    def server_cert(self) -> Path:
        return self.certs_dir / "server.crt"

    @property
    def server_key(self) -> Path:
        return self.certs_dir / "server.key"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    for d in (s.data_dir, s.models_dir, s.certs_dir):
        d.mkdir(parents=True, exist_ok=True)
    return s
