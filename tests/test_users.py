import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import User
from tests.helpers import REGISTER_PAYLOAD, register


def test_registration_conflicts_with_two_different_users(client):
    register(client)
    second = {**REGISTER_PAYLOAD, "email": "second@example.com", "username": "second"}
    assert client.post("/users", json=second).status_code == 201

    response = client.post("/users", json={**REGISTER_PAYLOAD, "username": "second"})
    assert response.status_code == 409


@pytest.mark.parametrize("field", ["email", "first_name", "last_name", "password"])
@pytest.mark.parametrize("invalid", ["\u0000", "\ud800"])
def test_registration_rejects_unstorable_text(client, field, invalid):
    response = client.post(
        "/users",
        json={**REGISTER_PAYLOAD, field: REGISTER_PAYLOAD[field] + invalid},
    )
    assert response.status_code == 400
    assert field in response.get_json()["errors"]


def test_registration_ignores_privileged_fields(client):
    response = client.post(
        "/users", json={**REGISTER_PAYLOAD, "role": "admin", "is_active": False}
    )
    assert response.status_code == 201
    user = response.get_json()["user"]
    assert user["role"] == "regular"
    assert user["is_active"] is True


def test_registration_handles_uniqueness_race_with_two_conflicts(client, monkeypatch):
    register(client)
    assert (
        client.post(
            "/users",
            json={
                **REGISTER_PAYLOAD,
                "email": "second@example.com",
                "username": "second",
            },
        ).status_code
        == 201
    )
    execute = db.session.execute
    first_query = True

    def simulate_stale_precheck(statement, *args, **kwargs):
        nonlocal first_query
        if first_query:
            first_query = False
            return execute(select(User.id).where(False))
        return execute(statement, *args, **kwargs)

    monkeypatch.setattr(db.session, "execute", simulate_stale_precheck)
    response = client.post("/users", json={**REGISTER_PAYLOAD, "username": "second"})
    assert response.status_code == 409
    assert len(db.session.scalars(select(User)).all()) == 2


def test_registration_does_not_hide_unrelated_integrity_errors(client, monkeypatch):
    def fail_commit():
        raise IntegrityError("INSERT", {}, Exception("unrelated constraint"))

    monkeypatch.setattr(db.session, "commit", fail_commit)
    with pytest.raises(IntegrityError):
        client.post("/users", json=REGISTER_PAYLOAD)


def test_registration_is_rate_limited(client):
    responses = [client.post("/users", json={}) for _ in range(6)]
    assert [response.status_code for response in responses] == [400] * 5 + [429]


def auth_headers(client):
    return {"Authorization": f"Bearer {register(client)['access_token']}"}


def test_update_profile_normalizes_and_persists_only_supplied_fields(client):
    headers = auth_headers(client)
    original = client.get("/users/me", headers=headers).get_json()["user"]
    response = client.patch(
        "/users/me",
        headers=headers,
        json={
            "email": " NEW@EXAMPLE.COM ",
            "username": " NEW_USER ",
            "first_name": " New ",
        },
    )
    assert response.status_code == 200
    expected = {
        **original,
        "email": "new@example.com",
        "username": "new_user",
        "first_name": "New",
    }
    assert response.get_json() == {"user": expected}
    db.session.expire_all()
    assert client.get("/users/me", headers=headers).get_json() == {"user": expected}
    assert (
        client.post(
            "/auth/login",
            json={"identifier": "new_user", "password": REGISTER_PAYLOAD["password"]},
        ).status_code
        == 200
    )
    assert client.post("/auth/login", json=REGISTER_PAYLOAD).status_code == 401
    assert response.headers["Cache-Control"] == "no-store"


def test_update_accepts_unchanged_identifiers(client):
    headers = auth_headers(client)
    assert (
        client.patch(
            "/users/me",
            headers=headers,
            json={
                "email": REGISTER_PAYLOAD["email"],
                "username": REGISTER_PAYLOAD["username"],
            },
        ).status_code
        == 200
    )


@pytest.mark.parametrize("field", ["email", "username", "first_name", "last_name"])
@pytest.mark.parametrize("value", [None, 123, [], "", "\x00", "\ud800", "x" * 256])
def test_update_rejects_invalid_fields_atomically(client, field, value):
    headers = auth_headers(client)
    original = client.get("/users/me", headers=headers).get_json()
    response = client.patch(
        "/users/me", headers=headers, json={"last_name": "Changed", field: value}
    )
    assert response.status_code == 400
    assert field in response.get_json()["errors"]
    assert client.get("/users/me", headers=headers).get_json() == original


@pytest.mark.parametrize("body", [{}, None, [], "text", 42])
def test_update_requires_a_nonempty_object(client, body):
    headers = auth_headers(client)
    assert client.patch("/users/me", headers=headers, json=body).status_code == 400


@pytest.mark.parametrize(
    "field", ["role", "is_active", "id", "password", "password_hash", "unknown"]
)
def test_update_rejects_unsupported_fields(client, field):
    headers = auth_headers(client)
    original = client.get("/users/me", headers=headers).get_json()
    response = client.patch(
        "/users/me", headers=headers, json={field: "admin", "first_name": "Changed"}
    )
    assert response.status_code == 400
    assert response.get_json()["errors"][field] == "Field cannot be updated"
    assert client.get("/users/me", headers=headers).get_json() == original


@pytest.mark.parametrize("field", ["email", "username"])
def test_update_duplicate_identifiers_does_not_change_either_user(client, field):
    headers = auth_headers(client)
    second = {**REGISTER_PAYLOAD, "email": "second@example.com", "username": "second"}
    assert client.post("/users", json=second).status_code == 201
    before = [
        user.to_dict() for user in db.session.scalars(select(User).order_by(User.email))
    ]
    response = client.patch(
        "/users/me",
        headers=headers,
        json={field: second[field], "last_name": "Changed"},
    )
    assert response.status_code == 409
    db.session.expire_all()
    assert [
        user.to_dict() for user in db.session.scalars(select(User).order_by(User.email))
    ] == before


def test_update_handles_uniqueness_race(client, monkeypatch):
    headers = auth_headers(client)
    second = {**REGISTER_PAYLOAD, "email": "second@example.com", "username": "second"}
    client.post("/users", json=second)
    # Complete JWT cleanup and user lookup before simulating a stale conflict check.
    client.get("/users/me", headers=headers)
    execute = db.session.execute
    stale = True

    def stale_precheck(statement, *args, **kwargs):
        nonlocal stale
        if stale and statement.column_descriptions[0].get("expr") is User.id:
            stale = False
            return execute(select(User.id).where(False))
        return execute(statement, *args, **kwargs)

    monkeypatch.setattr(db.session, "execute", stale_precheck)
    response = client.patch(
        "/users/me",
        headers=headers,
        json={"email": second["email"], "last_name": "Changed"},
    )
    assert response.status_code == 409
    assert not stale
    assert (
        client.get("/users/me", headers=headers).get_json()["user"]["last_name"]
        == REGISTER_PAYLOAD["last_name"]
    )


def test_update_does_not_hide_unrelated_integrity_errors(client, monkeypatch):
    headers = auth_headers(client)
    client.get("/users/me", headers=headers)

    def fail_commit():
        raise IntegrityError("UPDATE", {}, Exception("unrelated constraint"))

    monkeypatch.setattr(db.session, "commit", fail_commit)
    with pytest.raises(IntegrityError):
        client.patch("/users/me", headers=headers, json={"first_name": "Changed"})


@pytest.mark.parametrize(
    "token_kind, status",
    [(None, 401), ("invalid", 422), ("refresh_token", 422), ("access_token", 200)],
)
def test_update_requires_an_access_token(client, token_kind, status):
    tokens = register(client)
    token = tokens.get(token_kind, "invalid")
    headers = {"Authorization": f"Bearer {token}"} if token_kind else {}
    assert (
        client.patch(
            "/users/me", headers=headers, json={"last_name": "Updated"}
        ).status_code
        == status
    )


@pytest.mark.parametrize("deleted", [False, True])
def test_update_rejects_disabled_or_deleted_users(client, deleted):
    headers = auth_headers(client)
    user = db.session.scalars(select(User)).one()
    if deleted:
        db.session.delete(user)
    else:
        user.is_active = False
    db.session.commit()
    assert client.patch(
        "/users/me", headers=headers, json={"last_name": "Updated"}
    ).status_code == (401 if deleted else 403)


@pytest.mark.parametrize(
    "method, path",
    [("POST", "/auth/register"), ("GET", "/auth/me"), ("GET", "/auth/admin-only")],
)
def test_old_endpoints_are_removed(client, method, path):
    assert client.open(path, method=method).status_code == 404


def test_user_registration_and_lookup_disable_caching(client):
    response = client.post("/users", json=REGISTER_PAYLOAD)
    assert response.headers["Cache-Control"] == "no-store"
    token = response.get_json()["tokens"]["access_token"]
    response = client.get("/users/me", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
