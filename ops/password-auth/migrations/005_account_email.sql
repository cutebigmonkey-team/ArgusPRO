alter table auth_users add column verified_email text;
alter table auth_users add column organization text;
create unique index auth_users_verified_email on auth_users(verified_email);

create table auth_email_codes (
  purpose text not null,
  email text not null,
  digest text not null unique,
  issued_at integer not null,
  expires integer not null,
  username text,
  version integer,
  primary key (purpose, email)
);
create index auth_email_codes_expiry on auth_email_codes(expires);

create table auth_email_limits (
  bucket text primary key,
  expires integer not null,
  attempts integer not null
);
