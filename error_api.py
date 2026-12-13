import logging
import os
import time

import requests

ERROR_LIST_URL = os.getenv(
    "WMERROR_LIST_URL",
    "https://api.idkwhereisthis.name/api/wmerrorcheck/error_list.json",
)
UPLOAD_URL = os.getenv(
    "WMERROR_UPLOAD_URL",
    "https://api.idkwhereisthis.name/api/wmerrorcheck/UploadSOAP",
)
USER_AGENT = "-"
CACHE_TTL_SECONDS = 300
FETCH_TIMEOUT = 10

_cache = {}
_cache_at = 0.0


def _headers():
    return {
        "User-Agent": USER_AGENT,
        "Referer": "urn:wiimart:errorcheckapi",
        "Accept": "application/json;q=1.0,*/*;q=0.9",
        "Accept-Charset": "UTF-8;q=1.0,*;q=0.5",
        "Accept-Encoding": "gzip,x-gzip,identity,*;q=0.9",
        "Save-Data": "on",
    }


def parse_error_list(data):
    """Parse the wmerrorcheck error list format.

    Expected shape: {"<code>": {"description": "...", "fix": "..."}, ...}
    This differs from the built-in errors.py map, which is {"<code>": "message"}.
    """
    if not isinstance(data, dict):
        raise ValueError("error list is not a JSON object")

    parsed = {}
    for code, entry in data.items():
        if not isinstance(entry, dict):
            continue
        description = entry.get("description")
        fix = entry.get("fix")
        parsed[str(code)] = {
            "description": description if isinstance(description, str) else "",
            "fix": fix if isinstance(fix, str) else "",
        }
    return parsed


def fetch_error_list():
    response = requests.get(
        ERROR_LIST_URL,
        headers=_headers(),
        timeout=FETCH_TIMEOUT,
    )
    response.raise_for_status()
    return parse_error_list(response.json())


def get_error_list(force=False):
    global _cache, _cache_at

    now = time.monotonic()
    if not force and _cache and now - _cache_at < CACHE_TTL_SECONDS:
        return _cache

    try:
        fetched = fetch_error_list()
    except (requests.exceptions.RequestException, ValueError) as exc:
        logging.warning("Could not fetch remote error list: %s", exc)
        return _cache

    _cache = fetched
    _cache_at = now
    return _cache


def get_remote(code):
    return get_error_list().get(str(code))


def get_description(code):
    entry = get_remote(code)
    if entry and entry["description"]:
        return entry["description"]
    return None


def get_fix(code):
    entry = get_remote(code)
    if entry and entry["fix"]:
        return entry["fix"]
    return None


def upload_error(action, code, discord_id, description="", fix=""):
    """Best-effort write to the wmerrorcheck upload endpoint.

    POST body (JSON):
    {
      "action": "add" | "edit" | "remove",
      "code": "<error code as string>",
      "description": "<error message, used by add>",
      "fix": "<fix steps, used by edit; \\"\\" clears a fix>",
      "discord_id": "<staff Discord user ID, checked against the whitelist>"
    }

    Expected response: {"status": "<anything but \\"error\\">"} on success,
    or {"status": "error", "details": "<message>"} on failure.
    The endpoint is not implemented yet, so failures are only logged.
    """
    payload = {
        "action": action,
        "code": str(code),
        "description": description,
        "fix": fix,
        "discord_id": str(discord_id),
    }

    try:
        response = requests.post(
            UPLOAD_URL,
            json=payload,
            headers=_headers(),
            timeout=FETCH_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()
    except (requests.exceptions.RequestException, ValueError) as exc:
        logging.warning("Error upload to %s failed: %s", UPLOAD_URL, exc)
        return False

    if not isinstance(data, dict) or "status" not in data:
        logging.warning("Unexpected upload response: %s", data)
        return False

    if data["status"] == "error":
        logging.warning("Error upload rejected: %s", data.get("details", data))
        return False

    return True
