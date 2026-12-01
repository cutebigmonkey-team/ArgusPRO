-- Durable Franchuk credentials and sessions. Passwords are hash+salt only.
create table if not exists auth_users (
  username text primary key,
  display text not null,
  enabled boolean not null default true,
  version integer not null default 1,
  role text not null default 'reader',
  salt text,
  hash text,
  must_change boolean not null default false,
  temp_expires bigint,
  created_at bigint not null
);

create table if not exists auth_sessions (
  id text primary key,
  username text not null,
  display text not null,
  version integer not null,
  role text not null,
  must_change boolean not null default false,
  expires bigint not null
);

create index if not exists auth_sessions_username_idx on auth_sessions (username);
create index if not exists auth_sessions_expires_idx on auth_sessions (expires);

create table if not exists auth_meta (
  key text primary key,
  value text not null
);
