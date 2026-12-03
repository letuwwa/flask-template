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


@pytest.fixture
def deletion_account(client):
    tokens = register(client)
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    user_id = db.session.scalars(select(User.id)).one()
    # Complete scheduled cleanup before testing transaction failures.
    assert client.get("/users/me", headers=headers).status_code == 200
    return tokens, headers, user_id


def test_delete_account_removes_only_its_data_and_rejects_all_sessions(
    client, deletion_account
):
    from app.models import TokenBlocklist

    tokens, headers, user_id = deletion_account
    other_session = client.post("/auth/login", json=REGISTER_PAYLOAD).get_json()[
        "tokens"
    ]
    revoked_session = client.post("/auth/login", json=REGISTER_PAYLOAD).get_json()[
        "tokens"
    ]
    assert (
        client.post(
            "/auth/logout",
            headers={"Authorization": f"Bearer {revoked_session['access_token']}"},
        ).status_code
        == 200
    )
    second_payload = {
        **REGISTER_PAYLOAD,
        "email": "second@example.com",
        "username": "second",
    }
    second_response = client.post("/users", json=second_payload).get_json()
    second_headers = {
        "Authorization": f"Bearer {second_response['tokens']['access_token']}"
    }
    second_revoked = client.post("/auth/login", json=second_payload).get_json()[
        "tokens"
    ]
    assert (
        client.post(
            "/auth/logout",
            headers={"Authorization": f"Bearer {second_revoked['access_token']}"},
        ).status_code
        == 200
    )
    assert len(db.session.scalars(select(TokenBlocklist)).all()) == 2

    response = client.delete(
        "/users/me", headers=headers, json={"password": REGISTER_PAYLOAD["password"]}
    )
    assert response.status_code == 204
    assert response.data == b""
    assert response.headers["Cache-Control"] == "no-store"
    db.session.expire_all()
    assert db.session.get(User, user_id) is None
    assert db.session.scalars(select(User)).one().to_dict() == second_response["user"]
    assert (
        db.session.scalars(select(TokenBlocklist)).one().user_id
        == second_response["user"]["id"]
    )
    for session in (tokens, other_session):
        access_headers = {"Authorization": f"Bearer {session['access_token']}"}
        assert client.get("/users/me", headers=access_headers).status_code == 401
        assert (
            client.patch(
                "/users/me", headers=access_headers, json={"first_name": "Changed"}
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/auth/refresh",
                headers={"Authorization": f"Bearer {session['refresh_token']}"},
            ).status_code
            == 401
        )
    assert (
        client.delete(
            "/users/me",
            headers=headers,
            json={"password": REGISTER_PAYLOAD["password"]},
        ).status_code
        == 401
    )
    assert client.post("/auth/login", json=REGISTER_PAYLOAD).status_code == 401
    assert (
        client.get("/users/me", headers=second_headers).get_json()["user"]
        == second_response["user"]
    )
    assert (
        client.post(
            "/auth/refresh",
            headers={
                "Authorization": f"Bearer {second_response['tokens']['refresh_token']}"
            },
        ).status_code
        == 200
    )

    replacement = client.post("/users", json=REGISTER_PAYLOAD)
    assert replacement.status_code == 201
    assert replacement.get_json()["user"]["id"] != str(user_id)
    assert client.get("/users/me", headers=headers).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        "text",
        {"password": None},
        {"password": []},
        {"password": ""},
        {"password": "x" * 129},
        {"password": "\x00"},
        {"password": "\ud800"},
    ],
)
def test_delete_rejects_malformed_password_before_hashing(
    client, deletion_account, monkeypatch, body
):
    _, headers, user_id = deletion_account

    def unexpected_hash(*args):
        pytest.fail("Malformed passwords must be rejected before hashing")

    monkeypatch.setattr(User, "check_password", unexpected_hash)
    response = client.delete("/users/me", headers=headers, json=body)
    assert response.status_code == 400
    assert "password" in response.get_json()["errors"]
    assert db.session.get(User, user_id) is not None


def test_delete_rejects_incorrect_password(client, deletion_account):
    _, headers, user_id = deletion_account
    response = client.delete(
        "/users/me", headers=headers, json={"password": "wrong-password"}
    )
    assert response.status_code == 401
    assert response.get_json() == {"message": "Invalid credentials"}
    assert db.session.get(User, user_id) is not None


@pytest.mark.parametrize(
    "kind, status",
    [
        (None, 401),
        ("invalid", 422),
        ("refresh_token", 422),
        ("expired", 401),
        ("revoked", 401),
    ],
)
def test_delete_requires_valid_access_token(client, deletion_account, kind, status):
    from datetime import timedelta

    from flask_jwt_extended import create_access_token

    tokens, headers, user_id = deletion_account
    if kind == "expired":
        token = create_access_token(
            identity=str(user_id), expires_delta=timedelta(seconds=-1)
        )
    elif kind == "revoked":
        assert client.post("/auth/logout", headers=headers).status_code == 200
        token = tokens["access_token"]
    else:
        token = tokens.get(kind, "invalid")
    request_headers = {"Authorization": f"Bearer {token}"} if kind else {}
    assert (
        client.delete(
            "/users/me",
            headers=request_headers,
            json={"password": REGISTER_PAYLOAD["password"]},
        ).status_code
        == status
    )
    assert db.session.get(User, user_id) is not None


def test_disabled_account_cannot_delete_itself(client, deletion_account):
    _, headers, user_id = deletion_account
    user = db.session.get(User, user_id)
    user.is_active = False
    db.session.commit()
    assert (
        client.delete(
            "/users/me",
            headers=headers,
            json={"password": REGISTER_PAYLOAD["password"]},
        ).status_code
        == 403
    )
    assert db.session.get(User, user_id) is not None


def test_deletion_is_rate_limited(client, deletion_account):
    _, headers, user_id = deletion_account
    responses = [
        client.delete("/users/me", headers=headers, json={"password": "wrong"})
        for _ in range(6)
    ]
    assert [response.status_code for response in responses] == [401] * 5 + [429]
    assert db.session.get(User, user_id) is not None


def test_delete_rolls_back_user_and_revocations_on_database_failure(
    client, deletion_account, monkeypatch
):
    from app.models import TokenBlocklist

    _, headers, user_id = deletion_account
    revoked = client.post("/auth/login", json=REGISTER_PAYLOAD).get_json()["tokens"]
    client.post(
        "/auth/logout", headers={"Authorization": f"Bearer {revoked['access_token']}"}
    )
    original_commit = db.session.commit

    def fail_commit():
        # Flush to verify rollback restores both the user and its revocations.
        db.session.flush()
        raise IntegrityError("DELETE", {}, Exception("database failure"))

    monkeypatch.setattr(db.session, "commit", fail_commit)
    with pytest.raises(IntegrityError):
        client.delete(
            "/users/me",
            headers=headers,
            json={"password": REGISTER_PAYLOAD["password"]},
        )
    monkeypatch.setattr(db.session, "commit", original_commit)
    db.session.expire_all()
    assert db.session.get(User, user_id) is not None
    assert db.session.scalars(select(TokenBlocklist)).one().user_id == str(user_id)
    assert client.get("/users/me", headers=headers).status_code == 200
