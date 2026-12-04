-- Doggie Date: one row per signed-in person. Run in the Supabase SQL editor.
create table if not exists public.profiles (
  id          uuid primary key references auth.users(id) on delete cascade,
  first_name  text,
  profile     jsonb,      -- {size:{matters,sizes[]}, pets:{has,cats,dogs}, kids:{has,count,ages[]}, completed}
  swipes      jsonb,      -- {liked:[uid], passed:[uid], hist:[{id,kind}]}
  updated_at  timestamptz default now()
);
alter table public.profiles enable row level security;
create policy "read own profile"   on public.profiles for select using (auth.uid() = id);
create policy "insert own profile" on public.profiles for insert with check (auth.uid() = id);
create policy "update own profile" on public.profiles for update using (auth.uid() = id);
