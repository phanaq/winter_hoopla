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

VENMO_HANDLE = "aphan"
VENMO_URL = f"https://account.venmo.com/u/{VENMO_HANDLE}"
VENMO_ENABLED = False  # set to True to list Venmo @aphan on the site and in emails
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
    def ends_at(self) -> datetime:
        return datetime.combine(self.date, SESSION_TIMES[self.side][1], TZ)

    @property
    def time_label(self) -> str:
        return TIME_LABELS[self.side]

    @property
    def key(self) -> Tuple[date, str]:
        return (self.date, self.side)

    @property
    def sort_key(self) -> Tuple[date, time]:
        return (self.date, SESSION_TIMES[self.side][0])

    @property
    def week(self) -> date:
        return self.date - timedelta(days=self.date.weekday())  # Monday of the game's week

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


def group_weeks(games: List[Game]) -> List[List[Game]]:
    weeks: Dict[date, List[Game]] = {}
    for g in games:
        weeks.setdefault(g.week, []).append(g)
    return [sorted(weeks[k], key=lambda g: g.sort_key) for k in sorted(weeks)]


def fmt_day(d: date) -> str:
    return d.strftime("%A, %B ") + str(d.day)


def fmt_short(d: date) -> str:
    return d.strftime("%a %b ") + str(d.day)


def fmt_dt(dt: datetime) -> str:
    dt = dt.astimezone(TZ)
    return dt.strftime("%A, %B ") + str(dt.day) + dt.strftime(" at %-I:%M%p").lower()


def week_label(week: List[Game]) -> str:
    return " / ".join(fmt_short(d) for d in sorted({g.date for g in week}))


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


def load_rows(game: Game) -> List[Dict]:
    res = (
        get_db()
        .table(TABLE)
        .select("id,name,email,gender_match,payment_method,created_at,lottery_rank,lottery_locked,result_emailed_at")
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


def pickup_text() -> str:
    # Keep in sync with pickup_text() in winter_hoopla_admin/admin_logic.py.
    return (f"Bonus: there's a mixed/pickup session from {PICKUP_TIME}, free for everyone playing in either "
            "the WMP or MMP session that night.\n")


def payment_options_text() -> str:
    # Keep in sync with payment_text() in winter_hoopla_admin/admin_logic.py.
    return (
        f"We recommend {PRICE} per night, pay what you can. Please pay before the session, "
        "or in cash at the field:\n"
        f"- Zelle ID: {ZELLE_CONTACT}. "
        "Please include the date of play. Use the Zelle ID (or the QR code on the signup page), "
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


def email_entered(row: Dict, game: Game):
    body = (
        f"Hi {row['name']},\n\n"
        f"You're entered in the lottery for {game_name(game)} on {fmt_day(game.date)}.\n\n"
        f"Lottery entry closes {fmt_dt(game.closes_at)}. After that we'll draw names, and you'll get an "
        "email saying whether you got a spot or where you are on the waitlist.\n\n"
        f"{game_details(game)}\n"
        f"If you change your mind, you can remove your entry at {APP_URL}.\n\n{SIGN_OFF}"
    )
    send_email(row["email"], f"Winter Hoopla - You're entered in the lottery for {fmt_day(game.date)}", body)


def email_late(row: Dict, game: Game):
    body = (
        f"Hi {row['name']},\n\n"
        f"Lottery entry for {game_name(game)} on {fmt_day(game.date)} closed {fmt_dt(game.closes_at)}, so you've been "
        "added to the end of the waitlist. When the lottery results are out, we'll email you your waitlist "
        "position. No payment is needed unless you get a spot.\n\n"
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
            f"{pickup_text()}\n"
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
        f"{pickup_text()}\n"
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
    if state == "open":
        email_entered(inserted, game)
        return True, (f"You're entered in the lottery for {game.label}! 🎟️ We'll draw names after "
                      f"{fmt_dt(game.closes_at)} and email you the result.")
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

- Signups open a week before each night and stay open for 24 hours. Then we draw a lottery for each session: winners get a spot, and everyone else goes on the waitlist in random order. Everyone gets an email with their result.
- Sign up for one session per night. If you sign up late, you'll be added to the end of the waitlist.
- We will use the full [USAG ruleset](https://usagoaltimate.org/full-rule-set), which includes **controlled contact**. See our [Winter Hoopla rules doc](https://docs.google.com/document/d/1A9NDz113Cw4qZQB8PA5RlyVzL57kmvZgU0tMvcKkz-w/edit?usp=sharing) for details.
- Molded plastic or turf cleats are fine. Bring a light, a dark, and water.
"""
    )


def render_payment_info():
    st.subheader("Payment")
    st.markdown(
        "Only pay once you have a spot. Please pay before the session or with cash at the field.\n\n"
        f"**\\{PRICE} per night recommended**, pay what you can. The bonus pickup session is included."
    )
    venmo = f"* Venmo: [@{VENMO_HANDLE}]({VENMO_URL})\n" if VENMO_ENABLED else ""
    st.markdown(
        "**Payment methods**\n"
        f"* Zelle ID: {ZELLE_CONTACT}\n"
        + venmo
        + "* Cash\n\n"
        "Please include the date of play in your payment note / description."
    )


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
            st.success(f"🎟️ Lottery entry is open until **{fmt_dt(game.closes_at)}**.")
        else:
            st.info("Lottery entry is closed. Results will be emailed soon. You can still sign up: "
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
    if state == "open":
        return f"You'll be entered in the lottery. Names are drawn after {fmt_dt(game.closes_at)}, and everyone gets an email with their result."
    if state == "closed":
        return "Lottery entry is closed, so you'll be added to the end of the waitlist."
    open_spots = game.spots - len(rows)
    if open_spots > 0:
        return f"{open_spots} spot{'s' if open_spots != 1 else ''} open, so you'll get a spot right away."
    return "Spots are full, so you'll be added to the end of the waitlist. No payment needed unless a spot opens up."


def render_signup_form(games: List[Game], rows_by_game: Dict[Tuple[date, str], List[Dict]], at: datetime):
    st.subheader("Sign up")
    choices = [g for g in games if g.state(at) in ("open", "closed", "published")]
    if not choices:
        return
    game = st.radio(
        "Session *",
        options=choices,
        format_func=lambda g: f"{fmt_day(g.date)} · {GENDER_LABELS[g.side]} ({g.time_label})",
        index=None if len(choices) > 1 else 0,
        key=f"signup_game_{games[0].week}",
    )
    if game:
        st.caption(signup_hint(game, rows_by_game[game.key], at))
    with st.form(f"signup_{games[0].week}", clear_on_submit=False):
        c1, c2 = st.columns(2)
        name = c1.text_input("Full name *")
        email = c2.text_input("Email *", help="We email you your lottery result and any waitlist updates.")
        commit = st.checkbox("I plan to attend if I get a spot, and will remove my signup ASAP if I can't make it.")
        submitted = st.form_submit_button("Sign up", type="primary")

    if submitted:
        errors = []
        if not game:
            errors.append("Choose a session.")
        if not name.strip():
            errors.append("Enter your name.")
        if "@" not in email or "." not in email.split("@")[-1]:
            errors.append("Enter a valid email address.")
        if not commit:
            errors.append("Please confirm you plan to attend.")
        if errors:
            for e in errors:
                st.error(e)
            return
        ok, msg = do_signup(game, name, email, at)
        st.session_state["flash"] = ("success" if ok else "error", msg)
        st.rerun()


def render_manage(games: List[Game], rows_by_game: Dict[Tuple[date, str], List[Dict]], at: datetime):
    st.subheader("Can't make it?")
    st.write("Enter the email you signed up with to remove your signup or waitlist spot.")
    key = f"manage_email_{games[0].week}"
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
        if st.button(f"Remove me from {game.label}", key=f"cancel_{row['id']}", type="primary"):
            st.session_state["flash"] = ("success", do_cancel(game, row, at))
            st.session_state.pop(key, None)
            st.rerun()
    if not found:
        st.info("No signup found for that email this week.")


def render_week(week: List[Game], at: datetime):
    if "flash" in st.session_state:
        kind, msg = st.session_state.pop("flash")
        getattr(st, kind)(msg)

    rows_by_game = {g.key: load_rows(g) for g in week}
    cols = st.columns(len(week))
    for col, game in zip(cols, week):
        with col:
            render_game(game, rows_by_game[game.key], at)

    if all(g.state(at) in ("upcoming", "over") for g in week):
        return
    st.divider()
    left, right = st.columns([3, 2], gap="large")
    with left:
        render_signup_form(week, rows_by_game, at)
        st.divider()
        render_manage(week, rows_by_game, at)
    with right:
        render_payment_info()
        st.image("Zelle_QR.png", caption="Zelle QR code", width=220)


def main():
    st.set_page_config(page_title="Winter Hoopla", page_icon=drive_image(FAVICON_DRIVE_ID) or "🥏", layout="wide")

    at = now()
    games = load_games()
    weeks = group_weeks(games)
    active = [w for w in weeks if min(g.opens_at for g in w) <= at < max(g.ends_at for g in w)]
    # A week whose lottery is open comes first: that's where people land from the signup email.
    active.sort(key=lambda w: (not any(g.state(at) == "open" for g in w), w[0].date))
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
        if not games:
            st.info(f"The {SESSION_LABEL} schedule is coming soon. Questions? Email {CONTACT_EMAIL}.")
            return
        if not active and not upcoming:
            st.success(f"That's a wrap on {SESSION_LABEL}. Thanks for playing! 🥏")
        render_info()
        if upcoming:
            nxt = upcoming[0]
            st.info(f"⏰ Signups for **{week_label(nxt)}** open **{fmt_dt(min(g.opens_at for g in nxt))}**.")
    st.divider()

    shown = active + past
    if not shown:
        st.caption(f"Questions or feedback? Email {CONTACT_EMAIL}.")
        return
    tabs = st.tabs([week_label(w) for w in shown])
    for tab, week in zip(tabs, shown):
        with tab:
            render_week(week, at)
    st.divider()
    st.caption(f"Questions or feedback? Email {CONTACT_EMAIL}.")


if __name__ == "__main__":
    main()
