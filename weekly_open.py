"""Friday signup automation, run by .github/workflows/friday-signups.yml.

On the Friday signups open (4:30pm Central run), wait until signups open
(5:00pm Central), then email everyone with "Session 1" checked in the
signup Google Sheet (BCC, one email), and record it in public.announcements
so it is never sent twice. The sheet is read through its "Publish to web" CSV
link, kept in the SIGNUP_SHEET_CSV_URL env var / GitHub secret (not in this
public repo, since the sheet has names and emails).

Dry run (default) prints what would happen and changes nothing:
    python weekly_open.py
    HOOPLA_NOW="2026-12-04 16:30" python weekly_open.py
Real run:
    python weekly_open.py --send

Early signups (organizers etc.) are just rows added to public.signups ahead of
time; this script doesn't touch them.

Needs env vars SIGNUP_SHEET_CSV_URL, SUPABASE_URL, SUPABASE_KEY (secret key),
SENDER_EMAIL, SENDER_PASSWORD (Gmail app password) and EMAIL_ENABLED=true.
"""
import argparse
import csv
import io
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


SESSION_COLUMN = "Session 1"  # sheet column of checkboxes: who gets the email


def sheet_recipients() -> List[str]:
    """Emails of everyone with SESSION_COLUMN checked in the published sheet."""
    import requests

    resp = requests.get(os.environ["SIGNUP_SHEET_CSV_URL"], timeout=30)
    resp.raise_for_status()
    rows = list(csv.DictReader(io.StringIO(resp.content.decode("utf-8-sig"))))
    if not rows or SESSION_COLUMN not in rows[0] or "Email" not in rows[0]:
        raise SystemExit(f"Sheet is missing the 'Email' or '{SESSION_COLUMN}' column; not sending.")
    return sorted({
        r["Email"].strip().lower() for r in rows
        if (r.get(SESSION_COLUMN) or "").strip().upper() == "TRUE" and "@" in (r.get("Email") or "")
    })


USAG_RULES_URL = "https://usagoaltimate.org/full-rule-set"
RULES_DOC_URL = "https://docs.google.com/document/d/1A9NDz113Cw4qZQB8PA5RlyVzL57kmvZgU0tMvcKkz-w/edit?usp=sharing"
WAIVER_URL = "https://drive.google.com/file/d/1CbCuJlXK6deAakxhakcUkkTF7jypE3Np/view?usp=sharing"

H = 'style="background:#cfe2f3;font-weight:bold"'  # section heading highlight


def announcement_text(session) -> (str, str, str):
    """Subject, plain-text body and HTML body of the Friday email."""
    week = app.SESSIONS.index(session) + 1
    day = f"{session.strftime('%A %B')} {session.day}"  # Monday December 7
    subject = f"[Mixed Winter Hoopla] Week {week} Signup and Session Info"
    waiver_html = f'<br>(<a href="{WAIVER_URL}">Link to the blank waiver</a>)' if WAIVER_URL else ""
    waiver_text = f"\nLink to the blank waiver: {WAIVER_URL}" if WAIVER_URL else ""
    html = f"""<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5">
<p>Hello!</p>
<p>Thank you for your interest in Winter Hoopla, Session 1 Mixed.</p>
<p><span {H}>Sign Up Information</span><br>
Here is the link to sign up for Week {week}, {day} from 8:15-10:15pm, indoors at ComEd Rec Center.<br>
<a href="{app.APP_URL}">{app.APP_URL}</a></p>
<p><span {H}>Session Format</span><br>
We play mixed with a 2:2 gender ratio. Each session will start with 15-20 minutes of drills before we move into 15 minute rounds of play. Please arrive a bit early if you want to participate in drills.<br>
Here is a link to the full <a href="{USAG_RULES_URL}">USAG ruleset</a>. If you are interested in seeing a high level goaltimate strategy doc email me and I will share. <a href="{RULES_DOC_URL}">Here is an abbreviated doc covering the most common rules questions we have encountered.</a></p>
<p><span {H}>Waiver</span><br>
Everyone must sign a waiver before participating. You can email us a signed copy before attending or bring a signed copy. We will also have blank copies on-site.{waiver_html}</p>
<p>If you have any questions or suggestions please reach out. If you know anyone who is interested in mixed or single gender hoopla, please tell them to send an email to <a href="mailto:{app.CONTACT_EMAIL}">{app.CONTACT_EMAIL}</a>.</p>
<p>Thanks and hope to see you soon!</p>
<p>Best,<br>Annie</p>
<p>The Hoopla Hooligans,<br>Annie, Graham, and Tuc</p>
{{logo}}
</div>"""
    text = (
        "Hello!\n\n"
        "Thank you for your interest in Winter Hoopla, Session 1 Mixed.\n\n"
        "SIGN UP INFORMATION\n"
        f"Here is the link to sign up for Week {week}, {day} from 8:15-10:15pm, indoors at ComEd Rec Center.\n"
        f"{app.APP_URL}\n\n"
        "SESSION FORMAT\n"
        "We play mixed with a 2:2 gender ratio. Each session will start with 15-20 minutes of drills before "
        "we move into 15 minute rounds of play. Please arrive a bit early if you want to participate in drills.\n"
        f"Full USAG ruleset: {USAG_RULES_URL}\n"
        "If you are interested in seeing a high level goaltimate strategy doc email me and I will share.\n"
        f"Abbreviated doc covering the most common rules questions we have encountered: {RULES_DOC_URL}\n\n"
        "WAIVER\n"
        "Everyone must sign a waiver before participating. You can email us a signed copy before attending "
        f"or bring a signed copy. We will also have blank copies on-site.{waiver_text}\n\n"
        "If you have any questions or suggestions please reach out. If you know anyone who is interested in "
        f"mixed or single gender hoopla, please tell them to send an email to {app.CONTACT_EMAIL}.\n\n"
        "Thanks and hope to see you soon!\n\n"
        "Best,\nAnnie\n\n"
        "The Hoopla Hooligans,\nAnnie, Graham, and Tuc\n"
    )
    return subject, text, html


def send_bcc(recipients: List[str], subject: str, text: str, html: str, to: List[str] = ()) -> None:
    """One email: `to` (default: the sender) visible in To, `recipients` BCC'd."""
    from email.mime.image import MIMEImage
    from email.mime.multipart import MIMEMultipart

    sender = os.environ["SENDER_EMAIL"]
    logo = app.drive_image(app.LOGO_DRIVE_ID)
    html = html.replace(
        "{logo}", '<img src="cid:hoopla-logo" alt="Winter Hoopla" width="140">' if logo else "")

    alt = MIMEMultipart("alternative")
    alt.attach(MIMEText(text, "plain", "utf-8"))
    alt.attach(MIMEText(html, "html", "utf-8"))
    if logo:
        msg = MIMEMultipart("related")
        msg.attach(alt)
        img = MIMEImage(logo)
        img.add_header("Content-ID", "<hoopla-logo>")
        img.add_header("Content-Disposition", "inline", filename="winter-hoopla.png")
        msg.attach(img)
    else:
        msg = alt
    msg["From"] = sender
    to = list(to) or [sender]
    msg["To"] = ", ".join(to)  # recipients are BCC'd so they can't see each other
    msg["Subject"] = subject
    with smtplib.SMTP(app.EMAIL_CONFIG["smtp_server"], app.EMAIL_CONFIG["smtp_port"]) as server:
        server.starttls()
        server.login(sender, os.environ["SENDER_PASSWORD"])
        server.send_message(msg, to_addrs=sorted(set(to + recipients)))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true", help="actually send the email")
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

    already = client.table("announcements").select("*").eq("session_date", session.isoformat()).execute().data
    if already:
        print(f"Announcement for {session} already sent at {already[0]['sent_at']}; not sending again.")
        return 0

    wait = (opens - app.now()).total_seconds()
    if args.send and 0 < wait <= MAX_WAIT.total_seconds():
        print(f"Waiting {wait / 60:.0f} min until signups open...")
        time_mod.sleep(wait)

    recipients = sheet_recipients()  # read after the wait so last-minute sheet edits count
    subject, text, html = announcement_text(session)
    print(f"\nEmail to {len(recipients)} subscriber(s), BCC:\nSubject: {subject}\n\n{text}\n")
    if not args.send:
        print("Dry run: nothing was changed or sent. Use --send to do it for real.")
        return 0
    if not recipients:
        print(f"Nobody has {SESSION_COLUMN} checked in the sheet; nothing sent.")
        return 0
    send_bcc(recipients, subject, text, html)
    client.table("announcements").insert({"session_date": session.isoformat(),
                                          "recipients": len(recipients)}).execute()
    print("Sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
