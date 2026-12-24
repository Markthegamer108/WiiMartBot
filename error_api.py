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
API_REFERER = "urn:wiimart:errorcheckapi"
CACHE_TTL_SECONDS = 300
FETCH_TIMEOUT = 10

_cache = {}
_cache_at = 0.0


def _headers():
    return {
        "User-Agent": USER_AGENT,
        "Referer": API_REFERER,
        "Accept": "application/json;q=1.0,*/*;q=0.9",
        "Accept-Charset": "UTF-8;q=1.0,*;q=0.5",
        "Accept-Encoding": "gzip,x-gzip,identity,*;q=0.9",
        "Save-Data": "on",
    }


def parse_error_list(data):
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


def fetch_error_list(timeout=None):
    response = requests.get(
        ERROR_LIST_URL,
        headers=_headers(),
        timeout=FETCH_TIMEOUT if timeout is None else timeout,
    )
    response.raise_for_status()
    return parse_error_list(response.json())


def _refresh(force=False, timeout=None):
    global _cache, _cache_at

    now = time.monotonic()
    if not force and _cache and now - _cache_at < CACHE_TTL_SECONDS:
        return True

    try:
        _cache = fetch_error_list(timeout=timeout)
    except (requests.exceptions.RequestException, ValueError) as exc:
        logging.warning("Could not fetch remote error list: %s", exc)
        return False

    _cache_at = now
    return True


def get_error_list(force=False):
    _refresh(force=force)
    return _cache


def healthcheck(timeout=None):
    separator = "&" if "?" in ERROR_LIST_URL else "?"
    try:
        response = requests.head(
            f"{ERROR_LIST_URL}{separator}healthcheck",
            headers=_headers(),
            timeout=FETCH_TIMEOUT if timeout is None else timeout,
        )
    except requests.exceptions.RequestException as exc:
        logging.warning("Error API healthcheck failed: %s", exc)
        return False

    if not 200 <= response.status_code < 300:
        logging.warning("Error API healthcheck returned HTTP %s", response.status_code)
        return False
    return True


def api_available(force=False, timeout=None):
    return _refresh(force=force, timeout=timeout)


def remote_code(code):
    code = str(code)
    entries = get_error_list()

    if code not in entries and code.isdigit() and code.zfill(6) in entries:
        return code.zfill(6)

    return code


def get_remote(code):
    return get_error_list().get(remote_code(code))


def get_description(code):
    entry = get_remote(code)
    return entry["description"] if entry and entry["description"] else None


def get_fix(code):
    entry = get_remote(code)
    return entry["fix"] if entry and entry["fix"] else None


def upload_error(action, code, discord_id, description="", fix=""):
    payload = {
        "action": action,
        "code": remote_code(code),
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
