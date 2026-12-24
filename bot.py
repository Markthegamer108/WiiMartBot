import asyncio
import html
import logging
import logging.handlers
import math
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Optional

import discord
import mysql.connector
import requests
from colorama import Fore, Style, init
from discord.ext import commands
from dotenv import load_dotenv
from mysql.connector import Error

import error_api
import error_store

try:
    import grp
    import pwd
except ImportError:
    grp = None
    pwd = None

init()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(BASE_DIR, "Logs")
LOG_PATH = os.path.join(LOG_DIR, "bot.log")
LOG_RETENTION_DAYS = 30

SERVICE_NAME = "wiimartbot"
SERVICE_LABEL = "WiiMart Discord Bot"
SERVICE_FLAG_ENV = "WIIMARTBOT_SERVICE"
SERVICE_SKIP_ENV = "WIIMARTBOT_NO_SERVICE"

API_UNAVAILABLE_MESSAGE = (
    "Sorry, I couldn't access the Wiimarty error API. "
    "Please ping idkwh to resolve this."
)

ADMIN_STATUS_SETTING = "admin_status"
ADMIN_STATUS_EXPIRES_SETTING = "admin_status_expires_at"
UNSET_ADMIN_STATUS = ":person_shrugging: Currently Unset"
MAX_ADMIN_STATUS_SECONDS = 1000 * 365 * 86400

DURATION_UNITS = {
    "s": 1,
    "m": 60,
    "h": 3600,
    "d": 86400,
    "w": 604800,
    "mo": 2592000,
    "y": 31536000,
}
DURATION_ALIASES = {
    "sec": "s",
    "secs": "s",
    "second": "s",
    "seconds": "s",
    "min": "m",
    "mins": "m",
    "minute": "m",
    "minutes": "m",
    "hr": "h",
    "hrs": "h",
    "hour": "h",
    "hours": "h",
    "day": "d",
    "days": "d",
    "wk": "w",
    "wks": "w",
    "week": "w",
    "weeks": "w",
    "mon": "mo",
    "mons": "mo",
    "mos": "mo",
    "month": "mo",
    "months": "mo",
    "yr": "y",
    "yrs": "y",
    "year": "y",
    "years": "y",
}
DURATION_PART_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+)", re.IGNORECASE)

STATUS_PAGE = "https://status.wiimart.org"
STATUS_SLUG = "wiimart"
STATUS_TIMEOUT = 10
STATUS_COOLDOWN_SECONDS = 20
API_CHECK_TIMEOUT = 5
MONITOR_PREFIX = "WiiMart · "

STATUS_STATES = {
    0: ":red_square: Down",
    1: ":green_square: Up",
    2: ":yellow_square: Pending",
    3: ":blue_square: Maintenance",
}
UNKNOWN_STATE = ":grey_question: Unknown"

STAFF_ROLES = {"Owner", "Admin", "Moderators", "Hoster", "Contributor", "Contributer"}

RATE_LIMITS = {
    "error": 5,
    "solve": 5,
    "manage add": 10,
    "manage edit": 10,
    "manage edit_description": 10,
    "manage remove": 10,
    "manage admin_status": 10,
    "manage admin_status set": 10,
    "manage admin_status unset": 10,
    "addfc": 10,
    "getfc": 5,
    "forceaddfc": 10,
}
_last_used = {}

HTML_REPLACEMENTS = (
    (
        re.compile(r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.I | re.S),
        r"[\2](\1)",
    ),
    (re.compile(r"<code>(.*?)</code>", re.I | re.S), r"`\1`"),
    (re.compile(r"<br\s*/?>", re.I), "\n"),
    (re.compile(r"</?small\s*>", re.I), ""),
)
HTML_TAG_RE = re.compile(r"<[^>]+>")


class ColoredFormatter(logging.Formatter):
    COLORS = {
        "DEBUG": Fore.CYAN,
        "INFO": Fore.BLUE,
        "WARNING": Fore.YELLOW,
        "ERROR": Fore.RED,
        "CRITICAL": Fore.RED + Style.BRIGHT,
    }

    def format(self, record):
        original_levelname = record.levelname
        level_color = self.COLORS.get(original_levelname, Fore.WHITE)
        record.levelname = f"{level_color}{original_levelname}{Style.RESET_ALL}"
        try:
            return super().format(record)
        finally:
            record.levelname = original_levelname


logging.basicConfig(
    level=logging.DEBUG,
    format="%(levelname)s at %(asctime)s : %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.StreamHandler(sys.stderr)],
)

formatter = ColoredFormatter(
    fmt="%(levelname)s at %(asctime)s : %(message)s",
    datefmt="%H:%M:%S",
)

logger = logging.getLogger()
for handler in logger.handlers:
    handler.setFormatter(formatter)

try:
    os.makedirs(LOG_DIR, exist_ok=True)
    file_handler = logging.handlers.TimedRotatingFileHandler(
        LOG_PATH,
        when="midnight",
        interval=1,
        backupCount=0,
        encoding="utf-8",
    )
    file_handler.setFormatter(
        logging.Formatter(
            "%(levelname)s at %(asctime)s : %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logger.addHandler(file_handler)
except OSError as exc:
    print(f"Could not set up log files in {LOG_DIR}: {exc}", file=sys.stderr)


def cleanup_old_logs(days=LOG_RETENTION_DAYS):
    cutoff = time.time() - (days * 86400)
    active_log = os.path.abspath(LOG_PATH)
    removed = 0

    try:
        entries = list(os.scandir(LOG_DIR))
    except OSError as exc:
        logging.warning("Could not scan log directory %s: %s", LOG_DIR, exc)
        return 0

    for entry in entries:
        if not entry.is_file() or not entry.name.startswith("bot.log"):
            continue
        if os.path.abspath(entry.path) == active_log:
            continue

        try:
            stat = entry.stat()
            if max(stat.st_atime, stat.st_mtime) < cutoff:
                os.remove(entry.path)
                removed += 1
        except OSError as exc:
            logging.warning("Could not remove old log %s: %s", entry.path, exc)

    if removed:
        logging.info("Removed %s old log file(s) not viewed in %s days.", removed, days)
    return removed


async def log_cleanup_loop():
    while True:
        await asyncio.to_thread(cleanup_old_logs)
        await asyncio.sleep(86400)


class Bot(commands.Bot):
    def __init__(self, intents: discord.Intents, **kwargs):
        super().__init__(command_prefix="/", intents=intents, case_insensitive=True)
        self.log_cleanup_task = None
        self.admin_status_task = None

    async def on_ready(self):
        logging.info(f"{self.user} has connected to Discord!")
        await self.tree.sync()

        if self.log_cleanup_task is None or self.log_cleanup_task.done():
            self.log_cleanup_task = asyncio.create_task(log_cleanup_loop())

        schedule_admin_status_expiry(get_admin_status()[1])


load_dotenv(os.path.join(BASE_DIR, ".env"))

intents = discord.Intents.all()
bot = Bot(intents=intents)

token = os.getenv("token")
default_status = os.getenv("status")
_status_cooldowns = {}

try:
    error_store.init_db()
except sqlite3.Error as exc:
    logging.error("Could not prepare the error database: %s", exc)


async def staff_check(ctx):
    if ctx.guild is None:
        return False
    if ctx.author.id == ctx.guild.owner_id:
        return True
    if getattr(ctx.author.guild_permissions, "administrator", False):
        return True
    return any(role.name in STAFF_ROLES for role in getattr(ctx.author, "roles", []))


async def rate_limited(ctx, bucket):
    now = time.monotonic()

    for key, seen in list(_last_used.items()):
        if now - seen >= RATE_LIMITS[key[1]]:
            del _last_used[key]

    last = _last_used.get((ctx.author.id, bucket))
    if last is not None and now - last < RATE_LIMITS[bucket]:
        wait = math.ceil(RATE_LIMITS[bucket] - (now - last))
        unit = "second" if wait == 1 else "seconds"
        await ctx.send(
            f"Please wait {wait} {unit} before using /{bucket} again.",
            ephemeral=True,
        )
        return True

    _last_used[(ctx.author.id, bucket)] = now
    return False


def parse_duration(value):
    text = (value or "").strip()
    if not text:
        return None

    total = 0.0
    position = 0

    for match in DURATION_PART_RE.finditer(text):
        gap = text[position : match.start()]
        if gap.strip(" ,") not in ("", "and"):
            raise ValueError(f"Unrecognized duration: {value}.")

        unit = match.group(2).lower()
        unit = DURATION_ALIASES.get(unit, unit)
        if unit not in DURATION_UNITS:
            raise ValueError(f"Unrecognized duration: {value}.")

        total += float(match.group(1)) * DURATION_UNITS[unit]
        position = match.end()

    if position == 0 or text[position:].strip(" ,"):
        raise ValueError(f"Unrecognized duration: {value}.")

    if total <= 0:
        raise ValueError("Duration must be greater than 0.")

    if total > MAX_ADMIN_STATUS_SECONDS:
        raise ValueError("Duration is too long (max 1000 years).")

    return total


def expiry_from_duration(value):
    return time.time() + parse_duration(value)


def _timestamp(value):
    try:
        return float(value) if value else None
    except (TypeError, ValueError):
        return None


def get_admin_status():
    value = error_store.get_setting(ADMIN_STATUS_SETTING) or default_status
    expires_at = _timestamp(error_store.get_setting(ADMIN_STATUS_EXPIRES_SETTING))

    if value in (None, "", "Not Set"):
        return UNSET_ADMIN_STATUS, None

    if expires_at is not None and expires_at <= time.time():
        set_admin_status("Not Set", "timer")
        logging.info("Admin status expired.")
        return UNSET_ADMIN_STATUS, None

    return value, expires_at


def set_admin_status(value, user_id="system", expires_at=None):
    if value in (None, "", "Not Set"):
        value = "Not Set"
        expires_at = None

    error_store.set_settings(
        {
            ADMIN_STATUS_SETTING: value,
            ADMIN_STATUS_EXPIRES_SETTING: (
                "" if expires_at is None else str(expires_at)
            ),
        },
        user_id=user_id,
    )


async def admin_status_timer(expires_at):
    try:
        while True:
            remaining = expires_at - time.time()
            if remaining <= 0:
                break
            await asyncio.sleep(min(remaining, 3600))

        await asyncio.to_thread(get_admin_status)
    except asyncio.CancelledError:
        pass


def schedule_admin_status_expiry(expires_at):
    task = getattr(bot, "admin_status_task", None)
    if task is not None and not task.done():
        task.cancel()
    bot.admin_status_task = None

    if expires_at is None:
        return

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    bot.admin_status_task = loop.create_task(admin_status_timer(expires_at))


def discord_text(value):
    text = str(value or "")
    for pattern, replacement in HTML_REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return html.unescape(HTML_TAG_RE.sub("", text))


def get_error_message(code):
    description = error_store.get_error_description(code)
    if description is not None:
        return f"{code}: {discord_text(description)}"

    return f"{code}: Error code not found."


def solve_lookup(errorcode):
    solution = error_store.get_solution(errorcode)
    if solution is not None:
        return solution, True
    return None, error_store.code_exists(errorcode)


def remove_fix_lookup(errorcode):
    result = error_store.remove_solution(errorcode)
    return (
        result,
        error_api.get_fix(errorcode),
        error_store.get_error_description(errorcode),
    )


def upload_description(errorcode, description, user_id):
    remote = error_api.get_remote(errorcode)
    fix = remote["fix"] if remote else error_store.get_solution(errorcode)
    return error_api.upload_error(
        "edit", errorcode, user_id, description=description, fix=fix or ""
    )


def upload_in_background(*args, **kwargs):
    asyncio.create_task(asyncio.to_thread(error_api.upload_error, *args, **kwargs))


def get_api_status_line():
    try:
        up = error_api.healthcheck(timeout=API_CHECK_TIMEOUT)
    except Exception as exc:
        logging.warning("Could not check the Wiimarty error API: %s", exc)
        up = False

    state = STATUS_STATES[1] if up else STATUS_STATES[0]
    return f"WiiMart: Wiimarty Error API {state}"


def get_status_lines():
    config_response = requests.get(
        f"{STATUS_PAGE}/api/status-page/{STATUS_SLUG}",
        verify=True,
        timeout=STATUS_TIMEOUT,
    )
    config_response.raise_for_status()
    config = config_response.json()

    heartbeat_response = requests.get(
        f"{STATUS_PAGE}/api/status-page/heartbeat/{STATUS_SLUG}",
        verify=True,
        timeout=STATUS_TIMEOUT,
    )
    heartbeat_response.raise_for_status()
    heartbeats = heartbeat_response.json().get("heartbeatList", {})

    lines = []
    for group in config.get("publicGroupList", []):
        for monitor in group.get("monitorList", []):
            monitor_id = str(monitor.get("id"))
            name = monitor.get("name") or f"Monitor {monitor_id}"
            if name.startswith(MONITOR_PREFIX):
                name = name[len(MONITOR_PREFIX) :]

            state = UNKNOWN_STATE
            beats = heartbeats.get(monitor_id) or []
            if beats:
                try:
                    state = STATUS_STATES.get(
                        int(beats[-1].get("status")), UNKNOWN_STATE
                    )
                except (TypeError, ValueError):
                    pass

            lines.append(f"WiiMart: {name} {state}")

    return lines


def get_status_message():
    try:
        lines = get_status_lines()
    except (
        requests.exceptions.RequestException,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
    ) as exc:
        logging.warning("Could not fetch WiiMart status: %s", exc)
        lines = ["WiiMart: Status unavailable :grey_question: Unknown"]

    if not lines:
        lines = ["WiiMart: No monitors found :grey_question: Unknown"]

    return "\n".join(
        lines
        + [get_api_status_line(), f"Admin Status: {get_admin_status()[0]}"]
    )


def status_cooldown_remaining(user_id):
    now = time.monotonic()

    for key, seen in list(_status_cooldowns.items()):
        if now - seen >= STATUS_COOLDOWN_SECONDS:
            del _status_cooldowns[key]

    seen = _status_cooldowns.get(user_id)
    if seen is None:
        return 0

    return max(1, round(STATUS_COOLDOWN_SECONDS - (now - seen)))


async def ensure_error_api(ctx, *, ephemeral=False):
    if await asyncio.to_thread(
        error_api.api_available, force=True, timeout=API_CHECK_TIMEOUT
    ):
        return True

    await ctx.send(API_UNAVAILABLE_MESSAGE, ephemeral=ephemeral)
    return False


def save_friend_code(user_id, friend_code):
    connection = mysql.connector.connect(
        host=os.getenv("mqur"),
        user=os.getenv("mqlu"),
        password=os.getenv("mqlp"),
        database=os.getenv("mqld"),
        port=os.getenv("mqpo"),
    )
    cursor = connection.cursor(buffered=True)
    cursor.execute(f"SELECT fc FROM usersfc WHERE userid = '{user_id}'")

    try:
        existing = cursor.fetchall()
    except Error as exc:
        logging.error("Could not read friend code: %s", exc)
        existing = []

    if existing:
        cursor.execute(
            f"UPDATE usersfc SET fc = '{friend_code}' WHERE userid = '{user_id}'"
        )
    else:
        cursor.execute(
            f"INSERT INTO usersfc (userid, fc) VALUES ('{user_id}', '{friend_code}')"
        )

    connection.commit()
    cursor.close()
    connection.close()
    return bool(existing)


@bot.hybrid_command(name="status", description="Gets the status of WiiMart")
async def statusy(ctx):
    remaining = status_cooldown_remaining(ctx.author.id)
    if remaining:
        unit = "second" if remaining == 1 else "seconds"
        await ctx.send(
            f"Please wait {remaining} {unit} before using /status again.",
            ephemeral=True,
        )
        return

    _status_cooldowns[ctx.author.id] = time.monotonic()
    await ctx.defer()
    await ctx.send(await asyncio.to_thread(get_status_message))


@bot.hybrid_command(
    name="error",
    description="Gets the error message linked with the shop error code",
)
async def geterror(ctx, errorcode: int):
    if await rate_limited(ctx, "error"):
        return

    await ctx.defer()

    if not await ensure_error_api(ctx):
        return

    try:
        errormessage = await asyncio.to_thread(get_error_message, errorcode)
    except ValueError:
        errormessage = "Error Code was not found."
    await ctx.send(errormessage)


@bot.hybrid_command(name="solve", description="Shows fix steps for an error code")
async def solve_cmd(ctx, errorcode: int):
    if await rate_limited(ctx, "solve"):
        return

    await ctx.defer()

    if not await ensure_error_api(ctx):
        return

    try:
        solution, exists = await asyncio.to_thread(solve_lookup, errorcode)
    except sqlite3.Error as exc:
        logging.error("Could not read fix for %s: %s", errorcode, exc)
        await ctx.send("Could not read fix steps.")
        return

    if solution is None:
        if exists:
            await ctx.send(
                f"{errorcode}: No solution to this error code, it may be added soon."
            )
        else:
            await ctx.send(f"{errorcode}: Error code not found.")
        return

    await ctx.send(f"{errorcode}: {discord_text(solution)}")


@bot.hybrid_group(
    name="manage",
    description="Staff tools for error codes and admin status",
    invoke_without_command=True,
)
async def manage_cmd(ctx):
    await ctx.send(
        "Usage: /manage add <code> <message> | /manage edit <code> <fix> | "
        "/manage edit_description <code> <description> | /manage remove <code> | "
        "/manage admin_status set <message> [time] | "
        "/manage admin_status unset",
        ephemeral=True,
    )


@manage_cmd.command(name="add", description="Adds an error code")
async def manage_add_cmd(ctx, errorcode: int, *, message: str):
    if await rate_limited(ctx, "manage add"):
        return

    if not await staff_check(ctx):
        await ctx.send(
            "You do not have permission to manage error codes.", ephemeral=True
        )
        return

    await ctx.defer(ephemeral=True)

    if not await ensure_error_api(ctx, ephemeral=True):
        return

    message = message.strip()

    if not message:
        await ctx.send("The error message cannot be empty.", ephemeral=True)
        return

    if len(message) > 500:
        await ctx.send(
            "The error message is too long (max 500 characters).", ephemeral=True
        )
        return

    try:
        result = await asyncio.to_thread(
            error_store.add_error_code, errorcode, message, ctx.author.id
        )
    except sqlite3.Error as exc:
        logging.error("Could not save error code %s: %s", errorcode, exc)
        await ctx.send("Could not save the error code.", ephemeral=True)
        return

    if result == "builtin":
        await ctx.send(
            f"{errorcode} is already in the built-in error list. "
            f"Use /manage edit {errorcode} <fix> to add fix steps or "
            f"/manage edit_description {errorcode} <description> to change the message.",
            ephemeral=True,
        )
    elif result == "updated":
        upload_in_background("add", errorcode, ctx.author.id, description=message)
        await ctx.send(f"Updated error code {errorcode}.", ephemeral=True)
    else:
        upload_in_background("add", errorcode, ctx.author.id, description=message)
        await ctx.send(f"Added error code {errorcode}.", ephemeral=True)


@manage_cmd.command(
    name="edit", description="Adds or updates fix steps for an error code"
)
async def manage_edit_cmd(ctx, errorcode: int, *, fix: str):
    if await rate_limited(ctx, "manage edit"):
        return

    if not await staff_check(ctx):
        await ctx.send(
            "You do not have permission to manage error codes.", ephemeral=True
        )
        return

    await ctx.defer(ephemeral=True)

    if not await ensure_error_api(ctx, ephemeral=True):
        return

    fix = fix.strip()

    if not fix:
        await ctx.send("The fix cannot be empty.", ephemeral=True)
        return

    if len(fix) > 1800:
        await ctx.send("The fix is too long (max 1800 characters).", ephemeral=True)
        return

    try:
        saved = await asyncio.to_thread(
            error_store.set_solution, errorcode, fix, ctx.author.id
        )
    except sqlite3.Error as exc:
        logging.error("Could not save fix for %s: %s", errorcode, exc)
        await ctx.send("Could not save the fix.", ephemeral=True)
        return

    if not saved:
        await ctx.send(
            f"{errorcode} is not a known error code. "
            f"Add it first with /manage add {errorcode} <message>.",
            ephemeral=True,
        )
        return

    description = (
        await asyncio.to_thread(error_store.get_error_description, errorcode) or ""
    )
    upload_in_background(
        "edit", errorcode, ctx.author.id, description=description, fix=fix
    )
    await ctx.send(f"Saved fix steps for {errorcode}.", ephemeral=True)


@manage_cmd.command(
    name="edit_description", description="Changes the description of an error code"
)
async def manage_edit_description_cmd(ctx, errorcode: int, *, description: str):
    if await rate_limited(ctx, "manage edit_description"):
        return

    if not await staff_check(ctx):
        await ctx.send(
            "You do not have permission to manage error codes.", ephemeral=True
        )
        return

    await ctx.defer(ephemeral=True)

    if not await ensure_error_api(ctx, ephemeral=True):
        return

    description = description.strip()

    if not description:
        await ctx.send("The description cannot be empty.", ephemeral=True)
        return

    if len(description) > 500:
        await ctx.send(
            "The description is too long (max 500 characters).", ephemeral=True
        )
        return

    try:
        saved = await asyncio.to_thread(
            error_store.set_description, errorcode, description, ctx.author.id
        )
        if not saved:
            await ctx.send(
                f"{errorcode} is not a known error code. "
                f"Add it first with /manage add {errorcode} <message>.",
                ephemeral=True,
            )
            return

        uploaded = await asyncio.to_thread(
            upload_description, errorcode, description, ctx.author.id
        )
    except sqlite3.Error as exc:
        logging.error("Could not save description for %s: %s", errorcode, exc)
        await ctx.send("Could not save the description.", ephemeral=True)
        return

    if uploaded:
        await ctx.send(f"Updated the description of {errorcode}.", ephemeral=True)
    else:
        await ctx.send(
            f"Updated the description of {errorcode} in the bot, but the error API "
            "did not accept the change.",
            ephemeral=True,
        )


@manage_cmd.command(
    name="remove", description="Removes an error code or its fix steps"
)
async def manage_remove_cmd(ctx, errorcode: int):
    if await rate_limited(ctx, "manage remove"):
        return

    if not await staff_check(ctx):
        await ctx.send(
            "You do not have permission to manage error codes.", ephemeral=True
        )
        return

    await ctx.defer(ephemeral=True)

    if not await ensure_error_api(ctx, ephemeral=True):
        return

    try:
        result = await asyncio.to_thread(error_store.remove_error_code, errorcode)
    except sqlite3.Error as exc:
        logging.error("Could not remove error code %s: %s", errorcode, exc)
        await ctx.send("Could not remove the error code.", ephemeral=True)
        return

    if result == "not_found":
        await ctx.send(f"{errorcode} is not a known error code.", ephemeral=True)
        return

    if result in ("builtin", "removed_kept_fix"):
        try:
            fix_result, remote_fix, description = await asyncio.to_thread(
                remove_fix_lookup, errorcode
            )
        except sqlite3.Error as exc:
            logging.error("Could not remove fix for %s: %s", errorcode, exc)
            await ctx.send("Could not remove the fix steps.", ephemeral=True)
            return

        if fix_result == "removed" or remote_fix:
            upload_in_background(
                "edit", errorcode, ctx.author.id, description=description or "", fix=""
            )

        if fix_result == "removed":
            if remote_fix:
                await ctx.send(
                    f"{errorcode} is built-in. Removed its fix steps. The error API "
                    "still has fix steps for this code; requested they be cleared.",
                    ephemeral=True,
                )
            else:
                await ctx.send(
                    f"{errorcode} is built-in. Removed its fix steps.", ephemeral=True
                )
        elif fix_result == "missing":
            if remote_fix:
                await ctx.send(
                    f"{errorcode} is built-in. Its fix steps are managed by the error "
                    "API and cannot be removed here yet.",
                    ephemeral=True,
                )
            else:
                await ctx.send(
                    f"{errorcode} is built-in and has no fix steps.", ephemeral=True
                )
        else:
            await ctx.send(f"{errorcode}: Error code not found.", ephemeral=True)
        return

    upload_in_background("remove", errorcode, ctx.author.id)
    await ctx.send(f"Removed error code {errorcode}.", ephemeral=True)


@manage_cmd.group(
    name="admin_status",
    description="Manage the admin status shown by /status",
    invoke_without_command=True,
)
async def manage_admin_status_group(ctx):
    if await rate_limited(ctx, "manage admin_status"):
        return

    if not await staff_check(ctx):
        await ctx.send(
            "You do not have permission to manage the admin status.", ephemeral=True
        )
        return

    await ctx.send(
        f"Admin Status: {get_admin_status()[0]}\n"
        "Usage: /manage admin_status set <message> [time] | /manage admin_status unset",
        ephemeral=True,
    )


@manage_admin_status_group.command(
    name="set",
    description="Sets the admin status shown by /status",
)
@discord.app_commands.describe(
    message="The admin status message to display",
    time="Optional duration before auto-unset (e.g. 30s, 15m, 2h, 3d, 2mo, 1y)",
)
async def manage_admin_status_set_cmd(ctx, message: str, time: Optional[str] = None):
    if await rate_limited(ctx, "manage admin_status set"):
        return

    if not await staff_check(ctx):
        await ctx.send(
            "You do not have permission to manage the admin status.", ephemeral=True
        )
        return

    await ctx.defer(ephemeral=True)

    message = message.strip()

    if not message:
        await ctx.send("The status cannot be empty.", ephemeral=True)
        return

    if len(message) > 200:
        await ctx.send(
            "The status is too long (max 200 characters).", ephemeral=True
        )
        return

    expires_at = None
    if time:
        try:
            expires_at = expiry_from_duration(time)
        except ValueError as exc:
            await ctx.send(
                f"{exc} Try formats like `30s`, `15m`, `2h`, `3d`, `1w`, `2mo`, "
                "`1y`, or `1h 30m`.",
                ephemeral=True,
            )
            return

    try:
        await asyncio.to_thread(set_admin_status, message, ctx.author.id, expires_at)
    except sqlite3.Error as exc:
        logging.error("Could not save the admin status: %s", exc)
        await ctx.send("Could not save the admin status.", ephemeral=True)
        return

    schedule_admin_status_expiry(expires_at)

    if expires_at is None:
        await ctx.send(f"Status has been set to: {message}", ephemeral=True)
    else:
        await ctx.send(
            f"Status has been set to: {message}\n"
            f"Will automatically unset <t:{int(expires_at)}:R>.",
            ephemeral=True,
        )


@manage_admin_status_group.command(
    name="unset",
    description="Unsets the current admin status",
)
async def manage_admin_status_unset_cmd(ctx):
    if await rate_limited(ctx, "manage admin_status unset"):
        return

    if not await staff_check(ctx):
        await ctx.send(
            "You do not have permission to manage the admin status.", ephemeral=True
        )
        return

    await ctx.defer(ephemeral=True)

    try:
        await asyncio.to_thread(set_admin_status, "Not Set", ctx.author.id, None)
    except sqlite3.Error as exc:
        logging.error("Could not clear the admin status: %s", exc)
        await ctx.send("Could not clear the admin status.", ephemeral=True)
        return

    schedule_admin_status_expiry(None)
    await ctx.send("Status has been unset.", ephemeral=True)


@bot.hybrid_command(
    name="addfc",
    description="Adds your Wii Friend code to the list of friend codes so that others can add you",
)
async def addfc(ctx, fc: int):
    if await rate_limited(ctx, "addfc"):
        return

    await ctx.defer(ephemeral=True)

    if len(str(fc)) != 16:
        await ctx.send(
            f"You need to input a friendcode that is of 16 numbers not {len(str(fc))}",
            ephemeral=True,
        )
        return

    updated = await asyncio.to_thread(save_friend_code, ctx.author.id, fc)
    await ctx.send(
        "Updated your friend code" if updated else "Added your friend code",
        ephemeral=True,
    )


@bot.hybrid_command(name="getfc", description="Gets the friend code of the selected user")
async def getfc(ctx, member: discord.Member):
    if await rate_limited(ctx, "getfc"):
        return

    await ctx.defer(ephemeral=True)

    connection = mysql.connector.connect(
        host=os.getenv("mqur"),
        user=os.getenv("mqlu"),
        password=os.getenv("mqlp"),
        database=os.getenv("mqld"),
        port=os.getenv("mqpo"),
    )
    cursor = connection.cursor(buffered=True)
    cursor.execute(f"SELECT fc FROM usersfc WHERE userid = '{member.id}'")
    result = cursor.fetchone()
    cursor.close()
    connection.close()

    if result and result[0]:
        friend_code = " ".join(
            result[0][i : i + 4] for i in range(0, len(result[0]), 4)
        )
        await ctx.send(
            f"<@{member.id}> Friend code is: {friend_code}", ephemeral=True
        )
    else:
        await ctx.send(
            f"<@{member.id}> did not share their friend code.", ephemeral=True
        )


@bot.hybrid_command(
    name="forceaddfc",
    description="Force adds the users Wii Friend code to the list of friend codes so that others can add them",
)
@commands.has_any_role("Owner", "Admin", "Moderators")
async def addfcadm(ctx, user: discord.Member, fc: int):
    if await rate_limited(ctx, "forceaddfc"):
        return

    await ctx.defer(ephemeral=True)

    if len(str(fc)) != 16:
        await ctx.send(
            f"You need to input a friendcode that is of 16 numbers not "
            f"{len(str(fc))} for <@{user.id}>",
            ephemeral=True,
        )
        return

    updated = await asyncio.to_thread(save_friend_code, user.id, fc)
    await ctx.send(
        f"{'Updated' if updated else 'Added'} <@{user.id}> friend code",
        ephemeral=True,
    )


@bot.event
async def on_message(message):
    if bot.user.mentioned_in(message) and message.guild:
        try:
            await message.add_reaction("👀")
        except Exception as e:
            logging.error(f"Failed to react to mention: {e}")

    if isinstance(message.channel, discord.DMChannel) and message.author != bot.user:
        try:
            await message.reply(
                "Hey, the staff team can't read this chat! If you have an issue, make a post in <#1458939338468364562> or send an email to us at support@wiimart.org :)"
            )
        except Exception as e:
            logging.error(f"Failed to reply to DM: {e}")

    await bot.process_commands(message)


def _env_true(name):
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _running_under_service_manager():
    return bool(
        os.environ.get(SERVICE_FLAG_ENV)
        or os.environ.get("INVOCATION_ID")
        or os.environ.get("RC_SVCNAME")
        or os.environ.get("RUNIT_SERVICE")
    )


def _service_user_info():
    pkexec_uid = os.environ.get("PKEXEC_UID")
    if pkexec_uid and pkexec_uid.isdigit():
        try:
            return pwd.getpwuid(int(pkexec_uid))
        except KeyError:
            pass

    for name in (
        os.environ.get("SUDO_USER"),
        os.environ.get("USER"),
        os.environ.get("LOGNAME"),
    ):
        if not name or name == "root":
            continue
        try:
            return pwd.getpwnam(name)
        except KeyError:
            continue

    try:
        return pwd.getpwuid(os.stat(BASE_DIR).st_uid)
    except (KeyError, OSError):
        return pwd.getpwuid(os.getuid())


def _service_group_name(user_info):
    try:
        return grp.getgrgid(user_info.pw_gid).gr_name
    except KeyError:
        return str(user_info.pw_gid)


def _unit_quote(value):
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _python_executable():
    if sys.executable:
        return os.path.abspath(sys.executable)
    return shutil.which("python3") or "/usr/bin/python3"


def build_systemd_unit():
    user_info = _service_user_info()
    python = _python_executable()
    script = os.path.join(BASE_DIR, "bot.py")

    return textwrap.dedent(
        f"""\
        [Unit]
        Description={SERVICE_LABEL}
        After=network-online.target
        Wants=network-online.target
        StartLimitIntervalSec=0

        [Service]
        Type=simple
        User={user_info.pw_name}
        Group={_service_group_name(user_info)}
        WorkingDirectory={BASE_DIR}
        Environment=PYTHONUNBUFFERED=1
        Environment={SERVICE_FLAG_ENV}=1
        ExecStart={_unit_quote(python)} {_unit_quote(script)}
        Restart=always
        RestartSec=5
        TimeoutStopSec=30
        SyslogIdentifier={SERVICE_NAME}

        [Install]
        WantedBy=multi-user.target
        """
    )


def _ensure_runtime_permissions(user_info):
    group = _service_group_name(user_info)

    for path in (
        LOG_DIR,
        LOG_PATH,
        os.path.join(BASE_DIR, "errors.db"),
        os.path.join(BASE_DIR, ".env"),
    ):
        if not os.path.exists(path):
            continue
        try:
            if os.stat(path).st_uid == user_info.pw_uid:
                continue
        except OSError:
            continue
        _run_root(["chown", "-R", f"{user_info.pw_name}:{group}", path])


def _root_command(command):
    if os.geteuid() == 0:
        return list(command)

    sudo = shutil.which("sudo")
    if sudo:
        return [sudo, "--", *command]

    pkexec = shutil.which("pkexec")
    if pkexec:
        return [pkexec, *command]

    raise RuntimeError(
        "Root privileges are required to install the service, but neither sudo "
        "nor pkexec was found."
    )


def _run_root(command):
    logging.info("Running: %s", " ".join(shlex.quote(part) for part in command))
    return subprocess.run(_root_command(command), check=True)


def _install_file(path, content, mode):
    _run_root(["mkdir", "-p", os.path.dirname(path)])

    handle, temporary_path = tempfile.mkstemp(
        prefix=f"{SERVICE_NAME}.", suffix=".tmp"
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as temporary_file:
            temporary_file.write(content)
        _run_root(["install", "-m", mode, temporary_path, path])
    finally:
        try:
            os.unlink(temporary_path)
        except OSError:
            pass


def install_systemd_service():
    _install_file(
        f"/etc/systemd/system/{SERVICE_NAME}.service",
        build_systemd_unit(),
        "0644",
    )
    _run_root(["systemctl", "daemon-reload"])
    _run_root(["systemctl", "enable", f"{SERVICE_NAME}.service"])
    _run_root(["systemctl", "restart", f"{SERVICE_NAME}.service"])
    return "systemd"


def install_openrc_service():
    user_info = _service_user_info()
    python = _python_executable()
    script = os.path.join(BASE_DIR, "bot.py")

    content = textwrap.dedent(
        f"""\
        #!/sbin/openrc-run
        name="{SERVICE_LABEL}"
        description="{SERVICE_LABEL}"
        export {SERVICE_FLAG_ENV}=1
        command={shlex.quote(python)}
        command_args={shlex.quote(script)}
        command_user="{user_info.pw_name}:{_service_group_name(user_info)}"
        directory={shlex.quote(BASE_DIR)}
        supervisor="supervise-daemon"
        respawn_delay=5
        respawn_max=0
        pidfile="/run/{SERVICE_NAME}.pid"
        output_log="/var/log/{SERVICE_NAME}.log"
        error_log="/var/log/{SERVICE_NAME}.log"
        """
    )

    _install_file(f"/etc/init.d/{SERVICE_NAME}", content, "0755")
    _run_root(["rc-update", "add", SERVICE_NAME, "default"])
    _run_root(["rc-service", SERVICE_NAME, "restart"])
    return "OpenRC"


def install_runit_service():
    user_info = _service_user_info()
    user = f"{user_info.pw_name}:{_service_group_name(user_info)}"
    python = _python_executable()
    script = os.path.join(BASE_DIR, "bot.py")

    content = textwrap.dedent(
        f"""\
        #!/bin/sh
        exec 2>&1
        cd {shlex.quote(BASE_DIR)}
        if command -v chpst >/dev/null 2>&1; then
            exec chpst -u {shlex.quote(user)} env {SERVICE_FLAG_ENV}=1 {shlex.quote(python)} {shlex.quote(script)}
        fi
        exec env {SERVICE_FLAG_ENV}=1 {shlex.quote(python)} {shlex.quote(script)}
        """
    )

    _install_file(f"/etc/sv/{SERVICE_NAME}/run", content, "0755")

    link_dir = "/etc/service"
    for candidate in ("/var/service", "/etc/service"):
        if os.path.isdir(candidate):
            link_dir = candidate
            break

    _run_root(["mkdir", "-p", link_dir])
    _run_root(["ln", "-sfn", f"/etc/sv/{SERVICE_NAME}", f"{link_dir}/{SERVICE_NAME}"])
    _run_root(["sv", "restart", SERVICE_NAME])
    return "runit"


def install_sysv_service():
    python = _python_executable()
    script = os.path.join(BASE_DIR, "bot.py")
    wrapper_path = f"/usr/local/lib/{SERVICE_NAME}/run.sh"

    wrapper = textwrap.dedent(
        f"""\
        #!/bin/sh
        child=""
        stop_children() {{
            if [ -n "$child" ]; then
                kill "$child" 2>/dev/null
            fi
            exit 0
        }}
        trap stop_children TERM INT

        while true; do
            cd {shlex.quote(BASE_DIR)} || exit 1
            env {SERVICE_FLAG_ENV}=1 {shlex.quote(python)} {shlex.quote(script)} &
            child=$!
            wait "$child"
            sleep 5
        done
        """
    )

    init_script = textwrap.dedent(
        f"""\
        #!/bin/sh
        ### BEGIN INIT INFO
        # Provides:          {SERVICE_NAME}
        # Required-Start:    $network $remote_fs
        # Required-Stop:     $network $remote_fs
        # Default-Start:     2 3 4 5
        # Default-Stop:      0 1 6
        # Short-Description: {SERVICE_LABEL}
        ### END INIT INFO

        DAEMON={wrapper_path}
        PIDFILE=/run/{SERVICE_NAME}.pid

        case "$1" in
            start)
                if command -v start-stop-daemon >/dev/null 2>&1; then
                    start-stop-daemon --start --background --make-pidfile --pidfile "$PIDFILE" --exec "$DAEMON"
                else
                    nohup "$DAEMON" >/dev/null 2>&1 &
                    echo $! > "$PIDFILE"
                fi
                ;;
            stop)
                if command -v start-stop-daemon >/dev/null 2>&1; then
                    start-stop-daemon --stop --pidfile "$PIDFILE" --retry TERM/30/KILL/5
                elif [ -f "$PIDFILE" ]; then
                    kill "$(cat "$PIDFILE")" 2>/dev/null
                fi
                rm -f "$PIDFILE"
                ;;
            restart|force-reload)
                "$0" stop
                sleep 1
                "$0" start
                ;;
            status)
                if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
                    echo "running"
                else
                    echo "stopped"
                    exit 3
                fi
                ;;
            *)
                echo "Usage: $0 {{start|stop|restart|status}}" >&2
                exit 2
                ;;
        esac
        """
    )

    _install_file(wrapper_path, wrapper, "0755")
    _install_file(f"/etc/init.d/{SERVICE_NAME}", init_script, "0755")

    if shutil.which("update-rc.d"):
        _run_root(["update-rc.d", SERVICE_NAME, "defaults"])
    elif shutil.which("chkconfig"):
        _run_root(["chkconfig", "--add", SERVICE_NAME])

    _run_root([f"/etc/init.d/{SERVICE_NAME}", "restart"])
    return "SysV init"


def install_service():
    if os.name != "posix":
        raise RuntimeError("Automatic service installation is only supported on Linux.")

    if os.path.isdir("/run/systemd/system") and shutil.which("systemctl"):
        installer = install_systemd_service
    elif shutil.which("rc-service") and os.path.isdir("/etc/init.d"):
        installer = install_openrc_service
    elif shutil.which("sv") and os.path.isdir("/etc/sv"):
        installer = install_runit_service
    elif os.path.isdir("/etc/init.d"):
        installer = install_sysv_service
    else:
        raise RuntimeError(
            "No supported init system (systemd, OpenRC, runit, or SysV init) was found."
        )

    _ensure_runtime_permissions(_service_user_info())
    return installer()


def _service_status_hint(manager):
    if manager == "systemd":
        return f"systemctl status {SERVICE_NAME}"
    if manager == "OpenRC":
        return f"rc-service {SERVICE_NAME} status"
    if manager == "runit":
        return f"sv status {SERVICE_NAME}"
    return f"/etc/init.d/{SERVICE_NAME} status"


def main():
    if not token:
        logging.error(
            "No Discord token found. Add token=... to %s.",
            os.path.join(BASE_DIR, ".env"),
        )
        return 1

    if "--install-service" in sys.argv:
        try:
            manager = install_service()
        except Exception as exc:
            logging.error("Could not install the service: %s", exc)
            print(f"Could not install the service: {exc}", file=sys.stderr)
            return 1

        print(f"WiiMartBot is now managed by {manager} as '{SERVICE_NAME}'.")
        print(f"Check it with: {_service_status_hint(manager)}")
        return 0

    if _env_true(SERVICE_SKIP_ENV):
        logging.info("Service installation skipped because %s is set.", SERVICE_SKIP_ENV)
    elif _running_under_service_manager():
        logging.info("Running under a service manager.")
    else:
        print("WiiMartBot is installing/updating its background service (root required).")
        try:
            if os.name == "posix" and os.geteuid() != 0:
                _run_root(
                    [
                        _python_executable(),
                        os.path.abspath(__file__),
                        "--install-service",
                    ]
                )
                return 0

            manager = install_service()
        except Exception as exc:
            logging.error("Could not install the service: %s", exc)
            print(f"Could not install the service: {exc}", file=sys.stderr)
            print(
                f"To run in the foreground instead, use: {SERVICE_SKIP_ENV}=1 "
                f"{sys.executable} {os.path.join(BASE_DIR, 'bot.py')}",
                file=sys.stderr,
            )
            return 1

        print(f"WiiMartBot is now managed by {manager} as '{SERVICE_NAME}'.")
        print(f"Check it with: {_service_status_hint(manager)}")
        return 0

    cleanup_old_logs()
    logging.info("Starting WiiMartBot...")
    bot.run(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
