# univ-edt-for-lab-cal

Puts my university classes in my work calendar.

`edt_sync.py` checks the university ADE timetable feed on a schedule and writes every
class into a CalDAV calendar, for example Zimbra. Each event includes the class name,
room, start/end time and the full ADE description, and is shown as busy. No email or
invite is involved, so there is nothing to accept.

| What happens in ADE           | What happens in your calendar |
|-------------------------------|-------------------------------|
| A new class appears           | The event is created          |
| A class changes (room, time…) | The event is updated in place |
| A class is removed            | The event is deleted          |
| Nothing changes               | Nothing                       |

Classes that are already over are skipped and left untouched in your calendar. The
script records what it has synced in `state.json`, so it only acts on changes.

## Setup

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
<editor> .env    # replace <editor> with your editor: code, emacs, gedit, vim, nvim, hx…
```

### `.env` settings

| Variable                 | Description                                                | Default      |
|--------------------------|------------------------------------------------------------|--------------|
| `CALENDAR_URL`           | ADE `.shu` / ICS feed link                                 | required     |
| `CALDAV_URL`             | CalDAV URL of the calendar to write to                     | required     |
| `CALDAV_USER`            | CalDAV login                                               | required     |
| `CALDAV_PASSWORD`        | CalDAV password. Leave empty to use the keyring (below)    | empty        |
| `CHECK_INTERVAL_MINUTES` | How often to check the feed                                | `30`         |
| `STATE_FILE`             | Where the record of synced classes is kept                 | `state.json` |

### Getting the ADE `.shu` link (Université de Rennes)

1. Go to <https://planning.univ-rennes.fr/direct/myplanning.jsp> and log in with
   your UR teacher account.
2. Click the **export** button in ADE: the second button in the bottom-left corner,
   in the *Options* box.
3. A popup opens. Select the dates to export: from **1 September** to **1 July**.
4. Once the date range is selected, click **Generate**. Leave the default calendar
   options.
5. Copy the `.shu` link and put it in `.env` as `CALENDAR_URL`.

The link only covers the dates you selected. Generate a new one at the start of
each academic year.

### Finding your CalDAV URL (Zimbra)

For Zimbra the URL looks like this, with `@` written as `%40`:

```
CALDAV_URL=https://<zimbra-host>/dav/<you%40work.fr>/Calendar/
```

- **Default calendar:** it is called `Calendar` in the URL, even if the webmail shows
  *Calendrier*.
- **Separate calendar:** create one in Zimbra (for example *Cours*) and use
  `.../Cours/`. That makes the classes easy to hide or delete, and they still count
  as busy.
- **Copy it from Thunderbird:** if Thunderbird already shows your work calendar, the
  URL is in the calendar's *Properties* → *Location*. Your login is the same one
  Thunderbird uses.

### Storing the password in the system keyring (recommended)

Instead of writing the password in `.env`, store it in the system keyring
(GNOME Keyring / KWallet). It is encrypted and unlocked when you log in.

1. Save the password under the service name `edt-sync`, with your `CALDAV_USER` as
   the username. The command asks for the password, so it doesn't end up in your
   shell history.
   ```bash
   .venv/bin/python -m keyring set edt-sync <CALDAV_USER>
   ```
2. Leave `CALDAV_PASSWORD=` empty in `.env`. If it is set, it takes priority over
   the keyring.
3. Optionally, make `.env` readable only by you: `chmod 600 .env`.

**Changing the password later:** run the `keyring set` command again. To check what
is stored: `.venv/bin/python -m keyring get edt-sync <CALDAV_USER>`.

The background service below can read the keyring because it runs in your desktop
session, where the keyring is unlocked when you log in.

## Usage

```bash
# Show what would change. The calendar and state.json are not modified.
.venv/bin/python edt_sync.py --dry-run

# Run one check and exit
.venv/bin/python edt_sync.py --once

# Keep running and check every CHECK_INTERVAL_MINUTES
.venv/bin/python edt_sync.py
```

**First run:** it adds every upcoming class.

**Changing `CALDAV_URL`, or forcing a full re-sync:** delete `state.json` first.
Otherwise the script thinks the classes are already there. Events are written by UID,
so re-syncing updates existing events instead of creating duplicates.

## Running in the background (systemd user service)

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

## Troubleshooting

- **`401 Unauthorized`:** the login or password is wrong, or the keyring entry is
  missing. Check `CALDAV_USER`, and run the `keyring get` command above.
- **`404 Not Found`:** the calendar in `CALDAV_URL` doesn't exist. Check the calendar
  name and the `%40`.
- **Feed can't be downloaded:** the script logs the error and tries again at the
  next check. If the feed comes back empty, it skips that run so it doesn't delete
  every class.
- **The `(Updated : …)` line:** ADE adds it to each class's description. It is
  ignored when checking for changes, so a timestamp change alone doesn't rewrite an
  event.
- **Files kept out of git:** `.env` and `state.json` are listed in `.gitignore`.
