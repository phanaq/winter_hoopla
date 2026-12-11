-- Session 2: weekly lottery signups. Safe to run more than once.
--
-- Each game (one date, one gender match) has a row in `games` with its signup
-- window and number of spots. Players enter during the window; the organizer
-- runs the draw in the admin app, which writes `signups.lottery_rank`, then
-- publishes. The roster and waitlist are ordered by lottery_rank (nulls last),
-- then id, so Session 1 rows (no rank) keep their signup order, and late
-- signups join the end of the waitlist.

create table if not exists public.games (
    game_date     date        primary key,
    gender_match  text        not null check (gender_match in ('mmp', 'wmp')),
    opens_at      timestamptz not null,
    closes_at     timestamptz not null,
    spots         integer     not null default 18 check (spots >= 0),  -- organizers included
    drawn_at      timestamptz,  -- set by the draw; ranks are private until published_at
    published_at  timestamptz,  -- results visible on the site and emails sent
    check (closes_at > opens_at)
);

alter table public.games enable row level security;  -- no policies: only the secret key can read it

-- Position after the draw (1 = first pick). Null = not drawn, or signed up late.
alter table public.signups add column if not exists lottery_rank integer;
-- Organizers / players added by hand who skip the draw and go to the top.
alter table public.signups add column if not exists lottery_locked boolean not null default false;
-- When this player's lottery result email went out, so publishing twice never double-sends.
alter table public.signups add column if not exists result_emailed_at timestamptz;
