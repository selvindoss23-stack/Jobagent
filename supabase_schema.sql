-- Run this once in your free Supabase SQL Editor
create table if not exists applications (
  job_id text primary key,
  title text not null,
  company text not null,
  location text,
  source text,
  url text not null,
  match_score integer default 0,
  eligible boolean default false,
  submission_status text not null,
  submission_method text default 'none',
  resume_url text,
  notes text default '',
  updated_at timestamptz default now()
);

create table if not exists agent_configs (
  config_key text primary key,
  config_json jsonb not null,
  updated_at timestamptz default now()
);
