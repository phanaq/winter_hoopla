"""Fill the TEST Supabase project with fake games and players for trying out the lottery.

    .venv/bin/python scripts/seed_test_data.py           # add test weeks (keeps existing data)
    .venv/bin/python scripts/seed_test_data.py --reset   # wipe signups + games first

Reads .streamlit/secrets.toml and refuses to touch the real Winter Hoopla project.
Creates, relative to right now:
  * the next Tuesday night (WMP and MMP sessions) with entry already CLOSED (ready to draw),
    on-time entrants, a locked-in organizer and a couple of late signups;
  * the four Tuesdays after with entry OPEN until noon the Friday before, and a few entrants.
Every player email is @example.com. With [email] test_recipient set, nothing reaches them anyway.
"""
import random
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import toml
from supabase import create_client

PROD_REF = "kywdoikmrtpzhbxicnxv"  # the real project: never seed it
TZ = ZoneInfo("America/Chicago")
FIRST = ["Alex", "Sam", "Jordan", "Taylor", "Casey", "Riley", "Morgan", "Jamie", "Avery", "Quinn", "Drew",
         "Reese", "Rowan", "Skyler", "Emerson", "Hayden", "Parker", "Sage", "Blake", "Kai", "Logan", "Peyton",
         "Dana", "Robin", "Jesse", "Charlie", "Finley", "Harper", "Remy", "Shay", "Toby", "Wren", "Ari", "Bo"]
LAST = "ABCDEFGHJKLMNPRSTVWZ"


def main():
    secrets = toml.load(Path(__file__).resolve().parent.parent / ".streamlit" / "secrets.toml")["supabase"]
    if PROD_REF in secrets["url"]:
        sys.exit("secrets.toml points at the REAL Winter Hoopla project. Point it at the test project first.")
    db = create_client(secrets["url"], secrets["key"])

    if "--reset" in sys.argv:
        db.table("signups").delete().gte("id", 0).execute()
        db.table("games").delete().gte("game_date", "1900-01-01").execute()
        print("Wiped signups and games in the test project.")

    rng = random.Random()
    now = datetime.now(TZ).replace(second=0, microsecond=0)
    today = now.date()
    next_tuesday = today + timedelta(days=(1 - today.weekday()) % 7 or 7)
    names = iter(rng.sample([f"{f} {l}." for f in FIRST for l in LAST], 200))

    def player(game_date, side, created, locked=False, label=None):
        name = label or next(names)
        slug = re.sub(r"[^a-z]+", ".", name.lower()).strip(".")
        return {"session_date": game_date.isoformat(), "name": name, "gender_match": side,
                "email": f"test.{slug}.{rng.randint(100, 999)}@example.com",
                "created_at": created.isoformat(), "lottery_locked": locked}

    weeks = [
        # (tuesday, opens, closes, on-time entrants per side, late per side)
        (next_tuesday, now - timedelta(hours=26), now - timedelta(hours=2), {"mmp": 28, "wmp": 22}, 2),
        *[(d, now - timedelta(hours=26), datetime(d.year, d.month, d.day, 12, tzinfo=TZ) - timedelta(days=4),
           {"mmp": 6, "wmp": 4}, 0) for d in (next_tuesday + timedelta(weeks=i) for i in range(1, 5))],
    ]
    for game_date, opens, closes, counts, late in weeks:
        for side in ("wmp", "mmp"):
            existing = db.table("games").select("game_date").eq("game_date", game_date.isoformat()) \
                .eq("gender_match", side).execute().data
            if existing:
                print(f"{game_date} {side.upper()} already exists; skipping it (use --reset to start over).")
                continue
            db.table("games").insert({"game_date": game_date.isoformat(), "gender_match": side, "spots": 18,
                                      "opens_at": opens.isoformat(), "closes_at": closes.isoformat()}).execute()
            window = (min(closes, now) - opens).total_seconds()
            rows = [player(game_date, side, opens + timedelta(seconds=rng.uniform(60, window - 60)))
                    for _ in range(counts[side])]
            if closes < now:
                rows.append(player(game_date, side, opens - timedelta(days=1), locked=True,
                                   label=f"Organizer {side.upper()} (test)"))
                rows += [player(game_date, side, closes + timedelta(minutes=rng.randint(5, 100))) for _ in range(late)]
            rows.sort(key=lambda r: r["created_at"])  # ids in signup order, like real signups
            db.table("signups").insert(rows).execute()
            state = "closed, ready to draw" if closes < now else "open"
            print(f"{game_date} {side.upper()}: {len(rows)} signups, entry {state}")


if __name__ == "__main__":
    main()
