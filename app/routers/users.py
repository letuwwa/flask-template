from flask import Blueprint
from flask_jwt_extended import current_user, jwt_required
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.extensions import db, limiter
from app.models import TokenBlocklist, User, UserRole
from app.routers.utils.auth import create_token_pair
from app.routers.utils.payload import json_body, string_value
from app.routers.utils.users import (
    MAX_PASSWORD_LENGTH,
    PROFILE_FIELDS,
    validate_register_payload,
    validate_update_payload,
)

users_bp = Blueprint("users", __name__, url_prefix="/users")


@users_bp.post("", strict_slashes=False)
@limiter.limit("5 per hour")
def register():
    data = json_body()
    errors = validate_register_payload(data)
    if errors:
        return {"errors": errors}, 400

    email = data["email"].strip().lower()
    username = data["username"].strip().lower()

    existing_user = db.session.execute(
        select(User.id)
        .where(or_(User.email == email, User.username == username))
        .limit(1)
    ).scalar_one_or_none()
    if existing_user is not None:
        return {"message": "Email or username is already registered"}, 409

    user = User(
        email=email,
        username=username,
        first_name=data["first_name"].strip(),
        last_name=data["last_name"].strip(),
        is_active=True,
        role=UserRole.REGULAR,
    )
    user.set_password(data["password"])

    db.session.add(user)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing_user = db.session.execute(
            select(User.id)
            .where(or_(User.email == email, User.username == username))
            .limit(1)
        ).scalar_one_or_none()
        if existing_user is None:
            raise
        return {"message": "Email or username is already registered"}, 409

    return {"user": user.to_dict(), "tokens": create_token_pair(user)}, 201


@users_bp.get("/me", strict_slashes=False)
@jwt_required()
def me():
    if current_user is None:
        return {"message": "User not found"}, 401

    if not current_user.is_active:
        return {"message": "User account is disabled"}, 403

    return {"user": current_user.to_dict()}, 200


@users_bp.patch("/me", strict_slashes=False)
@jwt_required()
def update_me():
    if not current_user.is_active:
        return {"message": "User account is disabled"}, 403

    data = json_body()
    errors = validate_update_payload(data)
    if errors:
        return {"errors": errors}, 400

    values = {field: data[field].strip() for field in PROFILE_FIELDS if field in data}
    for field in ("email", "username"):
        if field in values:
            values[field] = values[field].lower()

    email = values.get("email", current_user.email)
    username = values.get("username", current_user.username)

    def conflicting_user():
        return db.session.execute(
            select(User.id)
            .where(
                User.id != current_user.id,
                or_(User.email == email, User.username == username),
            )
            .limit(1)
        ).scalar_one_or_none()

    if conflicting_user() is not None:
        return {"message": "Email or username is already registered"}, 409

    for field, value in values.items():
        setattr(current_user, field, value)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        if conflicting_user() is None:
            raise
        return {"message": "Email or username is already registered"}, 409

    return {"user": current_user.to_dict()}, 200


@users_bp.delete("/me", strict_slashes=False)
@limiter.limit("5 per minute")
@jwt_required()
def delete_me():
    if not current_user.is_active:
        return {"message": "User account is disabled"}, 403

    password = string_value(json_body(), "password")
    if not 1 <= len(password) <= MAX_PASSWORD_LENGTH:
        return {
            "errors": {"password": "A password of 1-128 characters is required"}
        }, 400
    if not current_user.check_password(password):
        return {"message": "Invalid credentials"}, 401

    try:
        db.session.execute(
            delete(TokenBlocklist).where(TokenBlocklist.user_id == str(current_user.id))
        )
        db.session.delete(current_user._get_current_object())
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        raise

    return "", 204
