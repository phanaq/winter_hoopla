"""Friday signup automation, run by .github/workflows/friday-signups.yml.

On the Friday signups open (4:30pm Central run):
  1. Pre-sign everyone in public.mailing_list with auto_signup set (mmp/wmp)
     for next Monday, so they hold the first spots. Each gets the usual
     "You're in" email.
  2. Wait until signups open (5:00pm Central), then email everyone in
     public.mailing_list with subscribed = true (BCC, one email), and record it
     in public.announcements so it is never sent twice.

Dry run (default) prints what would happen and changes nothing:
    python weekly_open.py
    HOOPLA_NOW="2026-12-04 16:30" python weekly_open.py
Real run:
    python weekly_open.py --send

Needs env vars SUPABASE_URL, SUPABASE_KEY (secret key), SENDER_EMAIL,
SENDER_PASSWORD (Gmail app password) and EMAIL_ENABLED=true.
"""
import argparse
import os
import smtplib
import sys
import time as time_mod
from datetime import datetime, timedelta
from email.mime.text import MIMEText
from typing import Dict, List

import app  # signup app: schedule, roster rules and email text live there

MAX_WAIT = timedelta(hours=2)  # never sleep longer than this for 5pm


def db():
    from supabase import create_client

    return create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_KEY"])


def announcement_text(session) -> (str, str):
    week = app.SESSIONS.index(session) + 1
    subject = f"Winter Hoopla signups are open for {app.fmt_day(session)}"
    body = (
        "Hi all,\n\n"
        f"Signups for Week {week} of Mixed Winter Hoopla are now open!\n\n"
        f"{app.session_details(session)}\n"
        f"Spots: {app.spots_for(session, 'mmp')} MMP and {app.spots_for(session, 'wmp')} WMP, "
        "first come, first served.\n\n"
        f"Sign up here: {app.APP_URL}\n\n"
        f"Payment is {app.PRICE} per night (sliding scale $10-30) by Zelle ID: {app.ZELLE_CONTACT} "
        "or cash at the field. Please use the Zelle ID or QR code, not an email address.\n\n"
        "If you sign up and can't make it, please remove yourself as soon as you can so someone "
        "on the waitlist can play.\n\n"
        "See you Monday!\n- Annie\n\n"
        f"(Want off this list? Reply to {app.CONTACT_EMAIL}.)"
    )
    return subject, body


def send_bcc(recipients: List[str], subject: str, body: str) -> None:
    sender = os.environ["SENDER_EMAIL"]
    msg = MIMEText(body, "plain")
    msg["From"] = sender
    msg["To"] = sender  # recipients are BCC'd so they can't see each other
    msg["Subject"] = subject
    with smtplib.SMTP(app.EMAIL_CONFIG["smtp_server"], app.EMAIL_CONFIG["smtp_port"]) as server:
        server.starttls()
        server.login(sender, os.environ["SENDER_PASSWORD"])
        server.send_message(msg, to_addrs=[sender] + recipients)


def presign(client, session, people: List[Dict], send: bool) -> None:
    active = (
        client.table("signups").select("email").eq("session_date", session.isoformat())
        .is_("cancelled_at", "null").execute().data or []
    )
    taken = {r["email"].lower() for r in active}
    for p in people:
        if p["email"] in taken:
            print(f"  already signed up: {p['name']}")
            continue
        row = {"session_date": session.isoformat(), "name": p["name"], "email": p["email"],
               "gender_match": p["auto_signup"], "payment_method": None}
        if not send:
            print(f"  would sign up: {p['name']} ({p['auto_signup'].upper()})")
            continue
        try:
            client.table("signups").insert(row).execute()
        except Exception as e:  # e.g. they signed up themselves a moment ago
            print(f"  skipped {p['name']}: {e}")
            continue
        print(f"  signed up: {p['name']} ({p['auto_signup'].upper()})")
        app.email_status(row, session, on_roster=True)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true", help="actually sign people up and send email")
    parser.add_argument("--any-day", action="store_true", help="run even if today isn't the opening day")
    args = parser.parse_args()

    at = app.now()
    session = app.current_session(at)
    if session is None:
        print("Season is over; nothing to do.")
        return 0
    opens = app.signup_opens_at(session)
    if opens.date() != at.date() and not args.any_day:
        print(f"Signups for {session} open {opens:%a %b %d %I:%M%p}, not today; nothing to do.")
        return 0
    print(f"Next session: {session} (signups open {opens:%a %b %d %I:%M%p %Z})")

    client = db()
    people = client.table("mailing_list").select("*").execute().data or []
    auto = [p for p in people if p.get("auto_signup")]
    recipients = sorted({p["email"] for p in people if p.get("subscribed")})

    print(f"Pre-signing {len(auto)} player(s):")
    presign(client, session, auto, args.send)

    already = client.table("announcements").select("*").eq("session_date", session.isoformat()).execute().data
    if already:
        print(f"Announcement for {session} already sent at {already[0]['sent_at']}; not sending again.")
        return 0

    wait = (opens - app.now()).total_seconds()
    if args.send and 0 < wait <= MAX_WAIT.total_seconds():
        print(f"Waiting {wait / 60:.0f} min until signups open...")
        time_mod.sleep(wait)

    subject, body = announcement_text(session)
    print(f"\nEmail to {len(recipients)} subscriber(s), BCC:\nSubject: {subject}\n\n{body}\n")
    if not args.send:
        print("Dry run: nothing was changed or sent. Use --send to do it for real.")
        return 0
    if not recipients:
        print("Mailing list is empty; nothing sent.")
        return 0
    send_bcc(recipients, subject, body)
    client.table("announcements").insert({"session_date": session.isoformat(),
                                          "recipients": len(recipients)}).execute()
    print("Sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
