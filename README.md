# WiiMart Discord Bot

<img src="https://wiimart.org/media/branding-bag-no-bg.png" width="100" height="100" align="right" />

This is a Discord bot built using the `discord.py` library that provides functionalities for managing and querying error codes related to a specific service. The bot can respond to commands, check the status of a service, and manage error codes stored in a SQLite database.

## Features

- Query error messages based on error codes.
- Look up fix steps for an error code.
- Add custom error codes and edit fix steps at runtime.
- Set and unset the bot's status.
- Check the status of a service, including whether the Wiimarty Error API is up.
- Contributors (the purple `Contributor` role) and other staff can use `/manage`.
- Uses SQLite for custom error codes, fix steps, and bot settings.
- Uses MySQL for managing friend codes.
- Writes plain-text logs to `Logs/` and removes logs not viewed in 30 days.
- Installs itself as a background service (systemd, OpenRC, runit, or SysV init) with automatic restart.

## Requirements

- Python 3.8 or higher
- `discord.py` library
- `python-dotenv` for environment variable management
- `requests` for making HTTP requests
- SQLite for database management (for error codes)
- MySQL connector for managing friend codes

## Installation

1. **Clone the repository**:
   `git clone https://github.com/WiiMart/WiiMartBot.git`
   `cd WiiMartBot`

2. **Install the required packages**:
   `pip install discord.py python-dotenv requests mysql-connector-python`

3. **Create a `.env` file** in the root directory of your project with the following format:
```
token=your token here 
status="Not Set" 
mqlu=mysqluser 
mqlp=mysqlpassword 
mqld=mysqldb 
mqur=mysqlurl 
mqpo=mysqlport
```

## Usage

1. **Run the bot**:
`python bot.py`

   On a normal launch the bot installs or updates its background service and
   asks for root (via `sudo` or `pkexec`) to do so. The service is configured
   to restart automatically if it crashes. If you want to run the bot in the
   foreground instead (for development or testing), set
   `WIIMARTBOT_NO_SERVICE=1`:

   `WIIMARTBOT_NO_SERVICE=1 python bot.py`

   After installation, check the service with `systemctl status wiimartbot`
   (or `rc-service wiimartbot status`, `sv status wiimartbot`, or
   `/etc/init.d/wiimartbot status`, depending on the init system).

2. **Commands**:
- `/status`: Check the current status of the service and the Wiimarty Error API.
- `/error <error_code>`: Get the error message linked with the specified error code.
- `/solve <error_code>`: Get the saved fix steps for an error code.
- `/manage add <error_code> <message>`: Add a custom error code (requires staff role).
- `/manage edit <error_code> <fix>`: Add or update fix steps for an error code (requires staff role).
- `/manage edit_description <error_code> <description>`: Change the description of an error code, its fix steps stay the same (requires staff role).
- `/manage remove <error_code>`: Remove a custom code and its fix, or remove a built-in code's fix (requires staff role).
- `/manage admin_status set <message> [time]`: Set the admin status shown in `/status` (requires staff role). Optional `time` automatically unsets it later (e.g. `30s`, `15m`, `2h`, `3d`, `1w`, `2mo`, `1y`, `1h 30m`); omit `time` to keep it until manually unset.
- `/manage admin_status unset`: Unset the admin status back to `:person_shrugging: Currently Unset` (requires staff role).
- `/addfc <fc>`: Adds your friend code to the lists of friendcodes.
- `/forceaddfc <user> <fc>`: Adds the users friendcode to the lists of friendcodes (requires Admin role).
- `/getfc <user>`: Gets the friend code of the specified user.

   Staff roles are `Owner`, `Admin`, `Moderators`, `Hoster`, and `Contributor`.

   Commands are rate limited per user: `/status` every 20 seconds, `/error`,
   `/solve`, and `/getfc` every 5 seconds, and the `/manage` and friend-code
   commands every 10 seconds.

## Logs

The bot creates a `Logs/` folder next to `bot.py` and writes plain-text logs
there. Log files that have not been viewed for 30 days are removed
automatically. The log folder is ignored by git.

## Database Management

Built-in error messages live in `errors.py`. Descriptions and fixes are also read from the wmerrorcheck API (`https://api.idkwhereisthis.name/api/wmerrorcheck/error_list.json`, `{"<code>": {"description": ..., "fix": ...}}`, cached for 5 minutes). Lookup order: local custom codes and fixes > remote API > `errors.py`.

Requests to the API send the required `Referer: urn:wiimart:errorcheckapi` header. If the API cannot be reached, `/error`, `/solve`, and the error-management parts of `/manage` reply with:

> Sorry, I couldn't access the Wiimarty error API. Please ping idkwh to resolve this.

`/status`, `/manage admin_status`, and the other non-error commands keep working while the API is down.

The bot creates `errors.db` automatically for runtime data not yet on the API:

- custom error codes added with `/manage add`
- descriptions changed with `/manage edit_description`
- fix steps added or updated with `/manage edit`
- the admin status and optional auto-unset expiration timestamp set with `/manage admin_status set` (persisted on disk so both survive restarts, crashes, and reboots)

Staff add/edit/remove actions also POST to the wmerrorcheck upload endpoint (`UploadSOAP.php`) with the staff member's Discord ID for the whitelist. Both URLs can be overridden with the `WMERROR_LIST_URL` and `WMERROR_UPLOAD_URL` environment variables.

The database is ignored by git (`*.db`).

The MySQL database is to store friend codes from users. It is not automatically populated, a table with usersfc is needed, with 2 collums, one for the userid as varchar of 20 and one for their friend code as fc as a varcahr of 16.

### Error Codes Format

The error codes are defined in the script and can include:
- Standalone codes (e.g., `204013`)
- Ranges (e.g., `204019-204041`), which will be expanded into individual codes.
- Wildcard codes (e.g., `2056XX`), which can match multiple codes.

*WiiMart is not affiliated with Nintendo or any related parties.*

*To contact, please send an email to support@wiimart.org*
