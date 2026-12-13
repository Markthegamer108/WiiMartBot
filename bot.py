import asyncio
import discord
from discord import app_commands
import re
import requests
import logging
import os
import sqlite3
import mysql.connector
import sys
from discord.ext import commands
from mysql.connector import Error
from dotenv import load_dotenv
from colorama import Fore, init, Style
import error_api
import error_store

init()

class ColoredFormatter(logging.Formatter):
    """Adds colors to log levels"""
    COLORS = {
        'DEBUG': Fore.CYAN,
        'INFO': Fore.BLUE,
        'WARNING': Fore.YELLOW,
        'ERROR': Fore.RED,
        'CRITICAL': Fore.RED + Style.BRIGHT
    }

    def format(self, record):
        level_color = self.COLORS.get(record.levelname, Fore.WHITE)
        record.levelname = f"{level_color}{record.levelname}{Style.RESET_ALL}"
        return super().format(record)

logging.basicConfig(
    level=logging.DEBUG,
    format='%(levelname)s at %(asctime)s : %(message)s',
    datefmt='%H:%M:%S',
    handlers=[logging.StreamHandler(sys.stderr)]
)

formatter = ColoredFormatter(
    fmt='%(levelname)s at %(asctime)s : %(message)s',
    datefmt='%H:%M:%S'
)

logger = logging.getLogger()
for handler in logger.handlers:
    handler.setFormatter(formatter)


class Bot(commands.Bot):
    def __init__(self, intents: discord.Intents, **kwargs):
        super().__init__(command_prefix="/", intents=intents, case_insensitive=True)

    async def on_ready(self):
        logging.info(f'{self.user} has connected to Discord!')
        await self.tree.sync()

load_dotenv()

intents = discord.Intents.all()
bot = Bot(intents=intents)
client = discord.Client(intents=intents)

token = os.getenv("token")
status = os.getenv("status")

STATUS_PAGE = "https://status.wiimart.org"
STATUS_SLUG = "wiimart"
STATUS_TIMEOUT = 10
MONITOR_PREFIX = "WiiMart · "

STATUS_STATES = {
    0: ":red_square: Down",
    1: ":green_square: Up",
    2: ":yellow_square: Pending",
    3: ":blue_square: Maintenance",
}
UNKNOWN_STATE = ":grey_question: Unknown"

STAFF_ROLES = {"Owner", "Admin", "Moderators", "Hoster"}


async def staff_check(ctx):
    if ctx.guild is None:
        return False
    if ctx.author.id == ctx.guild.owner_id:
        return True
    if getattr(ctx.author.guild_permissions, "administrator", False):
        return True
    return any(role.name in STAFF_ROLES for role in getattr(ctx.author, "roles", []))


try:
    error_store.init_db()
except sqlite3.Error as exc:
    logging.error("Could not prepare the error database: %s", exc)


def get_error_message(code):
    description = error_store.get_error_description(code)
    if description is not None:
        return f"{code}: {description}"

    return f"{code}: Error code not found."


def _solve_lookup(errorcode):
    solution = error_store.get_solution(errorcode)
    if solution is not None:
        return solution, True
    return None, error_store.code_exists(errorcode)


def _remove_fix_lookup(errorcode):
    result = error_store.remove_solution(errorcode)
    return (
        result,
        error_api.get_fix(errorcode),
        error_store.get_error_description(errorcode),
    )


def _upload_in_background(*args, **kwargs):
    asyncio.create_task(asyncio.to_thread(error_api.upload_error, *args, **kwargs))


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
                name = name[len(MONITOR_PREFIX):]

            state = UNKNOWN_STATE
            beats = heartbeats.get(monitor_id) or []
            if beats:
                try:
                    state = STATUS_STATES.get(int(beats[-1].get("status")), UNKNOWN_STATE)
                except (TypeError, ValueError):
                    pass

            lines.append(f"WiiMart: {name} {state}")

    return lines


def get_status_message():
    try:
        lines = get_status_lines()
    except (requests.exceptions.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
        logging.warning("Could not fetch WiiMart status: %s", exc)
        lines = ["WiiMart: Status unavailable :grey_question: Unknown"]

    if not lines:
        lines = ["WiiMart: No monitors found :grey_question: Unknown"]

    if status in (None, "", "Not Set"):
        admin_status = ":person_shrugging: Currently Unset"
    else:
        admin_status = status

    return "\n".join(lines + [f"Admin Status: {admin_status}"])


@bot.hybrid_command(name="status",description="Gets the status of WiiMart")
async def statusy(ctx):
    await ctx.defer()
    await ctx.send(await asyncio.to_thread(get_status_message))


@bot.hybrid_command(name="setstatus",description="Sets the current server status to your liking")
@commands.has_any_role("Owner", "Admin", "Moderators", "Hoster")
async def setstatus(ctx, stat: str):
    global status
    status = stat
    await ctx.send(f"Status has been set to: {status}")


@bot.hybrid_command(name="unsetstatus", description="Unsets the current status")
@commands.has_any_role("Owner", "Admin", "Moderators", "Hoster")
async def unset(ctx):
    global status
    status = "Not Set"
    await ctx.send("Status has been unset.")


@bot.hybrid_command(name="error", description="Gets the error message linked with the shop error code")
async def geterror(ctx, errorcode: int):
    try:
        errormessage = await asyncio.to_thread(get_error_message, errorcode)
    except ValueError:
        errormessage = "Error Code was not found."
    await ctx.send(errormessage)


@bot.hybrid_command(name="solve", description="Shows fix steps for an error code")
async def solve_cmd(ctx, errorcode: int):
    await ctx.defer()

    try:
        solution, exists = await asyncio.to_thread(_solve_lookup, errorcode)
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

    await ctx.send(f"{errorcode}: {solution}")


@bot.hybrid_group(
    name="manage",
    description="Staff tools for error codes",
    invoke_without_command=True,
)
@app_commands.default_permissions(manage_guild=True)
async def manage_cmd(ctx):
    await ctx.send(
        "Usage: /manage add <code> <message> | /manage edit <code> <fix> | "
        "/manage remove <code>",
        ephemeral=True,
    )


@manage_cmd.command(name="add", description="Adds an error code")
async def manage_add_cmd(ctx, errorcode: int, *, message: str):
    if not await staff_check(ctx):
        await ctx.send("You do not have permission to manage error codes.", ephemeral=True)
        return

    await ctx.defer(ephemeral=True)
    message = message.strip()

    if not message:
        await ctx.send("The error message cannot be empty.", ephemeral=True)
        return

    if len(message) > 500:
        await ctx.send("The error message is too long (max 500 characters).", ephemeral=True)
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
            f"Use /manage edit {errorcode} <fix> to add fix steps.",
            ephemeral=True,
        )
    elif result == "updated":
        _upload_in_background("add", errorcode, ctx.author.id, description=message)
        await ctx.send(f"Updated error code {errorcode}.", ephemeral=True)
    else:
        _upload_in_background("add", errorcode, ctx.author.id, description=message)
        await ctx.send(f"Added error code {errorcode}.", ephemeral=True)


@manage_cmd.command(name="edit", description="Adds or updates fix steps for an error code")
async def manage_edit_cmd(ctx, errorcode: int, *, fix: str):
    if not await staff_check(ctx):
        await ctx.send("You do not have permission to manage error codes.", ephemeral=True)
        return

    await ctx.defer(ephemeral=True)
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
    _upload_in_background(
        "edit",
        errorcode,
        ctx.author.id,
        description=description,
        fix=fix,
    )
    await ctx.send(f"Saved fix steps for {errorcode}.", ephemeral=True)


@manage_cmd.command(name="remove", description="Removes an error code or its fix steps")
async def manage_remove_cmd(ctx, errorcode: int):
    if not await staff_check(ctx):
        await ctx.send("You do not have permission to manage error codes.", ephemeral=True)
        return

    await ctx.defer(ephemeral=True)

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
                _remove_fix_lookup, errorcode
            )
        except sqlite3.Error as exc:
            logging.error("Could not remove fix for %s: %s", errorcode, exc)
            await ctx.send("Could not remove the fix steps.", ephemeral=True)
            return

        if fix_result == "removed" or remote_fix:
            _upload_in_background(
                "edit",
                errorcode,
                ctx.author.id,
                description=description or "",
                fix="",
            )

        if fix_result == "removed":
            if remote_fix:
                await ctx.send(
                    f"{errorcode} is built-in. Removed its fix steps. "
                    "The error API still has fix steps for this code; "
                    "requested they be cleared.",
                    ephemeral=True,
                )
            else:
                await ctx.send(f"{errorcode} is built-in. Removed its fix steps.", ephemeral=True)
        elif fix_result == "missing":
            if remote_fix:
                await ctx.send(
                    f"{errorcode} is built-in. Its fix steps are managed by the error API "
                    "and cannot be removed here yet.",
                    ephemeral=True,
                )
            else:
                await ctx.send(f"{errorcode} is built-in and has no fix steps.", ephemeral=True)
        else:
            await ctx.send(f"{errorcode}: Error code not found.", ephemeral=True)
        return

    _upload_in_background("remove", errorcode, ctx.author.id)
    await ctx.send(f"Removed error code {errorcode}.", ephemeral=True)


@bot.hybrid_command(name="addfc", description="Adds your Wii Friend code to the list of friend codes so that others can add you")
async def addfc(ctx, fc: int):
    await ctx.defer(ephemeral=True)
    if len(str(fc)) != 16:
        await ctx.send(f"You need to input a friendcode that is of 16 numbers not {len(str(fc))}", ephemeral=True)
    else:
        userid = ctx.author.id
        conn = mysql.connector.connect(host=os.getenv("mqur"), user=os.getenv("mqlu"), password=os.getenv("mqlp"), database=os.getenv("mqld"), port=os.getenv("mqpo"))
        cur = conn.cursor(buffered=True)
        cur.execute(f"SELECT fc FROM usersfc WHERE userid = '{userid}'")
        try:
            fethcy = cur.fetchall()
        except Error as e:
            fetchy = False
        if fethcy:
            cur.close()
            cur = conn.cursor(buffered=True)
            cur.execute(f"UPDATE usersfc SET fc = '{fc}' WHERE userid = '{userid}'")
            conn.commit()
            cur.close()
            conn.close()
            await ctx.send("Updated your friend code", ephemeral=True)
        else:
            cur.close()
            cur = conn.cursor(buffered=True)
            cur.execute(f"INSERT INTO usersfc (userid, fc) VALUES ('{userid}', '{fc}')")
            conn.commit()
            cur.close()
            conn.close()
            await ctx.send("Added your friend code", ephemeral=True)


@bot.hybrid_command(name="getfc", description="Gets the friend code of the selected user")
async def getfc(ctx, member: discord.Member):
    await ctx.defer(ephemeral=True)
    userid = member.id
    conn = mysql.connector.connect(host=os.getenv("mqur"), user=os.getenv("mqlu"), password=os.getenv("mqlp"), database=os.getenv("mqld"), port=os.getenv("mqpo"))
    cur = conn.cursor(buffered=True)
    cur.execute(f"SELECT fc FROM usersfc WHERE userid = '{userid}'")
    result = cur.fetchone()
    if result and result[0]:
        fetchy = result[0]
        fetchy = " ".join([fetchy[i:i+4] for i in range(0, len(fetchy), 4)])
        await ctx.send(f"<@{userid}> Friend code is: {fetchy}", ephemeral=True)
    else:
        await ctx.send(f"<@{userid}> did not share their friend code.", ephemeral=True)
    cur.close()
    conn.close()


@bot.hybrid_command(name="forceaddfc", description="Force adds the users Wii Friend code to the list of friend codes so that others can add them")
@commands.has_any_role("Owner", "Admin", "Moderators")
async def addfcadm(ctx, user: discord.Member, fc: int):
    await ctx.defer(ephemeral=True)
    if len(str(fc)) != 16:
        userid = user.id
        await ctx.send(f"You need to input a friendcode that is of 16 numbers not {len(str(fc))} for <@{userid}>", ephemeral=True)
    else:
        userid = user.id
        conn = mysql.connector.connect(host=os.getenv("mqur"), user=os.getenv("mqlu"), password=os.getenv("mqlp"), database=os.getenv("mqld"), port=os.getenv("mqpo"))
        cur = conn.cursor(buffered=True)
        cur.execute(f"SELECT fc FROM usersfc WHERE userid = '{userid}'")
        try:
            fethcy = cur.fetchall()
        except Error as e:
            fetchy = False
        if fethcy:
            cur.close()
            cur = conn.cursor(buffered=True)
            cur.execute(f"UPDATE usersfc SET fc = '{fc}' WHERE userid = '{userid}'")
            conn.commit()
            cur.close()
            conn.close()
            await ctx.send(f"Updated <@{userid}> friend code", ephemeral=True)
        else:
            cur.close()
            cur = conn.cursor(buffered=True)
            cur.execute(f"INSERT INTO usersfc (userid, fc) VALUES ('{userid}', '{fc}')")
            conn.commit()
            cur.close()
            conn.close()
            await ctx.send(f"Added <@{userid}> friend code", ephemeral=True)


@bot.event
async def on_message(message):
    if bot.user.mentioned_in(message) and message.guild:
        try:
            await message.add_reaction('👀')
        except Exception as e:
            logging.error(f'Failed to react to mention: {e}')

    if isinstance(message.channel, discord.DMChannel) and message.author != bot.user:
        try:
            await message.reply("Hey, the staff team can't read this chat! If you have an issue, make a post in <#1458939338468364562> or send an email to us at support@wiimart.org :)")
        except Exception as e:
            logging.error(f'Failed to reply to DM: {e}')

    await bot.process_commands(message)


if __name__ == "__main__":
    bot.run(token)
