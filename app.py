import os
import re
import smtplib
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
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
SESSION_TIMES = {"wmp": (time(19, 0), time(20, 30)), "mmp": (time(21, 0), time(22, 30))}
TIME_LABELS = {"wmp": "7:00 - 8:30pm", "mmp": "9:00 - 10:30pm"}
PICKUP_TIME = "8:30 - 9:00pm"  # bonus mixed pickup between the two sessions
PRICE = "$18"  # recommended per night, pay what you can
RESULTS_TIME = time(14, 0)  # results go out this time on the day lottery entry closes (Friday)

# The last Session 1 night, shown next to Session 2 until it's over so players can still drop out, join the
# waitlist or check their spot. It was first come, first served, so there's no lottery. Safe to delete after.
SESSION_1_NIGHT = date(2026, 12, 28)
SESSION_1_SPOTS = 12  # per side
SESSION_1_END = time(22, 15)
SESSION_1_TIME_LABEL = "8:15 - 10:15pm"
SESSION_1_PRICE = "$20"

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
    def session_1(self) -> bool:
        return self.date == SESSION_1_NIGHT

    @property
    def ends_at(self) -> datetime:
        return datetime.combine(self.date, SESSION_1_END if self.session_1 else SESSION_TIMES[self.side][1], TZ)

    @property
    def results_at(self) -> datetime:
        return datetime.combine(self.closes_at.astimezone(TZ).date(), RESULTS_TIME, TZ)

    @property
    def time_label(self) -> str:
        return SESSION_1_TIME_LABEL if self.session_1 else TIME_LABELS[self.side]

    @property
    def key(self) -> Tuple[date, str]:
        return (self.date, self.side)

    @property
    def sort_key(self) -> Tuple[date, time]:
        return (self.date, SESSION_TIMES[self.side][0])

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


def session_1_games() -> List[Game]:
    opened = datetime(2026, 12, 22, 9, 0, tzinfo=TZ)
    return [Game(SESSION_1_NIGHT, side, opened, opened, SESSION_1_SPOTS, None, opened) for side in ("wmp", "mmp")]


def group_weeks(games: List[Game]) -> List[List[Game]]:
    """One entry per night, each with that night's sessions in order."""
    weeks: Dict[date, List[Game]] = {}
    for g in games:
        weeks.setdefault(g.date, []).append(g)
    return [sorted(weeks[k], key=lambda g: g.sort_key) for k in sorted(weeks)]


def fmt_day(d: date) -> str:
    return d.strftime("%A, %B ") + str(d.day)


def fmt_short(d: date) -> str:
    return d.strftime("%a %b ") + str(d.day)


def fmt_dt(dt: datetime) -> str:
    dt = dt.astimezone(TZ)
    return dt.strftime("%A, %B ") + str(dt.day) + dt.strftime(" at %-I:%M%p").lower()


def week_label(week: List[Game]) -> str:
    label = " / ".join(fmt_short(d) for d in sorted({g.date for g in week}))
    return f"{label} (Session 1)" if week[0].session_1 else label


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


def is_late(row: Dict, game: Game) -> bool:
    if row.get("lottery_locked"):  # organizers added by hand are never "late"
        return False
    created = parse_ts(row.get("created_at"))
    return bool(created and created >= game.closes_at)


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


def pickup_text(game: Game) -> str:
    # Keep in sync with pickup_text() in winter_hoopla_admin/admin_logic.py.
    if game.session_1:
        return ""
    return (f"Bonus: there's a mixed/pickup session from {PICKUP_TIME}, free for everyone playing in either "
            "the WMP or MMP session that night.\n\n")


def payment_options_text(game: Game) -> str:
    # Keep in sync with payment_text() in winter_hoopla_admin/admin_logic.py.
    price = (f"Please pay {SESSION_1_PRICE} (standard rate)" if game.session_1
             else f"We recommend {PRICE} per night, but pay what you can, no questions asked. Please pay")
    return (
        f"{price} beforehand if possible, or at the field:\n"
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
    """One confirmation for every lottery entered together."""
    side = GENDER_LABELS[games[0].side]
    weeks = "\n".join(f"- {fmt_day(g.date)}, {g.time_label} (results {fmt_dt(g.results_at)})" for g in games)
    body = (
        f"Hi {name},\n\n"
        f"You're entered in the {side} lottery for:\n{weeks}\n\n"
        f"Location: {LOCATION}\n\n"
        "We draw each week's lottery the Friday before. You'll get an email each time saying whether you have a "
        "spot or are on the waitlist. When you signed up has no bearing on your chances, and no payment is needed "
        "unless you get a spot.\n\n"
        f"To add weeks or remove any you can't make, go to {APP_URL}.\n\n{SIGN_OFF}"
    )
    n = len(games)
    send_email(email, f"Winter Hoopla - You're entered in {n} {side} {'lottery' if n == 1 else 'lotteries'}", body)


def email_late(row: Dict, game: Game):
    body = (
        f"Hi {row['name']},\n\n"
        f"Lottery entry for {game_name(game)} on {fmt_day(game.date)} closed {fmt_dt(game.closes_at)}, so you've been "
        f"added to the end of the waitlist. Results come out {fmt_dt(game.results_at)}, and we'll email you your "
        "waitlist position then. No payment is needed unless you get a spot.\n\n"
        f"{game_details(game)}\n"
        f"If you change your mind, you can remove yourself at {APP_URL}.\n\n{SIGN_OFF}"
    )
    send_email(row["email"], f"Winter Hoopla - Added to the waitlist for {fmt_day(game.date)}", body)


def email_result(row: Dict, game: Game, on_roster: bool, position: Optional[int] = None) -> bool:
    """You're in / you're waitlisted. Keep in sync with result_email() in winter_hoopla_admin/admin_logic.py."""
    if on_roster:
        subject = f"Winter Hoopla - You're in for {fmt_day(game.date)}"
        body = (
            f"Hi {row['name']},\n\n"
            f"You have a spot in {game_name(game)} on {fmt_day(game.date)}!\n\n"
            f"{game_details(game)}\n"
            f"{pickup_text(game)}"
            f"{payment_options_text(game)}\n"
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
        f"{pickup_text(game)}"
        f"{payment_options_text(game)}\n"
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
def do_enter(games: List[Game], name: str, email: str, at: datetime) -> Tuple[str, str]:
    """Enter the lottery for several nights at once. Nights this email already has are skipped."""
    email = email.strip().lower()
    taken = {
        r["session_date"]
        for r in get_db().table(TABLE).select("session_date").eq("email", email)
        .in_("session_date", [g.date.isoformat() for g in games]).is_("cancelled_at", "null").execute().data or []
    }
    new = [g for g in games if g.date.isoformat() not in taken]
    skipped = [g for g in games if g.date.isoformat() in taken]
    note = (f"You were already signed up for {', '.join(fmt_short(g.date) for g in skipped)}, so nothing changed there. "
            "You can sign up for one session per night.") if skipped else ""
    if not new:
        return "error", note
    values = [{
        "session_date": g.date.isoformat(), "name": name.strip(), "email": email,
        "gender_match": g.side, "payment_method": None,
        **({"created_at": at.isoformat()} if os.getenv("HOOPLA_NOW") else {}),
    } for g in new]
    try:
        get_db().table(TABLE).insert(values).execute()  # one insert: all or nothing
    except Exception as e:
        if "duplicate" in str(e).lower() or "23505" in str(e):
            return "error", "That email was just signed up for one of these nights. Please check your signups and try again."
        raise
    email_entered(name.strip(), email, new)
    msg = (f"You're in the {GENDER_LABELS[new[0].side]} lottery for {', '.join(fmt_short(g.date) for g in new)}! 🎟️ "
           "We'll email you each week's result the Friday before.")
    return "success", f"{msg} {note}".strip()


def do_signup(game: Game, name: str, email: str, at: datetime) -> Tuple[bool, str]:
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

    state = game.state(at)
    if state == "open":  # normally entered through do_enter
        email_entered(inserted["name"], inserted["email"], [game])
        return True, f"You're entered in the lottery for {game.label}! 🎟️ Results are out {fmt_dt(game.results_at)}."
    if state == "closed":  # drawn or not, results aren't out: they hear their position at publish time
        email_late(inserted, game)
        return True, ("Lottery entry is closed, so you've been added to the end of the waitlist. "
                      "We'll email you your position when results are out.")

    # Results are already published: tell them where they landed right away.
    roster, waitlist = build_roster(load_rows(game), game)
    if any(r["id"] == inserted["id"] for r in roster):
        if email_result(inserted, game, True):
            mark_emailed(inserted)
        return True, "A spot was open, so you're in! 🎉 Check your email for payment options."
    position = next(i for i, r in enumerate(waitlist, 1) if r["id"] == inserted["id"])
    if email_result(inserted, game, False, position):
        mark_emailed(inserted)
    return True, f"{game.label} is full, so you've been added to the waitlist (#{position}). No payment needed unless a spot opens up."


def do_cancel(game: Game, row: Dict, at: datetime) -> str:
    if game.state(at) != "published":  # before results are out nobody has a spot yet
        get_db().table(TABLE).update({"cancelled_at": datetime.now(TZ).isoformat()}).eq("id", row["id"]).execute()
        email_withdrawn(row, game)
        return f"You've been removed from {game.label}. A confirmation email is on its way."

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
def render_info():
    st.markdown(
        f"""
**{SEASON_DATES}** · {LOCATION}

- **{TIME_LABELS['wmp']}:** WMP session
- **{PICKUP_TIME}:** Bonus mixed/pickup session! Free for everyone playing in either the WMP or MMP session that night. We'll aim for a 2:2 ratio if numbers allow, but otherwise may play with no enforced ratio / open subbing.
- **{TIME_LABELS['mmp']}:** MMP session

**How signups work**

1. **Enter the lottery now for every week you'd like to play.** Lotteries for all weeks are open. You can sign up for one session (WMP or MMP) per night.
2. **Each week's lottery closes at noon the Friday before, and results come out at 2pm.** You'll get an email saying whether you have a spot or are on the waitlist. When you sign up has no bearing on your chances of winning.
3. **After the lottery has run,** anyone can still sign up (you'll join the waitlist if it's full), drop if you're no longer available, or check your spot on the waitlist, just like Session 1.
4. **Pay once you have a spot,** ideally before Tuesday, by Zelle or Venmo. You can also pay on Tuesday night, and cash is fine too. The cost covers the field rental, but we don't want it to be prohibitive to anyone, so pay what you can, no questions asked.
5. **We'll send reminder emails** each week to enter the lottery, and on Tuesday if you're signed up to play.

**What to know before you play**

- We will use the full [USAG ruleset](https://usagoaltimate.org/full-rule-set), which includes **controlled contact**. See our [Winter Hoopla rules doc](https://docs.google.com/document/d/1A9NDz113Cw4qZQB8PA5RlyVzL57kmvZgU0tMvcKkz-w/edit?usp=sharing) for details.
- Molded plastic or turf cleats are fine. Bring a light, a dark, and water.
"""
    )


def render_payment_info(session_1_showing: bool):
    st.subheader("Payment")
    st.markdown(
        f"**\\{PRICE} per night recommended**, but pay what you can, no questions asked. "
        "The bonus pickup session is included. Only pay once you have a spot."
        + (f"\n\nMonday's Session 1 game is still \\{SESSION_1_PRICE}." if session_1_showing else "")
    )
    venmo = f"* Venmo: [@{VENMO_HANDLE}]({VENMO_URL})\n" if VENMO_ENABLED else ""
    st.markdown(
        f"* Zelle: [{ZELLE_CONTACT}]({ZELLE_URL})\n"
        + venmo
        + "* Cash on the night\n\n"
        "Please include the date of play in your payment note / description."
    )
    st.image("Zelle_QR.png", caption="Zelle QR code", width=220)


def name_list(rows: List[Dict]) -> str:
    return "\n".join(f"{i}. {r['name']}" for i, r in enumerate(rows, 1))


def render_game(game: Game, rows: List[Dict], at: datetime):
    st.markdown(f"#### {fmt_day(game.date)} · {GENDER_LABELS[game.side]}")
    st.caption(f"{game.time_label} · {game.spots} spots, organizers included")
    state = game.state(at)
    if state == "upcoming":
        st.info(f"Lottery entry opens **{fmt_dt(game.opens_at)}** and closes **{fmt_dt(game.closes_at)}**.")
        return
    if state in ("open", "closed"):
        if state == "open":
            st.success(f"🎟️ Lottery open until **{fmt_dt(game.closes_at)}**. Results at "
                       f"{game.results_at.strftime('%-I%p').lower()} that day.")
        else:
            st.info(f"Lottery entry is closed. Results come out **{fmt_dt(game.results_at)}**. You can still sign up: "
                    "late signups go to the end of the waitlist.")
        on_time = sorted((r for r in rows if not is_late(r, game)), key=lambda r: r["name"].lower())
        late = sorted((r for r in rows if is_late(r, game)), key=lambda r: r["id"])
        st.markdown(f"**{len(on_time)} entered**" + (f" · {len(late)} signed up late" if late else ""))
        if on_time:
            with st.expander("Who's entered (alphabetical)"):
                st.markdown("\n".join(f"- {r['name']}" for r in on_time))
        return

    if not game.published_at:  # the game's date passed without results: the order was never made public
        st.caption("Results weren't published for this session.")
        return

    roster, waitlist = build_roster(rows, game)
    st.markdown(f"**Playing ({len(roster)}/{game.spots})**")
    st.markdown(name_list(roster) if roster else "_No one yet_")
    if waitlist:
        st.markdown(f"**Waitlist ({len(waitlist)})**")
        st.markdown(name_list(waitlist))
        if state == "published":
            st.caption("When a spot opens, the next person on the waitlist is moved up and emailed.")


def signup_hint(game: Game, rows: List[Dict], at: datetime) -> str:
    state = game.state(at)
    if state == "closed":
        return "Lottery entry is closed, so you'll be added to the end of the waitlist."
    open_spots = game.spots - len(rows)
    if open_spots > 0:
        return f"{open_spots} spot{'s' if open_spots != 1 else ''} open, so you'll get a spot right away."
    return "Spots are full, so you'll be added to the end of the waitlist. No payment needed unless a spot opens up."


def signup_errors(name: str, email: str, commit: bool) -> List[str]:
    errors = []
    if not name.strip():
        errors.append("Enter your name.")
    if "@" not in email or "." not in email.split("@")[-1]:
        errors.append("Enter a valid email address.")
    if not commit:
        errors.append("Please confirm you plan to attend.")
    return errors


def render_lottery_form(games: List[Game], at: datetime):
    """Enter the lottery for as many weeks as you like."""
    st.subheader("Enter the lottery")
    open_games = [g for g in games if g.state(at) == "open"]
    if not open_games:
        st.write("No lotteries are open right now. Pick a week below to join its waitlist.")
        return
    side = st.radio("Which session? *", ["wmp", "mmp"], index=None, horizontal=True, key="lottery_side",
                    format_func=lambda x: f"{GENDER_LABELS[x]} ({TIME_LABELS[x]})")
    if not side:
        st.caption("Pick a session to see the weeks you can enter.")
        return
    nights = [g for g in open_games if g.side == side]
    if not nights:
        st.write(f"No {GENDER_LABELS[side]} lotteries are open right now.")
        return
    version = st.session_state.get("lottery_v", 0)  # new keys after each entry, so the form starts empty
    keys = {g.key: f"night_{side}_{g.date}_{version}" for g in nights}

    def tick_all():
        for k in keys.values():
            st.session_state[k] = True

    st.markdown("**Which weeks are you available?** *")
    st.button("Select all weeks", on_click=tick_all, key=f"all_{side}_{version}")
    with st.form(f"lottery_{side}_{version}"):
        cols = st.columns(3)
        for i, g in enumerate(nights):
            cols[i * 3 // len(nights)].checkbox(fmt_short(g.date), key=keys[g.key])
        c1, c2 = st.columns(2)
        name = c1.text_input("Full name *")
        email = c2.text_input("Email *", help="We email you your lottery results and any waitlist updates.")
        commit = st.checkbox("I plan to attend if I get a spot, and will remove my signup ASAP if I can't make it.")
        submitted = st.form_submit_button("Enter the lottery", type="primary")
    if submitted:
        chosen = [g for g in nights if st.session_state.get(keys[g.key])]
        errors = ([] if chosen else ["Choose at least one week."]) + signup_errors(name, email, commit)
        if errors:
            for e in errors:
                st.error(e)
            return
        kind, msg = do_enter(chosen, name, email, at)
        st.session_state["flash"] = (kind, msg)
        if kind == "success":
            st.session_state["lottery_v"] = version + 1
        st.rerun()


def render_late_form(week: List[Game], rows_by_game: Dict[Tuple[date, str], List[Dict]], at: datetime):
    """Sign up for a week whose lottery has closed: an open spot if there is one, otherwise the waitlist."""
    choices = [g for g in week if g.state(at) in ("closed", "published")]
    if not choices:
        return
    st.divider()
    st.subheader(f"Sign up for {fmt_short(week[0].date)}")
    wk = week[0].date
    game = st.radio(
        "Session *",
        options=choices,
        format_func=lambda g: f"{GENDER_LABELS[g.side]} ({g.time_label})",
        index=None if len(choices) > 1 else 0,
        horizontal=True,
        key=f"signup_game_{wk}",
    )
    if game:
        st.caption(signup_hint(game, rows_by_game[game.key], at))
    with st.form(f"signup_{wk}", clear_on_submit=False):
        c1, c2 = st.columns(2)
        name = c1.text_input("Full name *")
        email = c2.text_input("Email *", help="We email you any waitlist updates.")
        commit = st.checkbox("I plan to attend if I get a spot, and will remove my signup ASAP if I can't make it.")
        submitted = st.form_submit_button("Sign up", type="primary")
    if submitted:
        errors = ([] if game else ["Choose a session."]) + signup_errors(name, email, commit)
        if errors:
            for e in errors:
                st.error(e)
            return
        ok, msg = do_signup(game, name, email, at)
        st.session_state["flash"] = ("success" if ok else "error", msg)
        st.rerun()


def render_manage(games: List[Game], rows_by_game: Dict[Tuple[date, str], List[Dict]], at: datetime):
    st.subheader("Check or remove your signups")
    st.write("Enter the email you signed up with to see your lottery entries, spots and waitlist positions, "
             "or to drop a week you can't make.")
    key = "manage_email"
    email = st.text_input("Email", key=key, label_visibility="collapsed", placeholder="your.email@example.com")
    if not email:
        return
    found = False
    for game in games:
        if game.state(at) in ("upcoming", "over"):
            continue
        rows = rows_by_game[game.key]
        row = find_active(rows, email)
        if not row:
            continue
        found = True
        if game.state(at) == "published":
            roster, waitlist = build_roster(rows, game)
            if any(r["id"] == row["id"] for r in roster):
                st.success(f"{row['name']}, you have a spot in **{game.label}** ({fmt_short(game.date)}).")
            else:
                pos = next(i for i, r in enumerate(waitlist, 1) if r["id"] == row["id"])
                st.info(f"{row['name']}, you're #{pos} on the **{game.label}** waitlist ({fmt_short(game.date)}).")
        elif is_late(row, game):
            st.info(f"{row['name']}, you're on the **{game.label}** waitlist ({fmt_short(game.date)}). "
                    "Your position comes out with the lottery results.")
        else:
            st.info(f"{row['name']}, you're entered in the **{game.label}** lottery ({fmt_short(game.date)}).")
        if st.button(f"Remove me from {fmt_short(game.date)}", key=f"cancel_{row['id']}"):
            st.session_state["flash"] = ("success", do_cancel(game, row, at))
            st.session_state.pop(key, None)
            st.rerun()
    if not found:
        st.info("No upcoming signups found for that email.")


def render_week(week: List[Game], rows_by_game: Dict[Tuple[date, str], List[Dict]], at: datetime):
    cols = st.columns(len(week))
    for col, game in zip(cols, week):
        with col:
            render_game(game, rows_by_game[game.key], at)
    render_late_form(week, rows_by_game, at)


def main():
    st.set_page_config(page_title="Winter Hoopla", page_icon=drive_image(FAVICON_DRIVE_ID) or "🥏", layout="wide")

    at = now()
    games = load_games()
    has_schedule = bool(games)
    session_1 = [g for g in session_1_games() if g.state(at) == "published"]  # gone once that night is over
    games = session_1 + [g for g in games if not g.session_1]
    weeks = group_weeks(games)
    active = [w for w in weeks if min(g.opens_at for g in w) <= at < max(g.ends_at for g in w)]
    upcoming = [w for w in weeks if at < min(g.opens_at for g in w)]
    past = [w for w in reversed(weeks) if max(g.ends_at for g in w) <= at]

    logo = drive_image(LOGO_DRIVE_ID)
    if logo:
        logo_col, header_col = st.columns([1, 4])
        logo_col.image(logo)
    else:
        header_col = st.container()

    with header_col:
        st.title(SESSION_LABEL if logo else SEASON_TITLE)
        if not has_schedule:
            st.info(f"The {SESSION_LABEL} schedule is coming soon. Questions? Email {CONTACT_EMAIL}.")
        if has_schedule and not active and not upcoming:
            st.success(f"That's a wrap on {SESSION_LABEL}. Thanks for playing! 🥏")
        render_info()
        if upcoming:
            nxt = upcoming[0]
            st.info(f"⏰ Signups for **{week_label(nxt)}** open **{fmt_dt(min(g.opens_at for g in nxt))}**.")
    if session_1:
        st.info(f"**Playing in Session 1 this {fmt_day(SESSION_1_NIGHT)}?** See the roster and waitlist, or sign up, "
                f"in the {fmt_short(SESSION_1_NIGHT)} tab under Weeks.")
    st.divider()

    shown = active + past
    if shown:
        if "flash" in st.session_state:
            kind, msg = st.session_state.pop("flash")
            getattr(st, kind)(msg)
        rows_by_game = load_all_rows(games)
        if active:
            left, right = st.columns([3, 2], gap="large")
            with left:
                if has_schedule:
                    render_lottery_form(games, at)
                    st.divider()
                render_manage([g for w in active for g in w], rows_by_game, at)
            with right:
                render_payment_info(bool(session_1))
            st.divider()
        st.subheader("Weeks")
        for tab, week in zip(st.tabs([week_label(w) for w in shown]), shown):
            with tab:
                render_week(week, rows_by_game, at)
        st.divider()
    st.caption(f"Questions or feedback? Email {CONTACT_EMAIL}.")


if __name__ == "__main__":
    main()
