import os
import re
import smtplib
from dataclasses import dataclass
from datetime import date, datetime, time
from email.mime.text import MIMEText
from typing import Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import streamlit as st

# ---------------------------------------------------------------------------
# Season settings — edit these each session
# ---------------------------------------------------------------------------
# The schedule (game dates, signup windows, spots) lives in the `games` table and
# is edited in the admin app's Lottery page, not here.
TZ = ZoneInfo("America/Chicago")
SEASON_TITLE = "Winter Hoopla - Session 2"
SESSION_LABEL = "Session 2"
LOCATION = "ComEd Rec Center Indoor Turf"
SEASON_DATES = "Tuesday evenings, January 5 - March 2"
# Both sessions are on the same night. Keep times and price in sync with winter_hoopla_admin/admin_logic.py.
TIMES_CHANGE = date(2027, 2, 2)  # from this night on, MMP moves to WMP's time and there's no mixed/pickup session
EARLY_TIMES = {"wmp": (time(19, 0), time(20, 30)), "mmp": (time(21, 0), time(22, 30))}
EARLY_LABELS = {"wmp": "7:00 - 8:30pm", "mmp": "9:00 - 10:30pm"}
LATE_TIMES = (time(19, 0), time(20, 30))  # both sessions
LATE_LABEL = "7:00 - 8:30pm"
PICKUP_TIME = "8:30 - 9:00pm"  # bonus mixed pickup between the two sessions, before TIMES_CHANGE
PRICE = "$18"  # recommended per night, pay what you can
RESULTS_TIME = time(14, 0)  # results go out this time on the day lottery entry closes (Friday)

VENMO_HANDLE = "aphan"
VENMO_URL = f"https://account.venmo.com/u/{VENMO_HANDLE}"
VENMO_ENABLED = True  # set to True to list Venmo @aphan on the site and in emails
# The link inside Zelle_QR.png
ZELLE_URL = "https://enroll.zellepay.com/qr-codes/?data=eyJuYW1lIjoiV0lOVEVSIEhPT1BMQSBMTEMiLCJ0b2tlbiI6IndpbnRlcmhvb3BsYSIsImFjdGlvbiI6InBheW1lbnQifQ=="
ZELLE_CONTACT = "WinterHoopla"  # Zelle ID (matches Zelle_QR.png); Zelle option is hidden while blank
CONTACT_EMAIL = "winterhoopla@gmail.com"
APP_URL = "https://winter-hoopla.streamlit.app/"

# Designer assets (hosted on Google Drive)
FAVICON_DRIVE_ID = "1hpdyNpeAp5AXoyf4svHIog7X0i8h_FvX"
LOGO_DRIVE_ID = "1hSXQo-9SBkX62tROSl9d_CzjHY3L6zWb"

TABLE = "signups"
GAMES = "games"
GENDER_LABELS = {"mmp": "MMP", "wmp": "WMP"}


# ---------------------------------------------------------------------------
# Config / clients
# ---------------------------------------------------------------------------
def _secret(section: str, key: str, env: str, default=""):
    try:
        if section in st.secrets and key in st.secrets[section]:
            return st.secrets[section][key]
    except Exception:
        pass
    return os.getenv(env, default)


EMAIL_CONFIG = {
    "smtp_server": _secret("email", "smtp_server", "SMTP_SERVER", "smtp.gmail.com"),
    "smtp_port": int(_secret("email", "smtp_port", "SMTP_PORT", 587)),
    "sender_email": _secret("email", "sender_email", "SENDER_EMAIL"),
    "sender_password": _secret("email", "sender_password", "SENDER_PASSWORD"),
    "enabled": str(_secret("email", "enabled", "EMAIL_ENABLED", "false")).lower() == "true",
    # Testing: when set, every email goes to this address instead of the player.
    "test_recipient": str(_secret("email", "test_recipient", "TEST_EMAIL_TO", "")).strip(),
}


@st.cache_resource
def get_db():
    from supabase import create_client

    url = _secret("supabase", "url", "SUPABASE_URL")
    key = _secret("supabase", "key", "SUPABASE_KEY")
    if not url or not key:
        st.error("Supabase is not configured. Add [supabase] url and key to .streamlit/secrets.toml.")
        st.stop()
    return create_client(url, key)


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def drive_image(file_id: str) -> Optional[bytes]:
    import requests

    try:
        res = requests.get(f"https://drive.google.com/uc?export=view&id={file_id}", timeout=10)
        res.raise_for_status()
        return res.content
    except Exception:
        return None


def now() -> datetime:
    # HOOPLA_NOW="2027-01-05 21:00" lets you preview the app at another time locally.
    override = os.getenv("HOOPLA_NOW")
    if override:
        return datetime.fromisoformat(override).replace(tzinfo=TZ)
    return datetime.now(TZ)


def parse_ts(value) -> Optional[datetime]:
    """Parse a timestamptz string from Supabase (any fractional precision, Z or offset)."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=TZ)
    s = str(value).replace("Z", "+00:00").replace(" ", "T")
    m = re.match(r"^(.*T\d{2}:\d{2}:\d{2})(\.\d+)?(.*)$", s)
    if m:  # Python 3.9's fromisoformat needs exactly 0, 3 or 6 fractional digits
        frac = (m.group(2) or "")[1:]
        s = m.group(1) + (("." + (frac + "000000")[:6]) if frac else "") + m.group(3)
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=TZ)


# ---------------------------------------------------------------------------
# Schedule
# ---------------------------------------------------------------------------
def session_times(night: date, side: str) -> Tuple[time, time]:
    return LATE_TIMES if night >= TIMES_CHANGE else EARLY_TIMES[side]


def time_label(night: date, side: str) -> str:
    return LATE_LABEL if night >= TIMES_CHANGE else EARLY_LABELS[side]


@dataclass
class Game:
    date: date
    side: str  # "mmp" / "wmp"
    opens_at: datetime
    closes_at: datetime
    spots: int
    drawn_at: Optional[datetime]
    published_at: Optional[datetime]

    @property
    def label(self) -> str:
        return f"{self.date.strftime('%A')} {GENDER_LABELS[self.side]}"

    @property
    def starts_at(self) -> datetime:
        return datetime.combine(self.date, session_times(self.date, self.side)[0], TZ)

    @property
    def ends_at(self) -> datetime:
        return datetime.combine(self.date, session_times(self.date, self.side)[1], TZ)

    @property
    def results_at(self) -> datetime:
        return datetime.combine(self.closes_at.astimezone(TZ).date(), RESULTS_TIME, TZ)

    @property
    def time_label(self) -> str:
        return time_label(self.date, self.side)

    @property
    def key(self) -> Tuple[date, str]:
        return (self.date, self.side)

    @property
    def sort_key(self) -> Tuple[date, time, bool]:
        return (self.date, session_times(self.date, self.side)[0], self.side != "wmp")  # WMP first when they tie

    def state(self, at: datetime) -> str:
        """upcoming → open (lottery entry) → closed (drawing) → published (results out) → over."""
        if at >= self.ends_at:
            return "over"
        if self.published_at:
            return "published"
        if at < self.opens_at:
            return "upcoming"
        if at < self.closes_at:
            return "open"
        return "closed"


def load_games() -> List[Game]:
    try:
        data = get_db().table(GAMES).select("*").order("game_date").execute().data or []
    except Exception:
        st.error("The `games` table is missing. Run supabase/migrations/20261212000000_lottery.sql.")
        st.stop()
    return [
        Game(
            date=date.fromisoformat(g["game_date"]),
            side=g["gender_match"],
            opens_at=parse_ts(g["opens_at"]),
            closes_at=parse_ts(g["closes_at"]),
            spots=int(g["spots"]),
            drawn_at=parse_ts(g.get("drawn_at")),
            published_at=parse_ts(g.get("published_at")),
        )
        for g in data
    ]


def fmt_day(d: date) -> str:
    return d.strftime("%A, %B ") + str(d.day)


def fmt_short(d: date) -> str:
    return d.strftime("%a %b ") + str(d.day)


def fmt_dt(dt: datetime) -> str:
    dt = dt.astimezone(TZ)
    return dt.strftime("%A, %B ") + str(dt.day) + dt.strftime(" at %-I:%M%p").lower()


# ---------------------------------------------------------------------------
# Roster logic
# ---------------------------------------------------------------------------
def roster_order(row: Dict) -> Tuple:
    """Lottery position first (unranked rows, e.g. late signups, go last), then signup order."""
    rank = row.get("lottery_rank")
    return (rank is None, rank or 0, row["id"])


def build_roster(rows: List[Dict], game: Game) -> Tuple[List[Dict], List[Dict]]:
    ordered = sorted(rows, key=roster_order)
    return ordered[: game.spots], ordered[game.spots:]


ROW_COLUMNS = ("id,name,email,session_date,gender_match,payment_method,created_at,"
               "lottery_rank,lottery_locked,result_emailed_at")
PAGE = 1000  # Supabase returns at most this many rows per request


def load_all_rows(games: List[Game]) -> Dict[Tuple[date, str], List[Dict]]:
    """Active signups for every game, by game key. Read in pages: all weeks together can pass 1000 rows."""
    rows_by_game: Dict[Tuple[date, str], List[Dict]] = {g.key: [] for g in games}
    if not games:
        return rows_by_game
    start = 0
    while True:
        data = (
            get_db()
            .table(TABLE)
            .select(ROW_COLUMNS)
            .gte("session_date", min(g.date for g in games).isoformat())
            .is_("cancelled_at", "null")
            .order("id")
            .range(start, start + PAGE - 1)
            .execute()
        ).data or []
        for r in data:
            key = (date.fromisoformat(r["session_date"]), r["gender_match"])
            if key in rows_by_game:
                rows_by_game[key].append(r)
        if len(data) < PAGE:
            return rows_by_game
        start += PAGE


def load_rows(game: Game) -> List[Dict]:
    res = (
        get_db()
        .table(TABLE)
        .select(ROW_COLUMNS)
        .eq("session_date", game.date.isoformat())
        .eq("gender_match", game.side)
        .is_("cancelled_at", "null")
        .execute()
    )
    return res.data or []


def find_active(rows: List[Dict], email: str) -> Optional[Dict]:
    email = email.strip().lower()
    return next((r for r in rows if r["email"].lower() == email), None)


def load_profile(games: List[Game], email: str) -> Optional[Dict]:
    """Name and session from this email's latest signup this season (a dropped one still counts), or None if new."""
    rows = (
        get_db()
        .table(TABLE)
        .select("id,name,gender_match,cancelled_at")
        .eq("email", email.strip().lower())
        .in_("session_date", sorted({g.date.isoformat() for g in games}))
        .execute()
    ).data or []
    if not rows:
        return None
    latest = max(rows, key=lambda r: (r["cancelled_at"] is None, r["id"]))
    return {"name": latest["name"], "side": latest["gender_match"]}


def signed_up_that_night(game: Game, email: str) -> Optional[Dict]:
    """An active signup for either session that night (the database allows one per email per night)."""
    res = (
        get_db()
        .table(TABLE)
        .select("id,gender_match")
        .eq("session_date", game.date.isoformat())
        .eq("email", email.strip().lower())
        .is_("cancelled_at", "null")
        .execute()
    )
    return res.data[0] if res.data else None


def mark_emailed(row: Dict):
    get_db().table(TABLE).update({"result_emailed_at": datetime.now(TZ).isoformat()}).eq("id", row["id"]).execute()


# ---------------------------------------------------------------------------
# Email
# ---------------------------------------------------------------------------
def send_email(to_email: str, subject: str, body: str, cc: Optional[str] = None) -> bool:
    if not EMAIL_CONFIG["enabled"] or not EMAIL_CONFIG["sender_email"]:
        return False
    if EMAIL_CONFIG["test_recipient"]:
        subject = f"[TEST → {to_email}] {subject}"
        to_email, cc = EMAIL_CONFIG["test_recipient"], None
    try:
        msg = MIMEText(body, "plain")
        msg["From"] = EMAIL_CONFIG["sender_email"]
        msg["To"] = to_email
        if cc:
            msg["Cc"] = cc
        msg["Subject"] = subject
        with smtplib.SMTP(EMAIL_CONFIG["smtp_server"], EMAIL_CONFIG["smtp_port"]) as server:
            server.starttls()
            server.login(EMAIL_CONFIG["sender_email"], EMAIL_CONFIG["sender_password"])
            server.send_message(msg)
        return True
    except Exception as e:
        st.warning(f"Couldn't send email to {to_email}: {e}")
        return False


SIGN_OFF = "- Annie\n\n(This is an automated email.)"


def game_name(game: Game) -> str:
    return f"the {GENDER_LABELS[game.side]} session"


def game_details(game: Game) -> str:
    return (f"Session: {GENDER_LABELS[game.side]} Winter Hoopla indoor goaltimate\n"
            f"Date/Time: {fmt_day(game.date)}, {game.time_label}\nLocation: {LOCATION}\n")


def pickup_text(night: date) -> str:
    # Keep in sync with pickup_text() in winter_hoopla_admin/admin_logic.py.
    if night >= TIMES_CHANGE:
        return ""
    return (f"Bonus: there's a mixed/pickup session from {PICKUP_TIME}, free for everyone playing in either "
            "the WMP or MMP session that night.\n\n")


def payment_options_text() -> str:
    # Keep in sync with payment_text() in winter_hoopla_admin/admin_logic.py.
    return (
        f"We recommend {PRICE} per night, but pay what you can, no questions asked. "
        "Please pay beforehand if possible, or at the field:\n"
        f"- Zelle ID: {ZELLE_CONTACT} ({ZELLE_URL}). "
        "Please include the date of play. Use the Zelle ID, link or QR code on the signup page, "
        "NOT an email address. Zelle payments sent to an email address will not go through.\n"
        + (f"- Venmo: @{VENMO_HANDLE} ({VENMO_URL}). Please include the date of play.\n"
           if VENMO_ENABLED else "")
        + "- Cash in person at the field\n"
    )


def cant_make_it_text() -> str:
    return (
        f"If you can't make it, please remove your signup at {APP_URL} so the next person on the waitlist "
        "gets your spot. If you've already paid, Annie will refund you as soon as she can.\n"
    )


def email_entered(name: str, email: str, games: List[Game]):
    """Sent the first time someone enters. After that the site shows their weeks, so there's no email per click."""
    side = GENDER_LABELS[games[0].side]
    weeks = "\n".join(f"- {fmt_day(g.date)}, {g.time_label} (results {fmt_dt(g.results_at)})" for g in games)
    body = (
        f"Hi {name},\n\n"
        f"You're entered in the {side} lottery for:\n{weeks}\n\n"
        f"Location: {LOCATION}\n\n"
        "We draw each week's lottery the Friday before. You'll get an email each time saying whether you have a "
        "spot or are on the waitlist. When you signed up has no bearing on your chances, and no payment is needed "
        "unless you get a spot.\n\n"
        f"You can add or drop weeks any time at {APP_URL}. Enter this email address there to see the weeks you're "
        f"signed up for. We won't email you about each week you add.\n\n{SIGN_OFF}"
    )
    n = len(games)
    send_email(email, f"Winter Hoopla - You're entered in {n} {side} {'lottery' if n == 1 else 'lotteries'}", body)


def email_result(row: Dict, game: Game, on_roster: bool, position: Optional[int] = None) -> bool:
    """You're in / you're waitlisted. Keep in sync with result_email() in winter_hoopla_admin/admin_logic.py."""
    if on_roster:
        subject = f"Winter Hoopla - You're in for {fmt_day(game.date)}"
        body = (
            f"Hi {row['name']},\n\n"
            f"You have a spot in {game_name(game)} on {fmt_day(game.date)}!\n\n"
            f"{game_details(game)}\n"
            f"{pickup_text(game.date)}"
            f"{payment_options_text()}\n"
            f"{cant_make_it_text()}\n"
            f"See you on the field!\n{SIGN_OFF}"
        )
    else:
        subject = f"Winter Hoopla - Waitlisted for {fmt_day(game.date)}"
        body = (
            f"Hi {row['name']},\n\n"
            f"You're #{position} on the waitlist for {game_name(game)} on {fmt_day(game.date)}. "
            "No payment is needed for now. If a spot opens up, we'll email you right away with payment options.\n\n"
            f"{game_details(game)}\n"
            f"If you no longer want a spot, please remove yourself from the waitlist at {APP_URL}.\n\n{SIGN_OFF}"
        )
    return send_email(row["email"], subject, body)


def email_promoted(row: Dict, game: Game):
    body = (
        f"Hi {row['name']},\n\n"
        f"A spot opened up and you've been moved off the waitlist. You now have a spot in "
        f"{game_name(game)} on {fmt_day(game.date)}.\n\n"
        f"{game_details(game)}\n"
        f"{pickup_text(game.date)}"
        f"{payment_options_text()}\n"
        f"{cant_make_it_text()}\n"
        f"See you on the field!\n{SIGN_OFF}"
    )
    send_email(row["email"], f"Winter Hoopla - You have a spot for {fmt_day(game.date)}", body)


def email_withdrawn(row: Dict, game: Game):
    body = (
        f"Hi {row['name']},\n\n"
        f"You've been removed from the lottery for {game_name(game)} on {fmt_day(game.date)}. "
        "No payment was taken, so there's nothing to refund.\n\n"
        f"Hope to see you another week!\n{SIGN_OFF}"
    )
    send_email(row["email"], f"Winter Hoopla - Removed from the lottery for {fmt_day(game.date)}", body)


def email_cancelled(row: Dict, game: Game, was_on_roster: bool, promoted: List[Dict]):
    """Confirm a cancellation to the player. Dropouts from the roster also CC the organizer."""
    if was_on_roster:
        moved_up = ", ".join(p["name"] for p in promoted) or "No one (the spot is open)"
        body = (
            f"Hi {row['name']},\n\n"
            f"Your cancellation for {game_name(game)} on {fmt_day(game.date)} went through. You're no longer signed up.\n\n"
            "Payment: if you already paid, Annie will refund your payment as soon as she can.\n\n"
            "Details:\n"
            f"Name: {row['name']}\n"
            f"Email: {row['email']}\n"
            f"Session: {game.label}\n"
            f"Removed at: {fmt_dt(datetime.now(TZ))}\n"
            f"Moved up from the waitlist: {moved_up}\n\n"
            f"Hope to see you another week!\n{SIGN_OFF}"
        )
        send_email(row["email"], f"Winter Hoopla - Cancellation confirmed for {fmt_day(game.date)}", body, cc=CONTACT_EMAIL)
    else:
        body = (
            f"Hi {row['name']},\n\n"
            f"You've been removed from the waitlist for {game_name(game)} on {fmt_day(game.date)}. "
            "No payment was taken, so there's nothing to refund.\n\n"
            f"Hope to see you another week!\n{SIGN_OFF}"
        )
        send_email(row["email"], f"Winter Hoopla - Removed from the waitlist for {fmt_day(game.date)}", body)


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------
def do_enter(games: List[Game], name: str, email: str, at: datetime) -> Optional[str]:
    """Enter one or more open lotteries. Returns an error message, or None if it worked."""
    email = email.strip().lower()
    first_time = load_profile(load_games(), email) is None
    values = [{
        "session_date": g.date.isoformat(), "name": name.strip(), "email": email,
        "gender_match": g.side, "payment_method": None,
        **({"created_at": at.isoformat()} if os.getenv("HOOPLA_NOW") else {}),
    } for g in games]
    try:
        get_db().table(TABLE).insert(values).execute()  # one insert: all or nothing
    except Exception as e:
        if "duplicate" in str(e).lower() or "23505" in str(e):
            return "You're already signed up for a session that night. This page now shows your latest signups."
        raise
    if first_time:
        email_entered(name.strip(), email, games)
    return None


def do_signup(game: Game, name: str, email: str, at: datetime) -> Tuple[bool, str]:
    """Sign up once results are out: an open spot if there is one, otherwise the waitlist."""
    existing = signed_up_that_night(game, email)
    if existing:
        side = GENDER_LABELS[existing["gender_match"]]
        return False, (f"That email is already signed up for the {side} session on {fmt_day(game.date)}. "
                       "You can sign up for one session per night. To switch, remove that signup first.")
    values = {
        "session_date": game.date.isoformat(),
        "name": name.strip(),
        "email": email.strip().lower(),
        "gender_match": game.side,
        "payment_method": None,
    }
    if os.getenv("HOOPLA_NOW"):  # local previews: record the pretend time so "late" works
        values["created_at"] = at.isoformat()
    try:
        inserted = get_db().table(TABLE).insert(values).execute().data[0]
    except Exception as e:
        if "duplicate" in str(e).lower() or "23505" in str(e):
            return False, f"That email is already signed up for a session on {fmt_day(game.date)}."
        raise

    roster, waitlist = build_roster(load_rows(game), game)
    if any(r["id"] == inserted["id"] for r in roster):
        if email_result(inserted, game, True):
            mark_emailed(inserted)
        return True, "A spot was open, so you're in! Check your email for payment options."
    position = next(i for i, r in enumerate(waitlist, 1) if r["id"] == inserted["id"])
    if email_result(inserted, game, False, position):
        mark_emailed(inserted)
    return True, f"You're #{position} on the waitlist. No payment is needed unless a spot opens up."


def switch_lottery(game: Game, row: Dict):
    """Move an entry to the other session the same night, while that lottery is open."""
    get_db().table(TABLE).update({"gender_match": game.side}).eq("id", row["id"]).execute()


def do_cancel(game: Game, row: Dict, at: datetime) -> str:
    if game.state(at) != "published":  # before results are out nobody has a spot yet
        get_db().table(TABLE).update({"cancelled_at": datetime.now(TZ).isoformat()}).eq("id", row["id"]).execute()
        email_withdrawn(row, game)
        return "You've been taken out of this lottery."

    before, _ = build_roster(load_rows(game), game)
    before_ids = {r["id"] for r in before}
    was_on_roster = row["id"] in before_ids
    get_db().table(TABLE).update({"cancelled_at": datetime.now(TZ).isoformat()}).eq("id", row["id"]).execute()
    after, _ = build_roster(load_rows(game), game)
    promoted = [r for r in after if r["id"] not in before_ids]
    for p in promoted:
        email_promoted(p, game)
    email_cancelled(row, game, was_on_roster, promoted)
    if not was_on_roster:
        return "You've been removed from the waitlist. A confirmation email is on its way."
    msg = "Your signup was removed. A confirmation email is on its way, and Annie will refund your payment as soon as she can if you already paid."
    if promoted:
        msg += " The next player on the waitlist has been moved up."
    return msg


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
PAGE_STYLE = """<style>
.st-key-entry_box {
    background: #EDF5FB; border: 2px solid #518DBD; border-radius: 0; padding: 1.5rem; max-width: 560px;
}
.st-key-entry_box h2 { font-size: 1.6rem; padding-top: 0; }
.st-key-entry_box input { background: #FFFFFF; }
.st-key-entry_box [data-baseweb="input"], .st-key-entry_box [data-baseweb="base-input"] { background: #FFFFFF; }
.st-key-status_box, [class*="st-key-week_"] { border-radius: 0; }
.st-key-status_box { max-width: 560px; }
[class*="st-key-week_"] { max-width: 760px; }
[class*="st-key-week_in_"] { border-left: 6px solid #2E8B57; }
@media (min-width: 641px) {  /* phones keep full-width inputs and buttons */
    .st-key-entry_box [data-testid="stTextInput"] { max-width: 340px; }
    .st-key-entry_box [data-testid="stFormSubmitButton"] { max-width: 150px; }
    [class*="st-key-week_"] [data-testid="stButton"] { max-width: 150px; }
    [class*="st-key-enter_"], [class*="st-key-leave_"], [class*="st-key-switch_"],
    [class*="st-key-join_"], [class*="st-key-drop_"] { max-width: 150px; margin-left: auto; }
}
@media (max-width: 640px) {
    .block-container { padding-top: 3.5rem; }
    .st-key-logo { max-width: 110px; }
    /* WMP and MMP stay side by side, so the email box isn't pushed far down */
    .st-key-status_box [data-testid="stHorizontalBlock"] { flex-wrap: nowrap; gap: 0.75rem; }
    .st-key-status_box [data-testid="stColumn"] { min-width: 0; flex: 1 1 0; }
    .st-key-status_box li, .st-key-status_box p { font-size: 0.875rem; }
    .st-key-entry_box { padding: 1.1rem; }
    .st-key-entry_box h2 { font-size: 1.5rem; }
}
</style>"""


def render_schedule():
    st.markdown(
        f"""
**{SEASON_DATES}** · {LOCATION}

Session times change halfway through, starting February 2.

**January 5 - 26**

- {EARLY_LABELS['wmp']}: WMP session
- {PICKUP_TIME}: Bonus mixed/pickup session, free for everyone playing that night
- {EARLY_LABELS['mmp']}: MMP session

**February 2 - March 2**

- {LATE_LABEL}: WMP and MMP sessions, both at the same time (no mixed/pickup session)
"""
    )


def render_how_it_works():
    st.subheader("How signups work")
    st.markdown(
        """
1. Enter the lottery now for every week you'd like to play. Lotteries for all weeks are open.
2. Each week's lottery closes at noon the Friday before, and results come out at 2pm. You'll get an email saying whether you have a spot or are on the waitlist. When you sign up has no bearing on your chances of winning.
3. After the lottery has run, anyone can still sign up (you'll join the waitlist if it's full), drop if you're no longer available, or check your spot on the waitlist, just like Session 1.
4. Pay once you have a spot, ideally before Tuesday, by Zelle or Venmo. You can also pay on Tuesday night, and cash is fine too. The cost covers the field rental, but we don't want it to be prohibitive to anyone, so pay what you can, no questions asked.
5. We'll send reminder emails each week to enter the lottery, and on Tuesday if you're signed up to play.
"""
    )


def render_what_to_know():
    st.subheader("What to know before you play")
    st.markdown(
        f"""
- **Bonus mixed/pickup session ({PICKUP_TIME}, January 5 - 26 only):** free for everyone playing in either the WMP or MMP session that night. We'll aim for a 2:2 ratio if numbers allow, but otherwise may play with no enforced ratio / open subbing.
- We will use the full [USAG ruleset](https://usagoaltimate.org/full-rule-set), which includes **controlled contact**. See our [Winter Hoopla rules doc](https://docs.google.com/document/d/1A9NDz113Cw4qZQB8PA5RlyVzL57kmvZgU0tMvcKkz-w/edit?usp=sharing) for details.
- Molded plastic or turf cleats are fine. Bring a light, a dark, and water.
"""
    )


def render_payment_info():
    st.subheader("Payment")
    st.markdown(
        f"**\\{PRICE} per night recommended**, but pay what you can, no questions asked. "
        "The bonus mixed/pickup session in January is included. Only pay once you have a spot."
    )
    venmo = f"* Venmo: [@{VENMO_HANDLE}]({VENMO_URL})\n" if VENMO_ENABLED else ""
    st.markdown(
        f"* Zelle: [{ZELLE_CONTACT}]({ZELLE_URL})\n"
        + venmo
        + "* Cash on the night\n\n"
        "Please include the date of play in your payment note / description."
    )
    st.image("Zelle_QR.png", caption="Zelle QR code", width=220)


def name_list(rows: List[Dict], me: Optional[Dict]) -> str:
    return "\n".join(f"{i}. **{r['name']} (you)**" if me and r["id"] == me["id"] else f"{i}. {r['name']}"
                     for i, r in enumerate(rows, 1))


def side_option(side: str) -> str:
    early = EARLY_LABELS[side]
    times = early if early == LATE_LABEL else f"{early}, then {LATE_LABEL} from {fmt_short(TIMES_CHANGE)[4:]}"
    return f"{GENDER_LABELS[side]} ({times})"


def sign_in(email: str, name: str, side: str):
    st.session_state["user"] = {"email": email, "name": name, "side": side}
    st.session_state.pop("new_email", None)
    st.rerun()


def render_status_box(games: List[Game], at: datetime):
    """Who's playing next, without signing in. Shown from when results are published until the night's first session."""
    first_start = {d: min(g.starts_at for g in games if g.date == d) for d in {g.date for g in games}}
    out = [g for g in games if g.published_at and at < first_start[g.date]]
    if not out:
        return
    night = min(g.date for g in out)
    with st.container(border=True, key="status_box"):
        st.markdown(f"#### Who's playing {fmt_day(night)}")
        tonight = sorted((g for g in games if g.date == night), key=lambda g: g.sort_key)
        for col, game in zip(st.columns(len(tonight)), tonight):
            with col:
                st.markdown(f"**{GENDER_LABELS[game.side]}** · {game.time_label}")
                if not game.published_at:
                    st.markdown("Results aren't out yet.")
                    continue
                roster, waitlist = build_roster(load_rows(game), game)
                st.markdown(f"**Playing ({len(roster)}/{game.spots})**\n\n{name_list(roster, None) or '_No one yet_'}")
                if waitlist:
                    st.markdown(f"**Waitlist ({len(waitlist)})**\n\n{name_list(waitlist, None)}")


def render_email_step(games: List[Game]):
    st.header("Log in to sign up or manage your attendance")
    with st.form("email_step", border=False):
        email = st.text_input("Enter your email", placeholder="your.email@example.com", autocomplete="email")
        submitted = st.form_submit_button("Continue", type="primary", width="stretch")
    if not submitted:
        return
    email = email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1] or " " in email:
        st.error("Enter a valid email address.")
        return
    profile = load_profile(games, email)
    if profile:
        sign_in(email, profile["name"], profile["side"])
    st.session_state["new_email"] = email
    st.rerun()


def render_new_player_step(email: str):
    st.header("Welcome! Tell us who you are")
    st.markdown(f"`{email}` isn't signed up for any weeks yet. We'll send your lottery results there, "
                "so check that it's right.")
    with st.form("new_player_step", border=False):
        name = st.text_input("Full name", autocomplete="name")
        side = st.radio("Which session do you want to play in?", ["wmp", "mmp"], index=None, format_func=side_option)
        submitted = st.form_submit_button("See the weeks", type="primary", width="stretch")
    if st.button("Use a different email"):
        st.session_state.pop("new_email", None)
        st.rerun()
    if submitted:
        errors = ([] if name.strip() else ["Enter your name."]) + ([] if side else ["Choose WMP or MMP."])
        for e in errors:
            st.error(e)
        if not errors:
            sign_in(email, name.strip(), side)


def act(game: Optional[Game], kind: str, msg: Optional[str]):
    """Show a message on that week's card (or above the weeks), then reload with fresh signups."""
    st.session_state["flash"] = (game.date if game else None, kind, msg) if msg else None
    st.session_state.pop("confirm", None)
    st.rerun()


def show_flash(where: Optional[date]):
    flash = st.session_state.get("flash")
    if flash and flash[0] == where:
        getattr(st, flash[1])(flash[2])
        st.session_state["flash"] = None


def render_card(game: Game, rows_by_game: Dict[Tuple[date, str], List[Dict]], user: Dict,
                at: datetime, other_open: bool):
    """One week: whether you're signed up, what happens next, and a button to join or leave."""
    state = game.state(at)
    rows = rows_by_game[game.key]
    me = find_active(rows, user["email"])
    other_side = "mmp" if game.side == "wmp" else "wmp"
    other = None if me else find_active(rows_by_game.get((game.date, other_side), []), user["email"])
    roster, waitlist = build_roster(rows, game) if game.published_at else ([], [])
    has_spot = bool(me) and any(r["id"] == me["id"] for r in roster)
    position = next((i for i, r in enumerate(waitlist, 1) if me and r["id"] == me["id"]), None)
    results_time = game.results_at.strftime("%-I%p").lower()

    if other:
        status = f":orange-badge[You're signed up for {GENDER_LABELS[other_side]} this night]"
    elif state == "published":
        status = (":green-badge[✓ You have a spot]" if has_spot else
                  f":orange-badge[You're #{position} on the waitlist]" if me else ":gray-badge[Not signed up]")
    elif state == "upcoming":
        status = ""
    else:
        status = ":green-badge[✓ You're in the lottery]" if me else ":gray-badge[Not signed up]"

    with st.container(border=True, key=f"week_{'in' if me else 'out'}_{game.date}"):
        info, action = st.columns([3, 1], vertical_alignment="center")
        with info:
            st.markdown(f"#### {fmt_day(game.date)}\n{game.time_label}\n\n{status}")
            if state == "upcoming":
                st.markdown(f"Lottery opens {fmt_dt(game.opens_at)}.")
            elif state == "open":
                st.markdown(f"Lottery closes **{fmt_dt(game.closes_at)}**. Results at {results_time} that day.")
            elif state == "closed":
                if at < game.results_at:
                    st.info(f"The lottery is being processed. Check back at {results_time}"
                            + ("." if at.date() == game.results_at.date() else f" on {fmt_day(game.results_at.date())}."))
                else:
                    st.info("The lottery is still being processed. Results are coming soon, so check back shortly.")
        with action:
            if state == "open":
                if me:
                    if st.button("Remove me", key=f"leave_{game.date}", width="stretch"):
                        act(game, "info", do_cancel(game, me, at))
                elif other:  # only while both lotteries are open: after that they may hold a real spot
                    if other_open and st.button(f"Switch to {GENDER_LABELS[game.side]}", key=f"switch_{game.date}", width="stretch"):
                        switch_lottery(game, other)
                        act(None, "success", None)
                elif st.button("Sign up", key=f"enter_{game.date}", type="primary", width="stretch"):
                    act(game, "error", do_enter([game], user["name"], user["email"], at))
            elif state == "published" and at < game.starts_at and not other:
                if me:
                    if st.button("Remove me", key=f"drop_{game.date}", width="stretch"):
                        st.session_state["confirm"] = me["id"]
                else:
                    label = "Sign up" if len(roster) < game.spots else "Join waitlist"
                    if st.button(label, key=f"join_{game.date}", type="primary", width="stretch"):
                        ok, msg = do_signup(game, user["name"], user["email"], at)
                        act(game, "success" if ok else "error", msg)
        show_flash(game.date)

        if state == "published" and me and at < game.starts_at and st.session_state.get("confirm") == me["id"]:
            st.warning("Give up your spot? It goes to the next person on the waitlist right away." if has_spot
                       else "Leave the waitlist? You'll lose your place in line.")
            yes, no = st.columns(2)
            if yes.button("Yes, remove me", key=f"yes_{game.date}", type="primary", width="stretch"):
                act(game, "success", do_cancel(game, me, at))
            if no.button("Never mind", key=f"no_{game.date}", width="stretch"):
                act(game, "info", None)
        if state == "published":
            render_names(game, roster, waitlist, me)


def render_names(game: Game, roster: List[Dict], waitlist: List[Dict], me: Optional[Dict]):
    playing, waiting = st.columns(2)
    playing.markdown(f"**Playing ({len(roster)}/{game.spots})**\n\n{name_list(roster, me) or '_No one yet_'}")
    if waitlist:
        waiting.markdown(f"**Waitlist ({len(waitlist)})**\n\n{name_list(waitlist, me)}")


def render_weeks(games: List[Game], user: Dict, at: datetime):
    side = user["side"]
    other_side = "mmp" if side == "wmp" else "wmp"
    mine = sorted((g for g in games if g.side == side), key=lambda g: g.date)
    current = [g for g in mine if g.state(at) != "over"]
    past = [g for g in reversed(mine) if g.state(at) == "over" and g.published_at]
    rows_by_game = load_all_rows(games)

    st.header(f"{GENDER_LABELS[side]} weeks")
    st.markdown(f"Hi **{user['name']}**! You're viewing the {GENDER_LABELS[side]} session "
                f"as `{user['email']}`.")
    with st.container(horizontal=True):
        if st.button(f"View {GENDER_LABELS[other_side]} instead"):
            user["side"] = other_side
            act(None, "info", None)
        if st.button("Use a different email"):
            for key in ("user", "confirm", "flash"):
                st.session_state.pop(key, None)
            st.rerun()
    st.markdown("Sign up for every week you can play. If your plans change, please remove yourself as soon as you can.")
    show_flash(None)

    open_keys = {g.key for g in games if g.state(at) == "open"}
    for game in current:
        render_card(game, rows_by_game, user, at, (game.date, other_side) in open_keys)
    if past:
        with st.expander("Past weeks"):
            for game in past:
                st.markdown(f"#### {fmt_day(game.date)}")
                render_names(game, *build_roster(rows_by_game[game.key], game), find_active(rows_by_game[game.key], user["email"]))


def main():
    st.set_page_config(page_title="Winter Hoopla", page_icon=drive_image(FAVICON_DRIVE_ID) or "🥏", layout="wide")

    st.markdown(PAGE_STYLE, unsafe_allow_html=True)
    at = now()
    games = load_games()
    finished = bool(games) and all(g.state(at) == "over" for g in games)
    user = st.session_state.get("user")

    logo = drive_image(LOGO_DRIVE_ID)
    if logo:
        logo_col, header_col = st.columns([1, 4])
        logo_col.container(key="logo").image(logo)
    else:
        header_col = st.container()
    with header_col:
        st.title(SESSION_LABEL if logo else SEASON_TITLE)
        render_schedule()

    if not games:
        st.info(f"The {SESSION_LABEL} schedule is coming soon. Questions? Email {CONTACT_EMAIL}.")
    elif finished and not user:
        st.success(f"That's a wrap on {SESSION_LABEL}. Thanks for playing! 🥏")
    elif not user:
        if not st.session_state.get("new_email"):
            render_status_box(games, at)
        with st.container(key="entry_box"):
            if st.session_state.get("new_email"):
                render_new_player_step(st.session_state["new_email"])
            else:
                render_email_step(games)
    else:
        render_weeks(games, user, at)
        st.divider()
        # On a phone these stack: how it works, payment, what to know.
        left, right = st.columns([3, 2], gap="large")
        with left:
            render_how_it_works()
        with right:
            render_payment_info()
            render_what_to_know()
    st.divider()
    st.caption(f"Questions or feedback? Email {CONTACT_EMAIL}.")


if __name__ == "__main__":
    main()
