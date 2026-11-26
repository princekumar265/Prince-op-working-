# RGX FREE FIRE LIKES BOT

A standalone asynchronous Telegram bot using Python 3.10+, python-telegram-bot, HTTPX, and SQLite.

## Features

- Inline navigation and Free Fire region picker
- UID validation and confirmation before submitting
- API response parsing for common fields including `PlayerNickname`,
  `LikesbeforeCommand`, `LikesafterCommand`, and `LikesGivenByAPI`
- User profile, recent request history, public bot statistics, available regions
- Admin-only panel, user list, request logs, broadcast, maintenance toggle
- SQLite persistence, timeout handling, duplicate in-flight protection
- Does **not** treat HTTP 200 alone as API success

## Configure

Open `app.py` and edit only:

```python
BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN"
ADMIN_ID = 123456789  # your numeric Telegram ID
```

The API URL, method, regions, and API key are preconfigured as requested.
Do not publish your bot token or API key. If a key has been exposed, rotate it.

## Install locally (Windows / Linux / Android hosting shell)

Python 3.10 or newer is required.

```bash
python -m venv .venv
```

Activate the environment:

Windows:
```bash
.venv\Scripts\activate
```

Linux / macOS:
```bash
source .venv/bin/activate
```

Install dependencies and start:

```bash
pip install -r requirements.txt
python app.py
```

The bot uses long polling. Keep the process running for the bot to remain online.

## Hosting

Use a Python worker/background service that supports long-running processes.

- Build/install command: `pip install -r requirements.txt`
- Start command: `python app.py`
- Set Python runtime to 3.10+
- Add a persistent disk/volume if the host provides one, and store
  `rgx_likes_bot.sqlite3` on it. Without persistent storage, the database
  may be lost when the host restarts or redeploys.
- Do not run multiple polling instances with the same Telegram bot token.

For production, use the host's secret/environment-variable manager for credentials.
This starter version intentionally keeps the two requested settings in the source
file so they can be edited directly.

## API response compatibility

The endpoint configured in this project is:
`https://apijejn-jsjs.vercel.app/like`

The request is sent as GET with `uid`, `region`, and `key`.

The bot searches nested JSON for common field names:
- Player name: `PlayerNickname`, `player_name`, `nickname`, `name`
- Before likes: `LikesbeforeCommand`, `before_likes`, `likes_before`, `before`
- After likes: `LikesafterCommand`, `after_likes`, `likes_after`, `after`
- Likes sent: `LikesGivenByAPI`, `likes_sent`, `likes_given`, `sent`

Success is accepted only when the JSON contains an explicit success-like
status (`success`, `ok`, `true`, `1`, etc.) and the HTTP response is successful.
If your API uses a different success field or value, update `response_success()`
after checking a real sample JSON response. Unknown responses are marked
FAILED / UNCONFIRMED; no likes are fabricated.

## Admin functions

The Telegram ID configured in `ADMIN_ID` is the only admin.
Use `/admin` or the Admin Panel button.

Current user management is a read-only list of the latest 30 users. The bot does
not implement blocking/unblocking users because no blocklist workflow was specified.

## Database

SQLite file: `rgx_likes_bot.sqlite3`

Tables:
- `users`
- `requests`
- `settings`

Back up this file if you need to preserve user history.

## Notes

- The third-party API controls whether likes are actually delivered.
- This bot cannot guarantee endpoint uptime or API behavior.
- Support button currently directs users to the bot administrator; configure a
  public support username/link if you have one.
