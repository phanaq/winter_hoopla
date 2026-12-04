-- Early signups are managed directly in public.signups, so the mailing list
-- doesn't need an auto_signup column.
alter table public.mailing_list drop column if exists auto_signup;
