-- Random Chat Bot schema for Supabase (public)
-- Run this in Supabase SQL Editor once.

create table if not exists public.users (
  telegram_id bigint primary key,
  language text check (language in ('uz', 'ru')),
  gender text check (gender in ('male', 'female')),
  age_group text check (age_group in ('18-25', '25-35', '35+')),
  status text not null default 'new',
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now())
);

create or replace function public.set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = timezone('utc', now());
  return new;
end;
$$;

drop trigger if exists trg_users_set_updated_at on public.users;
create trigger trg_users_set_updated_at
before update on public.users
for each row
execute function public.set_updated_at();

create table if not exists public.queue (
  telegram_id bigint primary key references public.users(telegram_id) on delete cascade,
  gender text not null check (gender in ('male', 'female')),
  age_group text not null check (age_group in ('18-25', '25-35', '35+')),
  created_at timestamptz not null default timezone('utc', now())
);

create index if not exists idx_queue_gender on public.queue(gender);

create table if not exists public.chats (
  id bigserial primary key,
  user1 bigint not null references public.users(telegram_id) on delete cascade,
  user2 bigint not null references public.users(telegram_id) on delete cascade,
  active boolean not null default true,
  created_at timestamptz not null default timezone('utc', now()),
  ended_at timestamptz,
  constraint chats_user_not_same check (user1 <> user2),
  constraint chats_user_order check (user1 < user2)
);

create unique index if not exists uq_chats_active_pair
  on public.chats(user1, user2)
  where active;

create index if not exists idx_chats_user1_active
  on public.chats(user1)
  where active;

create index if not exists idx_chats_user2_active
  on public.chats(user2)
  where active;
