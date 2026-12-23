-- Claude-Assistent im Finanz-Bot: Freischaltung per PIN (15 Min.), Gespraechsverlauf, Topf-Staende

alter table public.fin_bot add column if not exists assistent_bis timestamptz;
alter table public.fin_bot add column if not exists verlauf jsonb not null default '[]'::jsonb;
alter table public.fin_bot add column if not exists verlauf_am timestamptz;

-- Aktuelle Staende aller aktiven Toepfe (Fonds zum letzten Kurs). Nur fuer die Edge Function.
create or replace function public.bot_salden(p_user uuid)
returns jsonb
language sql
stable
security invoker
set search_path = ''
as $$
    with k as (
        select id, name, bewertung from public.fin_konten where user_id = p_user and aktiv
    ), kurs as (
        select distinct on (konto_id) konto_id, kurs
          from public.fin_kurse where user_id = p_user order by konto_id, datum desc
    ), s as (
        select topf_id, sum(betrag) as einstand, sum(coalesce(anteile, 0)) as anteile
          from public.fin_buchungen where user_id = p_user group by topf_id
    )
    select coalesce(jsonb_agg(jsonb_build_object(
               'konto_id', k.id, 'konto', k.name, 'topf_id', t.id, 'topf', t.name, 'sparte', t.sparte,
               'fonds', k.bewertung = 'anteile',
               'wert', round(case when k.bewertung = 'anteile' and kurs.kurs is not null
                                  then coalesce(s.anteile, 0) * kurs.kurs else coalesce(s.einstand, 0) end, 2))
             order by k.name, t.name), '[]'::jsonb)
      from public.fin_toepfe t
      join k on k.id = t.konto_id
      left join s on s.topf_id = t.id
      left join kurs on kurs.konto_id = k.id
     where t.aktiv and t.user_id = p_user
$$;
revoke execute on function public.bot_salden(uuid) from public, anon, authenticated;
grant execute on function public.bot_salden(uuid) to service_role;
