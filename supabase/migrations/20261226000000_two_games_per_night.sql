-- Session 2 moved to Tuesday nights with a WMP and an MMP session on the same date,
-- so a game is identified by date + gender match. Safe to run more than once.
-- (signups_one_active_per_email still applies: one signup per person per night.)
alter table public.games drop constraint if exists games_pkey;
alter table public.games add constraint games_pkey primary key (game_date, gender_match);
