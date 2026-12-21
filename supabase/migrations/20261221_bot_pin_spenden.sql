-- Finanz-Bot: PIN fuer Topf-Abfragen, Tilgungen per Bot; Kategorie Spenden (nur App-Liste, kein Schema noetig)

-- PIN (4 Ziffern) nur als PBKDF2-Hash; Fehlversuche und Sperre
alter table public.fin_bot add column if not exists pin_hash text;
alter table public.fin_bot add column if not exists pin_salt text;
alter table public.fin_bot add column if not exists pin_fehler smallint not null default 0;
alter table public.fin_bot add column if not exists pin_gesperrt_bis timestamptz;

-- Die App liest nur den Kopplungsstatus; geschrieben wird fin_bot ausschliesslich von der Edge Function
-- (PIN setzen inkl. Hash). Hash und Salt sind fuer die App nicht lesbar.
revoke all on public.fin_bot from anon, authenticated;
grant select (user_id, telegram_chat_id, gekoppelt_am) on public.fin_bot to authenticated;

-- Topf-Stand fuer den Bot (Minus-Warnung, PIN-Abfrage). Nur fuer die Edge Function (service_role).
create or replace function public.bot_topf_saldo(p_user uuid, p_topf uuid)
returns numeric
language sql
stable
security invoker
set search_path = ''
as $$
    select coalesce(sum(b.betrag), 0)
      from public.fin_buchungen b
     where b.user_id = p_user and b.topf_id = p_topf
$$;
revoke execute on function public.bot_topf_saldo(uuid, uuid) from public, anon, authenticated;
grant execute on function public.bot_topf_saldo(uuid, uuid) to service_role;
