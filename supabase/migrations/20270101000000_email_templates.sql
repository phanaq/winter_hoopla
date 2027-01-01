-- Edited wording of the automatic emails, saved by the admin app's Emails page. Safe to run more than once.
-- An email with no row here uses its original text in email_text.py.
create table if not exists public.email_templates (
    key         text        primary key,
    subject     text        not null default '',
    body        text        not null,
    updated_at  timestamptz not null default now()
);

alter table public.email_templates enable row level security;  -- no policies: only the secret key can read it
