# univ-edt-for-lab-cal

Sends my university classes to my work calendar.

`edt_sync.py` checks the university ADE timetable feed on a schedule and emails a
calendar invite for every class. Each invite includes the class name, room, start/end
time and the full ADE description.

| What happens in ADE           | What you receive                                                          |
|-------------------------------|---------------------------------------------------------------------------|
| A new class appears           | An invite                                                                 |
| A class changes (room, time…) | An **Updated:** invite that replaces the old meeting (same UID, higher `SEQUENCE`) |
| A class is removed            | A **Cancelled:** message that removes it from your calendar               |
| Nothing changes               | Nothing                                                                   |

Classes that are already over are ignored. The script remembers what it has sent in
`state.json`, so it only emails you about changes.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
$EDITOR .env          # set your emails and SMTP settings
```

### `.env` settings

| Variable                 | Description                                                         | Default        |
|--------------------------|---------------------------------------------------------------------|----------------|
| `CALENDAR_URL`           | ADE `.shu` / ICS feed link                                          | required       |
| `TO_EMAIL`               | Address that receives the invites (your work email)                | required       |
| `FROM_EMAIL`             | Sender address (and meeting organizer)                              | required       |
| `SMTP_HOST`, `SMTP_PORT` | SMTP server                                                         | `127.0.0.1`, `1025` (Proton Bridge) |
| `SMTP_USER`, `SMTP_PASSWORD` | SMTP login                                                      | empty          |
| `SMTP_SECURITY`          | `starttls`, `ssl` or `none`                                         | `starttls`     |
| `SMTP_VERIFY_CERT`       | Check the server's TLS certificate (`false` for Bridge)             | `false`        |
| `CHECK_INTERVAL_MINUTES` | How often to check the feed                                         | `30`           |
| `TIMEZONE`               | Timezone used for the times shown in the email text                 | `Europe/Paris` |
| `STATE_FILE`             | Where the record of sent invites is kept                            | `state.json`   |

### Sending with Proton Mail

Proton doesn't have a public API for sending mail. The supported way for a script to
send through Proton is **[Proton Mail Bridge](https://proton.me/mail/bridge)**, which
needs a paid Proton plan:

1. Install Bridge, sign in, and keep it running. It runs a local SMTP server.
2. In Bridge, open your account's **mailbox details** (SMTP settings). Copy the
   host (`127.0.0.1`), port (usually `1025`), username and the **Bridge password**.
   This is not your Proton account password.
3. Put those values in `.env`. Keep `SMTP_SECURITY=starttls` and
   `SMTP_VERIFY_CERT=false`, because Bridge uses a self-signed certificate.

**Other option: your university or work SMTP server.** If you have SMTP access
there, set `SMTP_HOST`, `SMTP_PORT` (`587` with `starttls`, or `465` with `ssl`),
your credentials, `FROM_EMAIL`, and `SMTP_VERIFY_CERT=true`. Bridge is not needed.

## Usage

```bash
# Show what would be sent. Nothing is emailed and state.json is not changed.
.venv/bin/python edt_sync.py --dry-run

# Run one check and exit (useful for cron)
.venv/bin/python edt_sync.py --once

# Keep running and check every CHECK_INTERVAL_MINUTES
.venv/bin/python edt_sync.py
```

The first real run sends one invite for each upcoming class. That was about 30 at the
time of writing. To start over and receive every invite again, delete `state.json`.

## Running in the background

### systemd user service (recommended on Linux)

Create `~/.config/systemd/user/edt-sync.service`, changing the paths to match where
you cloned the repo:

```ini
[Unit]
Description=Sync university timetable to work calendar
After=network-online.target

[Service]
WorkingDirectory=/home/lucas/Documents/git_repos/univ-edt-for-lab-cal
ExecStart=/home/lucas/Documents/git_repos/univ-edt-for-lab-cal/.venv/bin/python edt_sync.py
Restart=on-failure
RestartSec=60

[Install]
WantedBy=default.target
```

Then:

```bash
systemctl --user daemon-reload
systemctl --user enable --now edt-sync
journalctl --user -u edt-sync -f     # follow the logs
```

### Or cron

```cron
*/30 * * * * cd /home/lucas/Documents/git_repos/univ-edt-for-lab-cal && .venv/bin/python edt_sync.py --once >> edt-sync.log 2>&1
```

## No reply needed, shown as busy

Each invite is marked as already accepted (`PARTSTAT=ACCEPTED`), asks for no reply
(`RSVP=FALSE`), and is shown as busy (`TRANSP:OPAQUE`, plus Outlook's
`X-MICROSOFT-CDO-BUSYSTATUS:BUSY` and `X-MICROSOFT-CDO-INTENDEDSTATUS:BUSY`).

Whether a class appears in your calendar before you open the email depends on your
calendar app:
- **Outlook / Exchange:** usually adds incoming invites on its own. To make sure they
  are accepted automatically, add a mail rule for messages from `FROM_EMAIL`, or turn
  on auto-accept in the calendar settings.
- **Google Calendar:** in Settings → Event settings → *Add invitations to my
  calendar*, choose *From everyone*.

## Notes

- If the feed can't be downloaded, the script logs the error and tries again at the
  next check. If the feed comes back empty, the script skips that run so it doesn't
  cancel every class.
- ADE adds an `(Updated : …)` line to each class's description. The script ignores
  that line when checking for changes, so a timestamp change alone doesn't trigger a
  new invite.
- `.env` and `state.json` are listed in `.gitignore`.
