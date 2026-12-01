"""Consistent, readable logging for every IntelliMaintain process."""
from __future__ import annotations

import logging
import sys

_CONFIGURED = False


def setup_logging(service: str, level: str = "INFO") -> logging.Logger:
    global _CONFIGURED
    if not _CONFIGURED:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)-7s [%(name)s] %(message)s", "%H:%M:%S")
        )
        root = logging.getLogger()
        root.handlers[:] = [handler]
        root.setLevel(level.upper())
        for noisy in ("httpx", "httpcore", "chromadb", "sentence_transformers", "urllib3",
                      "uvicorn.access", "watchfiles", "multipart"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
        _CONFIGURED = True
    return logging.getLogger(service)
