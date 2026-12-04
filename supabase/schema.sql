-- Doggie Date database. Paste the whole file into the Supabase SQL editor and run it.
-- Safe to run again: it creates what's missing and replaces the access rules.

-- 1. Adopter profiles: one row per signed-in person.
create table if not exists public.profiles (
  id          uuid primary key references auth.users(id) on delete cascade,
  first_name  text,
  profile     jsonb,      -- {size:{matters,sizes[]}, pets:{has,cats,dogs}, kids:{has,count,ages[]}, completed}
  swipes      jsonb,      -- {liked:[uid], passed:[uid], hist:[{id,kind}]}
  updated_at  timestamptz default now()
);
alter table public.profiles enable row level security;

-- 2. Activity events written by the adopter app and read by shelter.html.
create table if not exists public.events (
  id               uuid primary key default gen_random_uuid(),
  ts               timestamptz not null default now(),
  user_id          uuid references auth.users(id) on delete set null default auth.uid(),
  email            text,
  first_name       text,
  type             text not null,   -- login, app_open, card_view, profile_view, match, pass, undo, unmatch, link_click, ...
  dog_uid          text,            -- e.g. "sfspca:62137044", "muttville:14754"
  dog_name         text,
  shelter          text,            -- "muttville" | "sfspca"
  session_started  timestamptz,
  device_id        text,
  device           text,            -- e.g. "iPhone · Safari"
  data             jsonb not null default '{}'::jsonb
);
create index if not exists events_ts_idx   on public.events (ts);
create index if not exists events_dog_idx  on public.events (dog_uid);
create index if not exists events_user_idx on public.events (user_id);
alter table public.events enable row level security;

-- 3. Shelter staff: email addresses allowed to read all activity in shelter.html.
create table if not exists public.shelter_staff (
  email     text primary key check (email = lower(email)),
  shelter   text,                   -- informational for now; staff see every shelter and filter in the app
  added_at  timestamptz default now()
);
alter table public.shelter_staff enable row level security;

create or replace function public.is_staff() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.shelter_staff where email = lower(auth.jwt() ->> 'email'));
$$;
revoke all on function public.is_staff() from public, anon;
grant execute on function public.is_staff() to authenticated;

-- 4. Access rules (row-level security).
drop policy if exists "read own profile"    on public.profiles;
drop policy if exists "insert own profile"  on public.profiles;
drop policy if exists "update own profile"  on public.profiles;
drop policy if exists "staff read profiles" on public.profiles;
create policy "read own profile"    on public.profiles for select to authenticated using (auth.uid() = id);
create policy "insert own profile"  on public.profiles for insert to authenticated with check (auth.uid() = id);
create policy "update own profile"  on public.profiles for update to authenticated using (auth.uid() = id);
create policy "staff read profiles" on public.profiles for select to authenticated using (public.is_staff());

drop policy if exists "add own events"    on public.events;
drop policy if exists "staff read events" on public.events;
create policy "add own events"    on public.events for insert to authenticated with check (user_id = auth.uid());
create policy "staff read events" on public.events for select to authenticated using (public.is_staff());
-- No update or delete policies: events can't be changed or removed from the apps.

drop policy if exists "staff see own row" on public.shelter_staff;
create policy "staff see own row" on public.shelter_staff for select to authenticated using (email = lower(auth.jwt() ->> 'email'));
-- Staff rows are added in this SQL editor only, for example:
--   insert into public.shelter_staff (email, shelter) values ('someone@muttville.org', 'muttville');

-- 5. Table privileges. Supabase projects created after May 2026 don't expose new tables to the
--    REST API automatically, so grant the signed-in role exactly what the apps use. RLS above still
--    decides which rows each person can see. The anon role gets nothing.
grant select, insert, update on public.profiles      to authenticated;
grant select, insert         on public.events        to authenticated;
grant select                 on public.shelter_staff to authenticated;
