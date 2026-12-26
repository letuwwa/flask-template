import pytest
from limits.storage import RedisStorage

from app import create_app
from app.extensions import limiter


def login_statuses(client, forwarded_for):
    return [
        client.post(
            "/auth/login", json={}, headers={"X-Forwarded-For": address}
        ).status_code
        for address in forwarded_for
    ]


def test_forwarded_addresses_are_ignored_by_default(client):
    addresses = [f"203.0.113.{number}" for number in range(11)]
    assert login_statuses(client, addresses) == [401] * 10 + [429]


def test_trusted_proxy_separates_clients(app, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "1")
    client = create_app().test_client()

    assert login_statuses(client, ["203.0.113.1"] * 11) == [401] * 10 + [429]
    assert login_statuses(client, ["203.0.113.2"]) == [401]


def test_trusted_proxy_ignores_addresses_supplied_by_the_client(app, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "1")
    client = create_app().test_client()

    # The proxy appends the real address after anything the client sent.
    spoofed = [f"198.51.100.{number}, 203.0.113.1" for number in range(11)]
    assert login_statuses(client, spoofed) == [401] * 10 + [429]


def test_negative_proxy_count_is_rejected(app, monkeypatch):
    monkeypatch.setenv("TRUSTED_PROXY_COUNT", "-1")
    with pytest.raises(RuntimeError, match="at least 0"):
        create_app()


def test_redis_rate_limit_storage_is_available(monkeypatch):
    # The client connects lazily, so this needs no Redis server.
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-with-at-least-32-bytes")
    monkeypatch.setenv("RATELIMIT_STORAGE_URI", "redis://localhost:6379")
    create_app()
    assert isinstance(limiter.storage, RedisStorage)
