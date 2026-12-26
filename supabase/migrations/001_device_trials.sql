-- ReFill Server-Side Free Trial Tracking Schema (Supabase / PostgreSQL)
-- Run this migration in the Supabase SQL Editor before deploying the Vercel proxy.

create table if not exists public.device_trials (
  device_id text primary key,
  uses_remaining integer not null default 12 check (uses_remaining >= 0),
  created_at timestamptz not null default now(),
  last_used_at timestamptz not null default now(),
  ip_hash text not null
);

-- Fast 30-day abuse-prevention lookups by hashed client IP
create index if not exists idx_device_trials_ip_hash_created_at
  on public.device_trials (ip_hash, created_at desc);

-- Lock down table from direct anon/authenticated browser access;
-- only the Vercel serverless proxy using SUPABASE_SERVICE_ROLE_KEY may access it.
alter table public.device_trials enable row level security;

-- Atomic check + IP-rate-limit + decrement RPC (eliminates concurrent race conditions)
create or replace function public.consume_device_trial(
  p_device_id text,
  p_ip_hash text,
  p_default_uses integer default 12,
  p_max_devices_per_ip integer default 2
)
returns table (
  allowed boolean,
  status text,
  uses_remaining integer
)
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_remaining integer;
  v_recent_ip_devices integer;
begin
  -- Serialize concurrent requests for the same device_id or ip_hash
  perform pg_advisory_xact_lock(hashtext('device_trials:dev:' || p_device_id));

  select dt.uses_remaining
    into v_remaining
  from public.device_trials dt
  where dt.device_id = p_device_id
  for update;

  if not found then
    perform pg_advisory_xact_lock(hashtext('device_trials:ip:' || p_ip_hash));

    select count(*)
      into v_recent_ip_devices
    from public.device_trials dt
    where dt.ip_hash = p_ip_hash
      and dt.created_at >= (now() - interval '30 days');

    if v_recent_ip_devices >= p_max_devices_per_ip then
      return query select false, 'TRIAL_IP_LIMIT_EXCEEDED'::text, 0;
      return;
    end if;

    v_remaining := greatest(0, p_default_uses - 1);
    insert into public.device_trials (device_id, uses_remaining, created_at, last_used_at, ip_hash)
    values (p_device_id, v_remaining, now(), now(), p_ip_hash);

    return query select true, 'CREATED_AND_CONSUMED'::text, v_remaining;
    return;
  end if;

  if v_remaining <= 0 then
    return query select false, 'TRIAL_EXHAUSTED'::text, 0;
    return;
  end if;

  v_remaining := v_remaining - 1;
  update public.device_trials dt
     set uses_remaining = v_remaining,
         last_used_at = now()
   where dt.device_id = p_device_id;

  return query select true, 'CONSUMED'::text, v_remaining;
end;
$$;

-- Refund 1 trial credit if the upstream Gemini API call fails after decrementing
create or replace function public.refund_device_trial(
  p_device_id text,
  p_max_uses integer default 12
)
returns integer
language plpgsql
security definer
set search_path = public, pg_temp
as $$
declare
  v_remaining integer;
begin
  update public.device_trials dt
     set uses_remaining = least(p_max_uses, dt.uses_remaining + 1),
         last_used_at = now()
   where dt.device_id = p_device_id
  returning dt.uses_remaining into v_remaining;

  return coalesce(v_remaining, 0);
end;
$$;

-- Restrict SECURITY DEFINER RPCs exclusively to the backend service_role
revoke all on function public.consume_device_trial(text, text, integer, integer) from public, anon, authenticated;
grant execute on function public.consume_device_trial(text, text, integer, integer) to service_role;

revoke all on function public.refund_device_trial(text, integer) from public, anon, authenticated;
grant execute on function public.refund_device_trial(text, integer) to service_role;
