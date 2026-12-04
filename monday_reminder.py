"""Monday reminder, run by .github/workflows/monday-reminder.yml.

On a session Monday (11:30am Central run), wait until noon, then send one
"Reminder - Hoopla tonight!" email: organizers on tonight's roster in To,
everyone else with a roster spot BCC'd (waitlisted players aren't emailed).

Organizers come from the ORGANIZERS env var / GitHub secret (kept out of this
public repo), in the order to list them:
    ORGANIZERS="Annie=a@example.com, Sean=s@example.com, Tuc=t@example.com, Graham=g@example.com"
An organizer counts as attending when they have a roster spot in public.signups.

Dry run (default) prints the email and sends nothing:
    python monday_reminder.py
    HOOPLA_NOW="2026-12-07 11:30" python monday_reminder.py
Real run:
    python monday_reminder.py --send

Also needs SUPABASE_URL, SUPABASE_KEY, SENDER_EMAIL, SENDER_PASSWORD, EMAIL_ENABLED=true.
"""
import argparse
import os
import sys
import time as time_mod
from datetime import datetime, time, timedelta
from typing import List, Tuple

import app
from weekly_open import send_bcc

SEND_AT = time(12, 0)  # noon Central
MAX_WAIT = timedelta(hours=2)


def organizers() -> List[Tuple[str, str]]:
    """[(nickname, email)] from ORGANIZERS="Annie=a@x.com, Sean=s@x.com"."""
    out = []
    for part in os.environ.get("ORGANIZERS", "").split(","):
        if "=" in part:
            nick, email = part.split("=", 1)
            out.append((nick.strip(), email.strip().lower()))
    return out


def join(names: List[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def organizer_line(here: List[str], away: List[str]) -> str:
    if not here:
        return "No organizers will be there today."
    line = f"Organizers attending today: {join(here)} (cced)"
    if away:
        line += f", {join(away)} will not be there"
    return line + "."


def reminder_text(session, here: List[str], away: List[str]) -> Tuple[str, str, str]:
    subject = "Reminder - Hoopla tonight!"
    day = f"{session.strftime('%A, %B')} {session.day}"  # Monday, December 7
    paras = [
        f"Quick reminder that you're signed up for Winter Hoopla tonight, {day}, "
        f"{app.TIME_LABEL} at {app.LOCATION}.",
        "If you can no longer attend, please remove yourself at {link} as soon as you can. "
        "There are people on the waitlist who are eager to play!",
        "A brief drill will start at as close to 8:15 as possible. If you're looking to participate "
        "please arrive early so you can get your cleats on and warm up beforehand. The field has been "
        "available shortly after 8pm thus far so there should be space for us to warm up.",
        organizer_line(here, away),
    ]
    sign = ["Thanks,", "The Hoopla Hooligans"]
    text = "\n\n".join(p.format(link=app.APP_URL) for p in paras) + "\n\n" + "\n".join(sign) + "\n"
    link_html = f'<a href="{app.APP_URL}">{app.APP_URL}</a>'
    html = ('<div style="font-family:Arial,sans-serif;font-size:14px;line-height:1.5">'
            + "".join(f"<p>{p.format(link=link_html)}</p>" for p in paras)
            + f"<p>{'<br>'.join(sign)}</p>{{logo}}</div>")
    return subject, text, html


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--send", action="store_true", help="actually send the email")
    parser.add_argument("--any-day", action="store_true", help="use the next session even if it isn't today")
    args = parser.parse_args()

    at = app.now()
    session = app.current_session(at)
    if session is None or (session != at.date() and not args.any_day):
        print("No session today; nothing to do.")
        return 0

    send_at = datetime.combine(session, SEND_AT, tzinfo=app.TZ)
    wait = (send_at - app.now()).total_seconds()
    if args.send and 0 < wait <= MAX_WAIT.total_seconds():
        print(f"Waiting {wait / 60:.0f} min until noon...")
        time_mod.sleep(wait)

    roster, _ = app.build_roster(app.load_rows(session), session)
    emails = [s.row["email"].strip().lower() for s in roster]
    orgs = organizers()
    if not orgs:
        print("ORGANIZERS is not set; not sending.")
        return 1
    here = [n for n, e in orgs if e in emails]
    away = [n for n, e in orgs if e not in emails]
    org_emails = {e for _, e in orgs}
    to = [e for n, e in orgs if n in here]
    bcc = sorted({e for e in emails if e not in org_emails})

    subject, text, html = reminder_text(session, here, away)
    print(f"Session {session}: To {len(to)} organizer(s) ({', '.join(here) or 'none'}), "
          f"BCC {len(bcc)} player(s)\nSubject: {subject}\n\n{text}")
    if not args.send:
        print("Dry run: nothing was sent. Use --send to do it for real.")
        return 0
    if not bcc and not to:
        print("Nobody on tonight's roster; nothing sent.")
        return 0
    send_bcc(bcc, subject, text, html, to=to)
    print("Sent.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
