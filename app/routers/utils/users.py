import re

from .payload import string_value

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
USERNAME_PATTERN = re.compile(r"^[a-z0-9_-]+$")
MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128
PROFILE_FIELDS = ("email", "username", "first_name", "last_name")


def validate_register_payload(data: dict) -> dict[str, str]:
    errors = {}

    email = string_value(data, "email").strip().lower()
    username = string_value(data, "username").strip().lower()
    password = string_value(data, "password")
    first_name = string_value(data, "first_name").strip()
    last_name = string_value(data, "last_name").strip()

    if not EMAIL_PATTERN.match(email) or len(email) > 255:
        errors["email"] = "A valid email is required"

    if not 3 <= len(username) <= 100 or not USERNAME_PATTERN.match(username):
        errors["username"] = (
            "Username must be 3-100 characters and contain only lowercase letters, "
            "numbers, underscores, and hyphens"
        )

    if not MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH:
        errors["password"] = "Password must be 12-128 characters"

    if not 1 <= len(first_name) <= 30:
        errors["first_name"] = "First name must be 1-30 characters"

    if not 1 <= len(last_name) <= 30:
        errors["last_name"] = "Last name must be 1-30 characters"

    return errors


def validate_update_payload(data: dict) -> dict[str, str]:
    if not data:
        return {"body": "At least one profile field is required"}

    errors = {
        field: "Field cannot be updated"
        for field in data
        if field not in PROFILE_FIELDS
    }
    errors.update(
        (field, message)
        for field, message in validate_register_payload(data).items()
        if field in data and field in PROFILE_FIELDS
    )
    return errors
