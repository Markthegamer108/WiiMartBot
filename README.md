# WiiMart Discord Bot

<img src="https://wiimart.org/media/branding-bag-no-bg.png" width="100" height="100" align="right" />

This is a Discord bot built using the `discord.py` library that provides functionalities for managing and querying error codes related to a specific service. The bot can respond to commands, check the status of a service, and manage error codes stored in a SQLite database.

## Features

- Query error messages based on error codes.
- Look up fix steps for an error code.
- Add custom error codes and edit fix steps at runtime.
- Set and unset the bot's status.
- Check the status of a service.
- Uses SQLite for custom error codes and fix steps.
- Uses MySQL for managing friend codes.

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

2. **Commands**:
- `/status`: Check the current status of the service.
- `/setstatus <status>`: Set the current status of the bot (requires Admin role).
- `/unsetstatus`: Unset the current status of the bot (requires Admin role).
- `/error <error_code>`: Get the error message linked with the specified error code.
- `/solve <error_code>`: Get the saved fix steps for an error code.
- `/manage add <error_code> <message>`: Add a custom error code (requires staff role).
- `/manage edit <error_code> <fix>`: Add or update fix steps for an error code (requires staff role).
- `/manage remove <error_code>`: Remove a custom code and its fix, or remove a built-in code's fix (requires staff role).- `/addfc <fc>`: Adds your friend code to the lists of friendcodes.
- `/forceaddfc <user> <fc>`: Adds the users friendcode to the lists of friendcodes (requires Admin role).
- `/getfc <user>`: Gets the friend code of the specified user.

## Database Management

Built-in error messages live in `errors.py`. Descriptions and fixes are also read from the wmerrorcheck API (`https://api.idkwhereisthis.name/api/wmerrorcheck/error_list.json`, `{"<code>": {"description": ..., "fix": ...}}`, cached for 5 minutes). Lookup order: local custom codes and fixes > remote API > `errors.py`. If the API is unreachable, the bot falls back to local and built-in data.

The bot creates `errors.db` automatically for runtime data not yet on the API:

- custom error codes added with `/manage add`
- fix steps added or updated with `/manage edit`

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
