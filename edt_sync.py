#!/usr/bin/env python3
"""Sync a university ADE timetable (ICS feed) into a CalDAV calendar.

- New class      -> event created in the calendar
- Changed class  -> event updated in place
- Removed class  -> event deleted

Configuration is read from a .env file next to this script (see .env.example).
"""

import argparse
import base64
import hashlib
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from icalendar import Calendar, Event

HERE = Path(__file__).resolve().parent
log = logging.getLogger("edt-sync")


# --------------------------------------------------------------------------- config

def load_config():
    load_dotenv(HERE / ".env")

    def req(name):
        value = os.getenv(name)
        if not value:
            raise SystemExit(f"Missing {name} in .env")
        return value

    user = req("CALDAV_USER")
    password = os.getenv("CALDAV_PASSWORD", "")
    if not password:  # fall back to the system keyring (service "edt-sync")
        try:
            import keyring
            password = keyring.get_password("edt-sync", user) or ""
        except Exception as e:
            log.warning("Could not read the password from the keyring: %s", e)
    if not password:
        raise SystemExit(f"No password: set CALDAV_PASSWORD in .env or run "
                         f"'.venv/bin/python -m keyring set edt-sync {user}'")

    state_file = Path(os.getenv("STATE_FILE", "state.json"))
    return {
        "calendar_url": req("CALENDAR_URL"),
        "caldav_url": req("CALDAV_URL"),
        "caldav_user": user,
        "caldav_password": password,
        "interval": int(os.getenv("CHECK_INTERVAL_MINUTES", "30")) * 60,
        "state_file": state_file if state_file.is_absolute() else HERE / state_file,
    }


# --------------------------------------------------------------------------- ADE feed

def to_utc(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):  # all-day event
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    raise ValueError(f"Unexpected date value: {value!r}")


def fetch_events(url):
    """Download the ICS feed and return {uid: event_dict}."""
    req = urllib.request.Request(url, headers={"User-Agent": "edt-sync"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        cal = Calendar.from_ical(resp.read())

    events = {}
    for comp in cal.walk("VEVENT"):
        description = str(comp.get("description", "")).strip()
        ev = {
            "uid": str(comp.get("uid")),
            "summary": str(comp.get("summary", "")).strip(),
            "location": str(comp.get("location", "")).strip(),
            "description": description,
            "start": to_utc(comp.decoded("dtstart")).isoformat(),
            "end": to_utc(comp.decoded("dtend")).isoformat(),
        }
        # ADE appends "(Updated :dd/mm/yyyy hh:mm)" which can change without any
        # real change, so leave it out of the fingerprint.
        fingerprint_desc = re.sub(r"\(Updated\s*:[^)]*\)", "", description).strip()
        ev["hash"] = hashlib.sha256(
            json.dumps([ev["summary"], ev["location"], ev["start"], ev["end"], fingerprint_desc]).encode()
        ).hexdigest()
        events[ev["uid"]] = ev
    return events


def build_ics(ev, sequence):
    cal = Calendar()
    cal.add("prodid", "-//univ-edt-for-lab-cal//EN")
    cal.add("version", "2.0")

    vev = Event()
    vev.add("uid", ev["uid"])
    vev.add("sequence", sequence)
    vev.add("dtstamp", datetime.now(timezone.utc))
    vev.add("dtstart", datetime.fromisoformat(ev["start"]))
    vev.add("dtend", datetime.fromisoformat(ev["end"]))
    vev.add("summary", ev["summary"])
    vev.add("location", ev["location"])
    vev.add("description", ev["description"])
    vev.add("status", "CONFIRMED")
    # Show the slot as busy.
    vev.add("transp", "OPAQUE")
    vev.add("x-microsoft-cdo-busystatus", "BUSY")

    cal.add_component(vev)
    return cal.to_ical().decode()


# --------------------------------------------------------------------------- CalDAV

def caldav_request(cfg, method, uid, body=None):
    """PUT or DELETE one event in the CalDAV calendar collection."""
    url = cfg["caldav_url"].rstrip("/") + "/" + urllib.parse.quote(uid, safe="") + ".ics"
    req = urllib.request.Request(url, data=body.encode() if body else None, method=method)
    req.add_header("User-Agent", "edt-sync")
    if body:
        req.add_header("Content-Type", "text/calendar; charset=utf-8")
    token = base64.b64encode(f"{cfg['caldav_user']}:{cfg['caldav_password']}".encode()).decode()
    req.add_header("Authorization", f"Basic {token}")
    try:
        with urllib.request.urlopen(req, timeout=60):
            pass
    except urllib.error.HTTPError as e:
        if not (method == "DELETE" and e.code == 404):  # already gone is fine
            raise


# --------------------------------------------------------------------------- sync

def load_state(path):
    return json.loads(path.read_text()) if path.exists() else {}


def save_state(path, state):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False))
    tmp.replace(path)


def sync(cfg, dry_run=False):
    state = load_state(cfg["state_file"])
    events = fetch_events(cfg["calendar_url"])
    now = datetime.now(timezone.utc)

    if not events and state:
        log.warning("Feed returned no events; skipping this run to avoid deleting everything")
        return

    def act(action, ev):
        log.info("%s%s %s @ %s", "Would do: " if dry_run else "", action, ev["summary"], ev["start"])
        return not dry_run

    # New or changed classes
    for uid, ev in sorted(events.items(), key=lambda kv: kv[1]["start"]):
        if datetime.fromisoformat(ev["end"]) < now:
            continue  # already over, don't bother
        old = state.get(uid)
        if old and old["hash"] == ev["hash"]:
            continue
        sequence = old["sequence"] + 1 if old else 0
        if act("Updating" if old else "Adding", ev):
            caldav_request(cfg, "PUT", uid, build_ics(ev, sequence))
            state[uid] = {**ev, "sequence": sequence}
            save_state(cfg["state_file"], state)

    # Classes that disappeared from the feed
    for uid in [u for u in state if u not in events]:
        old = state[uid]
        if datetime.fromisoformat(old["end"]) < now:
            # Already over: keep it in the calendar, just forget it.
            if not dry_run:
                del state[uid]
                save_state(cfg["state_file"], state)
        elif act("Deleting", old):
            caldav_request(cfg, "DELETE", uid)
            del state[uid]
            save_state(cfg["state_file"], state)

    # Forget classes that are over
    if not dry_run:
        for uid in [u for u, ev in state.items() if datetime.fromisoformat(ev["end"]) < now]:
            del state[uid]
        save_state(cfg["state_file"], state)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--once", action="store_true", help="run a single check and exit (for cron)")
    parser.add_argument("--dry-run", action="store_true", help="print what would change, change nothing")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    cfg = load_config()

    while True:
        try:
            sync(cfg, dry_run=args.dry_run)
        except Exception:
            log.exception("Sync failed, will retry next time")
        if args.once or args.dry_run:
            break
        time.sleep(cfg["interval"])


if __name__ == "__main__":
    main()
