#!/usr/bin/env python3
"""Watch a university ADE calendar (ICS feed) and email calendar invites.

- New class       -> invite (METHOD:REQUEST)
- Changed class   -> updated invite, same UID + higher SEQUENCE, which replaces
                     the old meeting in your calendar
- Removed class   -> cancellation (METHOD:CANCEL)

Configuration is read from a .env file next to this script (see .env.example).
"""

import argparse
import base64
import hashlib
import json
import logging
import os
import re
import smtplib
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from icalendar import Calendar, Event, vCalAddress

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

    def secret(name, user):
        """Password from .env, or else from the system keyring (service "edt-sync")."""
        value = os.getenv(name)
        if value or not user:
            return value or ""
        try:
            import keyring
            return keyring.get_password("edt-sync", user) or ""
        except Exception as e:
            log.warning("Could not read %s from the keyring: %s", name, e)
            return ""

    state_file = Path(os.getenv("STATE_FILE", "state.json"))
    caldav_url = os.getenv("CALDAV_URL", "")
    # In CalDAV mode no email is sent, so the mail settings are optional.
    mail = os.getenv if caldav_url else req
    return {
        "calendar_url": req("CALENDAR_URL"),
        "caldav_url": caldav_url,
        "caldav_user": os.getenv("CALDAV_USER", ""),
        "caldav_password": secret("CALDAV_PASSWORD", os.getenv("CALDAV_USER")),
        "to_email": mail("TO_EMAIL"),
        "from_email": mail("FROM_EMAIL"),
        "smtp_host": mail("SMTP_HOST"),
        "smtp_port": int(os.getenv("SMTP_PORT", "587")),
        "smtp_user": os.getenv("SMTP_USER", ""),
        "smtp_password": secret("SMTP_PASSWORD", os.getenv("SMTP_USER")),
        "smtp_security": os.getenv("SMTP_SECURITY", "starttls").lower(),  # starttls | ssl | none
        "smtp_verify_cert": os.getenv("SMTP_VERIFY_CERT", "true").lower() == "true",
        "interval": int(os.getenv("CHECK_INTERVAL_MINUTES", "30")) * 60,
        "timezone": ZoneInfo(os.getenv("TIMEZONE", "Europe/Paris")),
        "state_file": state_file if state_file.is_absolute() else HERE / state_file,
    }


# --------------------------------------------------------------------------- calendar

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


def build_ics(cfg, ev, method, sequence):
    """method=REQUEST/CANCEL builds an email invite; method=None builds a plain
    event to store with CalDAV (no METHOD, organizer or attendee)."""
    cal = Calendar()
    cal.add("prodid", "-//univ-edt-for-lab-cal//EN")
    cal.add("version", "2.0")
    if method:
        cal.add("method", method)

    vev = Event()
    vev.add("uid", ev["uid"])
    vev.add("sequence", sequence)
    vev.add("dtstamp", datetime.now(timezone.utc))
    vev.add("dtstart", datetime.fromisoformat(ev["start"]))
    vev.add("dtend", datetime.fromisoformat(ev["end"]))
    vev.add("summary", ev["summary"])
    vev.add("location", ev["location"])
    vev.add("description", ev["description"])
    vev.add("status", "CANCELLED" if method == "CANCEL" else "CONFIRMED")
    # Show the slot as busy, not free or tentative.
    vev.add("transp", "OPAQUE")
    vev.add("x-microsoft-cdo-busystatus", "BUSY")
    vev.add("x-microsoft-cdo-intendedstatus", "BUSY")

    if not method:
        cal.add_component(vev)
        return cal.to_ical().decode()

    organizer = vCalAddress(f"mailto:{cfg['from_email']}")
    organizer.params["cn"] = "EDT sync"
    vev.add("organizer", organizer)

    # Already accepted, and no reply requested.
    attendee = vCalAddress(f"mailto:{cfg['to_email']}")
    attendee.params["role"] = "REQ-PARTICIPANT"
    attendee.params["partstat"] = "ACCEPTED"
    attendee.params["rsvp"] = "FALSE"
    vev.add("attendee", attendee)

    cal.add_component(vev)
    return cal.to_ical().decode()


# --------------------------------------------------------------------------- email

def build_message(cfg, ev, method, sequence, is_update):
    tz = cfg["timezone"]
    start = datetime.fromisoformat(ev["start"]).astimezone(tz)
    end = datetime.fromisoformat(ev["end"]).astimezone(tz)

    prefix = "Cancelled: " if method == "CANCEL" else ("Updated: " if is_update else "")
    when = f"{start:%a %d/%m %H:%M}-{end:%H:%M}"
    subject = f"{prefix}{ev['summary']} - {when}"
    if ev["location"]:
        subject += f" - {ev['location']}"

    body = (
        f"Class:    {ev['summary']}\n"
        f"Room:     {ev['location']}\n"
        f"Start:    {start:%A %d %B %Y %H:%M}\n"
        f"End:      {end:%A %d %B %Y %H:%M}\n"
        f"\n{ev['description']}\n"
    )
    if method == "CANCEL":
        body = "This class was removed from the timetable.\n\n" + body

    ics = build_ics(cfg, ev, method, sequence)

    msg = EmailMessage()
    msg["From"] = cfg["from_email"]
    msg["To"] = cfg["to_email"]
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=cfg["from_email"].split("@")[-1])
    msg.set_content(body)
    msg.add_alternative(ics, subtype="calendar", params={"method": method})
    # Some clients (Outlook) prefer a real .ics attachment as well.
    msg.add_attachment(ics.encode(), maintype="application", subtype="ics", filename="invite.ics")
    return msg


def send(cfg, msg):
    context = ssl.create_default_context()
    if not cfg["smtp_verify_cert"]:  # only for local relays with self-signed certs
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE

    if cfg["smtp_security"] == "ssl":
        server = smtplib.SMTP_SSL(cfg["smtp_host"], cfg["smtp_port"], context=context, timeout=60)
    else:
        server = smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=60)
    with server:
        if cfg["smtp_security"] == "starttls":
            server.starttls(context=context)
        if cfg["smtp_user"]:
            server.login(cfg["smtp_user"], cfg["smtp_password"])
        server.send_message(msg)


# --------------------------------------------------------------------------- caldav

def caldav_request(cfg, method, uid, body=None):
    """PUT or DELETE one event in the CalDAV calendar collection."""
    url = cfg["caldav_url"].rstrip("/") + "/" + urllib.parse.quote(uid, safe="") + ".ics"
    req = urllib.request.Request(url, data=body.encode() if body else None, method=method)
    req.add_header("User-Agent", "edt-sync")
    if body:
        req.add_header("Content-Type", "text/calendar; charset=utf-8")
    if cfg["caldav_user"]:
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
        log.warning("Feed returned no events; skipping this run to avoid cancelling everything")
        return

    def dispatch(ev, method, sequence, is_update):
        if cfg["caldav_url"]:
            action = "Deleting" if method == "CANCEL" else ("Updating" if is_update else "Adding")
            log.info("%s%s %s @ %s", "Would do: " if dry_run else "", action, ev["summary"], ev["start"])
            if not dry_run:
                if method == "CANCEL":
                    caldav_request(cfg, "DELETE", ev["uid"])
                else:
                    caldav_request(cfg, "PUT", ev["uid"], build_ics(cfg, ev, None, sequence))
            return
        msg = build_message(cfg, ev, method, sequence, is_update)
        log.info("%s %s", "Would send" if dry_run else "Sending", msg["Subject"])
        if not dry_run:
            send(cfg, msg)
            time.sleep(1)  # be gentle with the SMTP server

    # New or changed classes
    for uid, ev in sorted(events.items(), key=lambda kv: kv[1]["start"]):
        if datetime.fromisoformat(ev["end"]) < now:
            continue  # already over, don't bother
        old = state.get(uid)
        if old and old["hash"] == ev["hash"]:
            continue
        sequence = old["sequence"] + 1 if old else 0
        dispatch(ev, "REQUEST", sequence, is_update=bool(old))
        if not dry_run:
            state[uid] = {**ev, "sequence": sequence}
            save_state(cfg["state_file"], state)

    # Classes that disappeared from the feed
    for uid in [u for u in state if u not in events]:
        old = state[uid]
        if datetime.fromisoformat(old["end"]) >= now:
            dispatch(old, "CANCEL", old["sequence"] + 1, is_update=True)
        if not dry_run:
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
    parser.add_argument("--dry-run", action="store_true", help="print what would be sent, send nothing")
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
