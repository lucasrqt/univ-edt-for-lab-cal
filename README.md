# univ-edt-for-lab-cal

Sends my university classes to my work calendar.

`edt_sync.py` checks the university ADE timetable feed on a schedule and puts every
class in your work calendar. Each event includes the class name, room, start/end
time and the full ADE description, and is shown as busy.

It has two modes:

- **CalDAV (recommended, e.g. for Zimbra):** the script creates, updates and deletes
  the events in your calendar directly. No email is sent, and nothing needs to be
  accepted.
- **Email invites:** the script emails a calendar invite for each class. Use this
  when your calendar has no CalDAV access.

In email mode:

| What happens in ADE           | What you receive                                                          |
|-------------------------------|---------------------------------------------------------------------------|
| A new class appears           | An invite                                                                 |
| A class changes (room, time…) | An **Updated:** invite that replaces the old meeting (same UID, higher `SEQUENCE`) |
| A class is removed            | A **Cancelled:** message that removes it from your calendar               |
| Nothing changes               | Nothing                                                                   |

In CalDAV mode, the same changes are made directly in your calendar.

Classes that are already over are ignored. The script remembers what it has synced in
`state.json`, so it only acts on changes.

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
| `CALDAV_URL`             | CalDAV calendar URL. If set, CalDAV mode is used and no email is sent | empty        |
| `CALDAV_USER`, `CALDAV_PASSWORD` | CalDAV login                                                | empty          |
| `TO_EMAIL`               | Address that receives the invites (your work email)                | required in email mode |
| `FROM_EMAIL`             | Sender address and meeting organizer                                | required in email mode |
| `SMTP_HOST`              | SMTP server of the `FROM_EMAIL` account                             | required in email mode |
| `SMTP_PORT`              | SMTP port                                                           | `587`          |
| `SMTP_USER`, `SMTP_PASSWORD` | SMTP login                                                      | empty          |
| `SMTP_SECURITY`          | `starttls` (port 587), `ssl` (port 465) or `none`                   | `starttls`     |
| `SMTP_VERIFY_CERT`       | Check the server's TLS certificate                                  | `true`         |
| `CHECK_INTERVAL_MINUTES` | How often to check the feed                                         | `30`           |
| `TIMEZONE`               | Timezone used for the times shown in the email text                 | `Europe/Paris` |
| `STATE_FILE`             | Where the record of sent invites is kept                            | `state.json`   |

### CalDAV with Zimbra (recommended)

For Zimbra, the calendar URL looks like this:

```
CALDAV_URL=https://<your-zimbra-webmail-host>/dav/<you@work.fr>/Calendar/
CALDAV_USER=<you@work.fr>
CALDAV_PASSWORD=<your password>
```

- **The calendar must exist.** The default calendar is called `Calendar` in the URL,
  even if the webmail shows *Calendrier*.
- **Use a separate calendar if you prefer.** Create one in Zimbra (for example
  *Cours*) and use `.../dav/<you@work.fr>/Cours/` instead. That keeps the classes
  separate and easy to hide or delete. They still count as busy.
- **If your login goes through the university SSO page**, the normal password may
  not work for CalDAV. Look in Zimbra's preferences for an application or external
  password.
- **Test first:** a `--dry-run` shows what would be written, and an `--once` run
  writes it.

### Storing passwords in the system keyring

Instead of writing `CALDAV_PASSWORD` or `SMTP_PASSWORD` in `.env`, you can store the
password in the system keyring (GNOME Keyring / KWallet). It is encrypted and
unlocked when you log in.

1. Save the password under the service name `edt-sync` and the same username as in
   `.env`. The command asks for the password, so it doesn't end up in your shell
   history.
   ```bash
   .venv/bin/python -m keyring set edt-sync lroquet      # use your CALDAV_USER / SMTP_USER
   ```
2. Remove the `CALDAV_PASSWORD=` / `SMTP_PASSWORD=` line from `.env`, or leave it
   empty. A password set in `.env` takes priority over the keyring.

The background service can read the keyring because it runs in your desktop session,
where the keyring is unlocked when you log in.

### Email mode: choosing the sending account

- **Send from a different account than `TO_EMAIL`**, for example your student
  university address sending to your work address. The invite then arrives as a
  meeting from someone else, which Zimbra processes normally.
- **Don't send through Proton Mail (Bridge).** Proton rewrites outgoing messages,
  so the invite arrives as a plain email with an `.ics` attachment instead of a
  meeting.
- **Find the SMTP settings** in the sending account's webmail help, or in its mail
  client (IMAP/SMTP) settings page. They are usually port `587` with `starttls` or
  port `465` with `ssl`.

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

## No reply needed, shown as busy (email mode)

Each invite is marked as already accepted (`PARTSTAT=ACCEPTED`), asks for no reply
(`RSVP=FALSE`), and is shown as busy (`TRANSP:OPAQUE`, plus Outlook's
`X-MICROSOFT-CDO-BUSYSTATUS:BUSY` and `X-MICROSOFT-CDO-INTENDEDSTATUS:BUSY`).

Whether a class appears in your calendar before you open the email depends on your
calendar app:
- **Zimbra (e.g. Renater Partage):** in Preferences → Calendar, turn on the option to
  automatically add received appointments to your calendar.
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
