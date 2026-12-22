import os
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

_tmp = Path(tempfile.mkdtemp(prefix="ndr_test_"))
os.environ.update({
    "DATABASE_URL": f"sqlite+aiosqlite:///{(_tmp / 'test.db').as_posix()}",
    "EVAL_HOOKS_ENABLED": "true", "WORKERS_ENABLED": "false", "POLLER_ENABLED": "false",
    "TMS_API_KEY": "test-key", "TMS_BASE_URL": "http://fake-tms",
    "NVDIA_API": "", "NVIDIA_API_KEY": "", "OPS_TOKEN": "", "TELEGRAM_BOT": "",
})

from app import clock  # noqa: E402


@pytest.fixture(autouse=True)
def frozen_monday():
    clock.freeze(datetime.fromisoformat("2026-12-21T10:00:00+05:30"))
    yield
    clock.freeze(None)
