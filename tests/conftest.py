import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))

import sites  # noqa: E402
from verity.app import create_app  # noqa: E402
from verity.config import Settings  # noqa: E402


def make_settings(**kw) -> Settings:
    base = dict(db_path=":memory:", rate_limit_per_minute=0, retries=1, retry_backoff=0.01, total_timeout=1.5,
                cache_ttl_seconds=600, log_level="WARNING")
    base.update(kw)
    return Settings(**base)


@pytest.fixture()
def client():
    app = create_app(make_settings(), transport=sites.make_transport(), resolver=sites.resolver)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def settings():
    return make_settings()


def u(host, path):
    return f"https://{host}{path}"


ALL_NIMBUS = [
    u("nimbus.example.com", "/docs/specs"), u("oldblog.example.net", "/nimbus-review"),
    u("spamdeals.example.org", "/best-nimbus-router-deals"), u("mirror.example.io", "/nimbus-specs-copy"),
    u("inject.example.com", "/nimbus-faq"), u("news.example.com", "/news/nimbus-x2-launch"),
]
