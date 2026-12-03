from flask import request


def json_body() -> dict:
    try:
        data = request.get_json(silent=True)
    except RecursionError:
        # silent=True handles malformed JSON, but not the decoder's depth limit.
        return {}
    if not isinstance(data, dict):
        return {}
    return data


def string_value(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or "\x00" in value:
        return ""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return ""
    return value
