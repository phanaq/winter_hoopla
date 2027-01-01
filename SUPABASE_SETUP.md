# Supabase Setup

Signups are stored in the `signups` table in Supabase project `kywdoikmrtpzhbxicnxv`.
The schema lives in [`supabase/migrations/`](supabase/migrations/).

## One-time CLI setup

```bash
brew install supabase/tap/supabase
supabase login
supabase link --project-ref kywdoikmrtpzhbxicnxv   # asks for the database password
supabase db push                                    # applies migrations
```

## Secrets

Copy `.streamlit/secrets.toml.template` to `.streamlit/secrets.toml` and fill in the
**secret** key (Dashboard → Project Settings → API Keys). Paste the same contents
into Streamlit Cloud → App settings → Secrets.

The table has Row Level Security enabled with no policies, so the public/anon key
can't read player emails. The Streamlit app runs server-side, so the secret key is
never sent to browsers.

## How signups work (Session 2: weekly lottery)

- The schedule lives in the `games` table: one row per session (each Tuesday has a WMP
  session, 7:00 - 8:30pm, and an MMP session, 9:00 - 10:30pm until Feb 2, then 7:00 - 8:30pm), with
  its signup window (`opens_at` / `closes_at`: all weeks open together, and each closes at noon the Friday before) and
  `spots` (organizers included). Add and edit games on the admin app's **Lottery** page.
- Session times, price and location are constants at the top of `app.py`, repeated in
  `winter_hoopla_admin/admin_logic.py`. Change both.
- Each email can hold one active signup per night (WMP or MMP), enforced by a unique index.
- Players enter their email first. If it has a signup this season, they go straight to their weeks; if not, they
  give their name and pick WMP or MMP. Nothing is saved until they sign up for a week. There's no password.
- The first page also lists who's playing and waitlisted for the next night, from publishing until 7pm that night.
- Each week shows whether they're signed up, with a button to join or leave. Entering or leaving
  a lottery sends no email; the first one they get is their result. The site doesn't show who or how many have entered.
- Between noon Friday and publishing, the week says the lottery is being processed and nobody can join or leave.
  The roster and waitlist appear once results are published, and signups stop when the session starts.
- After entry closes (Friday noon), the organizer clicks **Draw** in the admin app, then publishes at 2pm.
  The site and emails promise 2pm (`RESULTS_TIME`), but nothing publishes by itself. Draw writes
  `signups.lottery_rank` (locked-in organizers first, then everyone else at random). The order stays
  private: the organizer can move or remove people, then **Publish & email**, which sets
  `games.published_at`, shows the roster and waitlist on the site and emails everyone their result.
  `result_emailed_at` records who has been emailed, so publishing or resending never double-sends.
- The roster and waitlist are ordered by `lottery_rank` (unranked last), then `id`. People who sign
  up after results are out have no rank, so they join the end of the waitlist. Session 1 rows have no
  rank, so they keep their signup order.
- After publishing, cancelling on the site moves the next person up and emails them, as before.
- Payment is on the honor system: $18 per night recommended, pay what you can, before the session
  or in cash at the field. The bonus mixed/pickup session (8:30 - 9:00pm, January only) is free
  for that night's players.

## Testing with the test project

Point `.streamlit/secrets.toml` (here and in `winter_hoopla_admin`) at the **test** Supabase
project and set `test_recipient` under `[email]`, so every email goes to that address with the real
recipient in the subject. Run every file in `supabase/migrations/` in the test project's SQL Editor
(not `supabase db push`, which is linked to the real project). Then:

```bash
.venv/bin/python scripts/seed_test_data.py --reset   # fake games and players; refuses the real project
.venv/bin/streamlit run app.py
```

```bash
HOOPLA_NOW="2027-01-05 21:00" .venv/bin/streamlit run app.py   # view the site at another time
```

## Handy queries (SQL editor)

```sql
-- This week's active signups in order
select name, email, gender_match, payment_method, paid_verified, created_at
from signups
where session_date = '2026-11-16' and cancelled_at is null
order by lottery_rank nulls last, id;
```

## Previewing other times locally

```bash
HOOPLA_NOW="2026-11-13 17:05" streamlit run app.py
```

## Scheduled emails

`reminders.py`, run by `.github/workflows/reminders.yml`, sends (Central time; GitHub can run late):

- **Tuesday, about 8am:** everyone with a spot that night.
- **Wednesday, about 10am:** the whole list, saying signups are open for next Tuesday.
- **Friday, about 3pm** (tries again at 5pm and Saturday 10am): only if spots are left after both sessions are
  published. Goes to people on the whole list whose **Gender match** has open spots, except anyone already signed up
  that night. If results aren't published yet the
  run fails, so GitHub emails the repo owner.

The whole list is everyone with **Session 2** ticked in the signup Google Sheet, plus anyone with a Session 2 signup.
To take someone off, add a **No emails** checkbox column to the sheet and tick it for them.

Setup, once: run `supabase/migrations/20261229000000_sent_emails.sql` in the SQL Editor, then add these repository
secrets in GitHub (Settings > Secrets and variables > Actions): `SUPABASE_URL`, `SUPABASE_KEY`, `SENDER_EMAIL`,
`SENDER_PASSWORD`, `SIGNUP_SHEET_CSV_URL` (the sheet's File > Share > Publish to web link, as CSV). Until all five
are set, nothing is sent. To try it, run **Hoopla emails** from the Actions tab with mode `preview`, which sends one
copy to the Hoopla inbox. To stop the emails, disable that workflow there. GitHub also disables schedules after 60
days without a commit to the repo.

## Email wording

Edit it on the admin app's **Emails** page (needs `supabase/migrations/20270101000000_email_templates.sql`). Saved
versions are used right away by both apps and the scheduled emails. The original texts are in `email_text.py`, which
must stay identical in this repo and `winter_hoopla_admin`.
