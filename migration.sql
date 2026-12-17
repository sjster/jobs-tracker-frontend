-- Run once in the Supabase SQL editor. Adds the fields read from screenshots.
alter table public.saved_jobs
  add column if not exists location   text,
  add column if not exists applicants text,
  add column if not exists posted     text,  -- as shown, e.g. "2 weeks ago" (relative to created_at)
  add column if not exists easy_apply boolean;  -- null = unknown

-- Keep the applied date when a job moves from applied to rejected or blocked.
-- The table currently clears applied_at on any status other than 'applied'. This trigger restores it.
-- Postgres runs BEFORE triggers in name order, so the "zz_" prefix makes this one run last.
-- Moving a job back to 'saved' still clears the date.
create or replace function public.keep_saved_jobs_applied_at()
returns trigger language plpgsql as $$
begin
  if new.status <> 'saved' and old.applied_at is not null then
    new.applied_at := old.applied_at;
  end if;
  return new;
end;
$$;

drop trigger if exists zz_keep_applied_at on public.saved_jobs;
create trigger zz_keep_applied_at
  before update on public.saved_jobs
  for each row execute function public.keep_saved_jobs_applied_at();
