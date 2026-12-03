-- Durable Franchuk credentials and sessions. Passwords are hash+salt only.
-- Compatible with Postgres and Cloudflare D1.
create table if not exists auth_users (
  username text primary key,
  display text not null,
  enabled integer not null default 1,
  version integer not null default 1,
  role text not null default 'reader',
  salt text,
  hash text,
  must_change integer not null default 0,
  temp_expires integer,
  created_at integer not null
);

create table if not exists auth_sessions (
  id text primary key,
  username text not null,
  display text not null,
  version integer not null,
  role text not null,
  must_change integer not null default 0,
  expires integer not null
);

create index if not exists auth_sessions_username_idx on auth_sessions (username);
create index if not exists auth_sessions_expires_idx on auth_sessions (expires);

create table if not exists auth_meta (
  key text primary key,
  value text not null
);
