import uuid
from datetime import UTC, datetime, timedelta

from flask import current_app
from flask_jwt_extended import create_access_token, create_refresh_token

from app.models import User

from .payload import string_value


def create_token_pair(user: User) -> dict[str, str]:
    identity = str(user.id)
    session_id = str(uuid.uuid4())
    refresh_expires = current_app.config["JWT_REFRESH_TOKEN_EXPIRES"]
    if type(refresh_expires) is int:
        refresh_expires = timedelta(seconds=refresh_expires)
    session_expires_at = int((datetime.now(UTC) + refresh_expires).timestamp())
    additional_claims = {
        "role": user.role.value,
        "sid": session_id,
        "sexp": session_expires_at,
    }
    return {
        "access_token": create_access_token(
            identity=identity,
            additional_claims=additional_claims,
        ),
        "refresh_token": create_refresh_token(
            identity=identity,
            additional_claims={**additional_claims, "exp": session_expires_at},
        ),
    }


def login_identifier(data: dict) -> str:
    for key in ("identifier", "email", "username"):
        value = string_value(data, key).strip().lower()
        if value:
            return value
    return ""
