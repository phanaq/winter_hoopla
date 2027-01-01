"""Scheduled Session 2 emails, run by .github/workflows/reminders.yml.

    tuesday    morning of a session: everyone with a spot that night
    wednesday  the whole list: signups are open for next Tuesday
    friday     after results are published, only if spots are left: the whole list, except people
               already signed up that night

The whole list = people with "Session 2" ticked in the signup Google Sheet, plus anyone signed up for a
Session 2 night, minus anyone with "No emails" ticked (that column is optional). The sheet is read
through its "Publish to web" CSV link, kept in the SIGNUP_SHEET_CSV_URL secret.

    python reminders.py wednesday             # dry run: prints the email and how many would get it
    python reminders.py wednesday --preview   # sends one copy to the sender's own inbox
    python reminders.py auto --send           # what the schedule runs: today's email, for real

This repo and its Action logs are public: never print names, email addresses or raw errors.
"""
import argparse
import csv
import io
import os
import smtplib
import sys
from datetime import date, datetime, timedelta
from email.mime.text import MIMEText
from typing import Dict, List, NamedTuple, Optional, Set

import app  # the signup site: schedule, roster rules and payment text live there

SENT = "sent_emails"
SHEET_COLUMN, OPT_OUT_COLUMN = "Session 2", "No emails"
BATCH = 90  # Gmail allows 100 recipients per message
KINDS = {1: "tuesday", 2: "wednesday", 4: "friday", 5: "friday"}  # by weekday; Saturday catches late results
LIST_FOOTER = "Don't want these emails? Reply and we'll take you off the list."


class Mail(NamedTuple):
    subject: str
    body: str
    to: Set[str]


class Problem(Exception):
    """Something the organizer should fix. The message is safe to print in public logs."""


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------
def fetch_sheet() -> str:
    import requests

    resp = requests.get(os.environ["SIGNUP_SHEET_CSV_URL"], timeout=30)
    resp.raise_for_status()
    return resp.content.decode("utf-8-sig")


def whole_list(signup_emails: Set[str]) -> Set[str]:
    rows = list(csv.DictReader(io.StringIO(fetch_sheet())))
    for column in ("Email", SHEET_COLUMN):
        if not rows or column not in rows[0]:
            raise Problem(f"The signup sheet has no '{column}' column, so nothing was sent.")

    def ticked(column: str) -> Set[str]:
        return {r["Email"].strip().lower() for r in rows
                if (r.get(column) or "").strip().upper() == "TRUE" and "@" in (r["Email"] or "")}

    return (ticked(SHEET_COLUMN) | signup_emails) - ticked(OPT_OUT_COLUMN)


def already_sent(kind: str, night: date) -> Set[str]:
    data = app.get_db().table(SENT).select("email").eq("kind", kind).eq("night", night.isoformat()).execute().data
    return {r["email"] for r in data or []}


def record_sent(kind: str, night: date, emails: List[str]) -> None:
    app.get_db().table(SENT).upsert(
        [{"kind": kind, "night": night.isoformat(), "email": e} for e in emails]).execute()


# ---------------------------------------------------------------------------
# The emails
# ---------------------------------------------------------------------------
def emails_of(rows: List[Dict]) -> Set[str]:
    return {r["email"].strip().lower() for r in rows}


def session_lines(games: List["app.Game"]) -> str:
    return "\n".join(f"- {app.GENDER_LABELS[g.side]}: {g.time_label}" for g in games)


def tuesday(games, rows, preview: bool) -> List[Mail]:
    """One email per session, to the people with a spot in it."""
    out = []
    for g in games:
        if not g.published_at and not preview:
            print(f"{app.GENDER_LABELS[g.side]}: results aren't published, so nobody has a spot to be reminded about.")
            continue
        roster, _ = app.build_roster(rows[g.key], g)
        side = app.GENDER_LABELS[g.side]
        out.append(Mail(
            f"Winter Hoopla - Reminder: you're playing tonight, {app.fmt_day(g.date)}",
            "Hi,\n\n"
            f"Quick reminder that you have a spot in the {side} session tonight, {app.fmt_day(g.date)}.\n\n"
            f"Time: {g.time_label}\nLocation: {app.LOCATION}\n\n"
            f"{app.pickup_text(g.date)}"
            f"If you can't make it, please remove yourself at {app.APP_URL} as soon as you can so the next person "
            "on the waitlist gets your spot.\n\n"
            "Please bring a light, a dark, and water. Molded plastic or turf cleats are fine.\n\n"
            f"If you haven't paid yet: {app.payment_options_text()}\n"
            f"{app.waiver_text()}\n"
            f"See you tonight!\n{app.SIGN_OFF}",
            emails_of(roster)))
    return out


def wednesday(games, rows, everyone) -> List[Mail]:
    g = games[0]
    closes = app.fmt_dt(min(x.closes_at for x in games))
    return [Mail(
        f"Winter Hoopla - Lottery signups are open for {app.fmt_day(g.date)}",
        "Hi,\n\n"
        f"Lottery signups are open for Winter Hoopla on {app.fmt_day(g.date)} at {app.LOCATION}:\n"
        f"{session_lines(games)}\n\n"
        f"Sign up by {closes}: {app.APP_URL}\n\n"
        "On Friday afternoon we'll email everyone who entered to say whether they have a spot or are on the "
        "waitlist. When you sign up has no bearing on your chances. You can sign up for later weeks too.\n\n"
        "Already signed up? You're all set. If your plans have changed, please remove yourself at the same link.\n\n"
        f"{app.SIGN_OFF}\n\n{LIST_FOOTER}",
        everyone)]


def friday(games, rows, everyone, preview: bool) -> List[Mail]:
    if not preview and not all(g.published_at for g in games):
        raise Problem("Results aren't published for both sessions yet. Publish them in the admin app; "
                      "the next scheduled run will check for open spots again.")
    left = [(g, g.spots - len(app.build_roster(rows[g.key], g)[0])) for g in games]
    left = [(g, n) for g, n in left if n > 0]
    if not left:
        print("Both sessions are full, so there's nothing to send.")
        return []
    g = games[0]
    count = lambda n: f"{n} spot{'' if n == 1 else 's'}"
    summary = " and ".join(f"{count(n)} in {app.GENDER_LABELS[x.side]}" for x, n in left)
    signed_up = set().union(*(emails_of(rows[x.key]) for x in games))  # playing or waitlisted that night
    return [Mail(
        f"Winter Hoopla - {summary} still open for {app.fmt_day(g.date)}",
        "Hi,\n\n"
        f"The lottery has run for {app.fmt_day(g.date)} and there's still room to play:\n"
        + "\n".join(f"- {app.GENDER_LABELS[x.side]}, {x.time_label}: {count(n)} open" for x, n in left)
        + f"\n\nSpots are first come, first served now. Sign up here: {app.APP_URL}\n\n"
        f"Location: {app.LOCATION}\n\n"
        f"{app.SIGN_OFF}\n\n{LIST_FOOTER}",
        everyone - signed_up)]


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------
def deliver(mails: List[Mail], kind: str, night: date) -> None:
    """BCC each email in batches, recording each batch as it goes out."""
    cfg = app.EMAIL_CONFIG
    done = already_sent(kind, night)
    for mail in mails:
        todo = sorted(mail.to - done)
        for i in range(0, len(todo), BATCH):
            batch = todo[i:i + BATCH]
            send(mail.subject, mail.body, [cfg["sender_email"]] + batch)
            record_sent(kind, night, batch)
            done |= set(batch)
        print(f"Sent to {len(todo)} people ({len(mail.to) - len(todo)} already had it).")


def send(subject: str, body: str, recipients: List[str]) -> None:
    cfg = app.EMAIL_CONFIG
    msg = MIMEText(body, "plain", "utf-8")
    msg["From"] = msg["To"] = cfg["sender_email"]  # everyone else is BCC'd
    msg["Subject"] = subject
    if cfg["test_recipient"]:  # testing: nothing reaches players
        recipients = [cfg["test_recipient"]]
    with smtplib.SMTP(cfg["smtp_server"], cfg["smtp_port"]) as server:
        server.starttls()
        server.login(cfg["sender_email"], cfg["sender_password"])
        server.send_message(msg, to_addrs=recipients)


def pick_night(kind: str, games, at: datetime, preview: bool) -> Optional[date]:
    """The night this email is about, or None if it isn't due now."""
    today = at.date()
    if preview:
        return min((g.date for g in games if g.date >= today), default=None)
    if kind == "tuesday":
        return today if at.hour < 17 and any(g.date == today for g in games) else None
    if KINDS.get(at.weekday()) != kind:
        return None
    night = min((g.date for g in games if g.date > today), default=None)
    if night is None or night - today > timedelta(days=6):
        return None
    closes = max(g.closes_at for g in games if g.date == night)
    return night if (at < closes) == (kind == "wednesday") else None


def run(kind: str, send_it: bool = False, preview: bool = False) -> None:
    at = app.now()
    if kind == "auto":
        kind = KINDS.get(at.weekday(), "")
    all_games = sorted(app.load_games(), key=lambda g: g.sort_key)
    night = pick_night(kind, all_games, at, preview or not send_it)
    if not kind or night is None:
        print("No email is due now.")
        return
    games = [g for g in all_games if g.date == night]
    rows = app.load_all_rows(all_games)
    if kind == "tuesday":
        mails = tuesday(games, rows, not send_it)
    else:
        everyone = whole_list(set().union(*(emails_of(r) for r in rows.values())))
        mails = wednesday(games, rows, everyone) if kind == "wednesday" else friday(games, rows, everyone, not send_it)

    for m in mails:
        print(f"\n{len(m.to)} recipients\nSubject: {m.subject}\n\n{m.body}\n")
        if preview:
            send(f"[PREVIEW] {m.subject}", m.body, [app.EMAIL_CONFIG["sender_email"]])
    if preview:
        print("Preview sent to the sender's own inbox only.")
    elif send_it:
        deliver(mails, kind, night)
    else:
        print("Dry run: nothing was sent.")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=["auto", "tuesday", "wednesday", "friday"])
    how = parser.add_mutually_exclusive_group()
    how.add_argument("--send", action="store_true", help="email the real recipients")
    how.add_argument("--preview", action="store_true", help="send one copy to the sender's own inbox")
    args = parser.parse_args()
    try:
        run(args.kind, args.send, args.preview)
    except Problem as e:
        print(e)
        return 1
    except Exception as e:  # the text of an error can include email addresses, and these logs are public
        print(f"Stopped by an error: {type(e).__name__}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
