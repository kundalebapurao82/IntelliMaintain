"""Test configuration: isolated database, data and model directories."""
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

_tmp = Path(tempfile.mkdtemp(prefix="intellimaintain-test-"))
os.environ.update({
    "DATABASE_URL": f"sqlite:///{(_tmp / 'test.db').as_posix()}",
    "DATA_DIR": str(_tmp / "data"),
    "JWT_SECRET": "test-secret",
    "BACKEND_MQTT_PASSWORD": "backend-test-pw",
    "SIMULATOR_MQTT_PASSWORD": "sim-test-pw",
    "LLM_PROVIDER": "offline",
    "AGENT_AUTO_INCIDENT_REPORTS": "false",
    "MQTT_HOST": "127.0.0.1",
    "MQTT_TLS_PORT": "18883",
    "MQTT_PLAIN_PORT": "11883",
    "MQTT_USE_TLS": "false",
    "LOG_LEVEL": "WARNING",
})
# keep using the trained models from backend/models if they exist
os.environ.setdefault("MODELS_DIR", str(BACKEND / "models"))
