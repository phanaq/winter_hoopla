-- Friday "signups are open" automation (weekly_open.py, run by GitHub Actions).
-- Kept in the database, not the code, because the repo is public.

-- Who gets the Friday email. Set auto_signup to 'mmp' or 'wmp' to put that
-- person on the roster automatically every week, before signups open.
create table if not exists public.mailing_list (
    email        text primary key check (email = lower(email)),
    name         text not null,
    subscribed   boolean not null default true,
    auto_signup  text check (auto_signup in ('mmp', 'wmp')),
    notes        text,
    created_at   timestamptz not null default now()
);

-- One row per Monday once its Friday email has gone out, so a re-run never
-- sends it twice.
create table if not exists public.announcements (
    session_date  date primary key,
    sent_at       timestamptz not null default now(),
    recipients    integer not null
);

alter table public.mailing_list enable row level security;   -- no policies: secret key only
alter table public.announcements enable row level security;
