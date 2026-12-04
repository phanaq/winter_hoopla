-- The Friday email's recipients now come from the signup Google Sheet
-- ("Session 1" column, read via SIGNUP_SHEET_CSV_URL), so this table is unused.
-- public.announcements stays: it stops a week's email from going out twice.
drop table if exists public.mailing_list;
