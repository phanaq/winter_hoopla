-- Who has been sent each scheduled email (reminders.py), so a retry never emails anyone twice.
-- Safe to run more than once.
create table if not exists public.sent_emails (
    kind     text        not null check (kind in ('tuesday', 'wednesday', 'friday')),
    night    date        not null,
    email    text        not null check (email = lower(email)),
    sent_at  timestamptz not null default now(),
    primary key (kind, night, email)
);

alter table public.sent_emails enable row level security;  -- no policies: only the secret key can read it
