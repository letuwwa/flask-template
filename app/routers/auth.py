from datetime import UTC, datetime

from flask import Blueprint
from flask_jwt_extended import (
    create_access_token,
    current_user,
    get_jwt,
    jwt_required,
)
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from app.extensions import db, limiter
from app.models import TokenBlocklist, User
from app.routers.utils import (
    create_token_pair,
    json_body,
    login_identifier,
    string_value,
)
from app.routers.utils.users import MAX_PASSWORD_LENGTH

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


@auth_bp.post("/login", strict_slashes=False)
@limiter.limit("10 per minute")
def login():
    data = json_body()
    identifier = login_identifier(data)
    password = string_value(data, "password")

    if (
        not identifier
        or len(identifier) > 255
        or not 1 <= len(password) <= MAX_PASSWORD_LENGTH
    ):
        return {"message": "Invalid credentials"}, 401

    user = db.session.execute(
        select(User).where(or_(User.email == identifier, User.username == identifier))
    ).scalar_one_or_none()
    if user is None:
        User.check_dummy_password(password)
        return {"message": "Invalid credentials"}, 401
    if not user.check_password(password):
        return {"message": "Invalid credentials"}, 401

    if not user.is_active:
        return {"message": "User account is disabled"}, 403

    return {"user": user.to_dict(), "tokens": create_token_pair(user)}, 200


@auth_bp.post("/refresh", strict_slashes=False)
@jwt_required(refresh=True)
def refresh():
    if current_user is None:
        return {"message": "User not found"}, 401

    if not current_user.is_active:
        return {"message": "User account is disabled"}, 403

    token = get_jwt()
    additional_claims = {"role": current_user.role.value}
    if token.get("sid"):
        additional_claims.update(
            sid=token["sid"], sexp=token.get("sexp") or token["exp"]
        )
    access_token = create_access_token(
        identity=str(current_user.id),
        additional_claims=additional_claims,
    )
    return {"access_token": access_token}, 200


@auth_bp.post("/logout", strict_slashes=False)
@jwt_required(verify_type=False)
def logout():
    token = get_jwt()
    expires_at = datetime.fromtimestamp(
        max(token.get("sexp") or token["exp"], token["exp"]), tz=UTC
    )

    revoked_token = TokenBlocklist(
        jti=token["jti"],
        session_id=token.get("sid"),
        token_type=token["type"],
        user_id=token["sub"],
        expires_at=expires_at,
    )

    db.session.add(revoked_token)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        criteria = [TokenBlocklist.jti == token["jti"]]
        if token.get("sid"):
            criteria.append(TokenBlocklist.session_id == token["sid"])
        already_revoked = db.session.execute(
            select(TokenBlocklist.id).where(or_(*criteria)).limit(1)
        ).scalar_one_or_none()
        if already_revoked is None:
            raise

    return {"message": "Token revoked"}, 200
