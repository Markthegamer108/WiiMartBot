import logging
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from errors import error_codes

import error_api

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "errors.db")


def _connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def init_db(path=None):
    global DB_PATH
    if path is not None:
        DB_PATH = path

    with closing(_connect()) as conn:
        with conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_error_codes (
                    code TEXT PRIMARY KEY,
                    message TEXT NOT NULL,
                    updated_by TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS error_solutions (
                    code TEXT PRIMARY KEY,
                    solution TEXT NOT NULL,
                    updated_by TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bot_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_by TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )


def get_setting(key, default=None):
    try:
        with closing(_connect()) as conn:
            row = conn.execute(
                "SELECT value FROM bot_settings WHERE key = ?",
                (str(key),),
            ).fetchone()
    except sqlite3.Error as exc:
        logging.warning("Could not read setting %s: %s", key, exc)
        return default

    return row["value"] if row else default


def set_settings(values, user_id="system"):
    now = _now()
    actor = str(user_id)
    with closing(_connect()) as conn:
        with conn:
            for key, value in values.items():
                key = str(key)
                row = conn.execute(
                    "SELECT 1 FROM bot_settings WHERE key = ?",
                    (key,),
                ).fetchone()

                if row:
                    conn.execute(
                        """
                        UPDATE bot_settings
                        SET value = ?, updated_by = ?, updated_at = ?
                        WHERE key = ?
                        """,
                        (str(value), actor, now, key),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO bot_settings (key, value, updated_by, updated_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (key, str(value), actor, now),
                    )


def get_custom_error(code):
    try:
        with closing(_connect()) as conn:
            row = conn.execute(
                "SELECT message FROM custom_error_codes WHERE code = ?",
                (str(code),),
            ).fetchone()
    except sqlite3.Error as exc:
        logging.warning("Could not read custom error code %s: %s", code, exc)
        return None

    return row["message"] if row else None


def code_exists(code):
    code = str(code)
    return (
        get_custom_error(code) is not None
        or code in error_codes
        or error_api.get_remote(code) is not None
    )


def get_error_description(code):
    code = str(code)

    custom = get_custom_error(code)
    if custom is not None:
        return custom

    remote = error_api.get_description(code)
    if remote is not None:
        return remote

    return error_codes.get(code)


def add_error_code(code, message, user_id):
    code = str(code)
    if code in error_codes or error_api.get_remote(code) is not None:
        return "builtin"

    with closing(_connect()) as conn:
        with conn:
            row = conn.execute(
                "SELECT 1 FROM custom_error_codes WHERE code = ?",
                (code,),
            ).fetchone()

            if row:
                conn.execute(
                    """
                    UPDATE custom_error_codes
                    SET message = ?, updated_by = ?, updated_at = ?
                    WHERE code = ?
                    """,
                    (message, str(user_id), _now(), code),
                )
                return "updated"

            conn.execute(
                """
                INSERT INTO custom_error_codes (code, message, updated_by, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (code, message, str(user_id), _now()),
            )
            return "added"


def set_description(code, message, user_id):
    code = str(code)
    if not code_exists(code):
        return False

    with closing(_connect()) as conn:
        with conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO custom_error_codes
                    (code, message, updated_by, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (code, message, str(user_id), _now()),
            )

    return True


def get_solution(code):
    with closing(_connect()) as conn:
        row = conn.execute(
            "SELECT solution FROM error_solutions WHERE code = ?",
            (str(code),),
        ).fetchone()

    if row:
        return row["solution"]

    return error_api.get_fix(code)


def set_solution(code, solution, user_id):
    code = str(code)
    if not code_exists(code):
        return False

    with closing(_connect()) as conn:
        with conn:
            row = conn.execute(
                "SELECT 1 FROM error_solutions WHERE code = ?",
                (code,),
            ).fetchone()

            if row:
                conn.execute(
                    """
                    UPDATE error_solutions
                    SET solution = ?, updated_by = ?, updated_at = ?
                    WHERE code = ?
                    """,
                    (solution, str(user_id), _now(), code),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO error_solutions (code, solution, updated_by, updated_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (code, solution, str(user_id), _now()),
                )

    return True


def remove_error_code(code):
    code = str(code)

    with closing(_connect()) as conn:
        with conn:
            row = conn.execute(
                "SELECT 1 FROM custom_error_codes WHERE code = ?",
                (code,),
            ).fetchone()

            if not row:
                return (
                    "builtin"
                    if code in error_codes or error_api.get_remote(code) is not None
                    else "not_found"
                )

            kept_fix = code in error_codes or error_api.get_remote(code) is not None
            if not kept_fix:
                conn.execute(
                    "DELETE FROM error_solutions WHERE code = ?",
                    (code,),
                )

            conn.execute(
                "DELETE FROM custom_error_codes WHERE code = ?",
                (code,),
            )

            return "removed_kept_fix" if kept_fix else "removed"


def remove_solution(code):
    code = str(code)
    if not code_exists(code):
        return "not_found"

    with closing(_connect()) as conn:
        with conn:
            row = conn.execute(
                "SELECT 1 FROM error_solutions WHERE code = ?",
                (code,),
            ).fetchone()

            if not row:
                return "missing"

            conn.execute(
                "DELETE FROM error_solutions WHERE code = ?",
                (code,),
            )
            return "removed"
