-- Finanz-Bot (Telegram + Chat im Tool): Kopplung, offene Rueckfragen, Lernregeln.
-- Die Edge Function "finanz-bot" arbeitet mit dem Service-Key und schraenkt sich selbst
-- auf den gekoppelten Nutzer ein: nur Ein-/Ausgaben/Tankungen eintragen und eigene
-- Bot-Buchungen rueckgaengig machen. Kontostaende liest sie nicht.

create table if not exists public.fin_bot (
    user_id uuid primary key default auth.uid() references auth.users (id) on delete cascade,
    telegram_chat_id bigint unique,
    gekoppelt_am timestamptz
);
create table if not exists public.fin_bot_kopplung (
    code text primary key check (length(code) between 6 and 16),
    user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
    gueltig_bis timestamptz not null default now() + interval '15 minutes'
);
-- Offene Rueckfragen (z. B. "Welcher Topf?") bis zur Antwort per Knopf
create table if not exists public.fin_bot_offen (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users (id) on delete cascade,
    eintrag jsonb not null,
    erstellt_am timestamptz not null default now()
);
-- Lernregeln: Haendler/Quelle -> Kategorie und Topf
alter table public.fin_haendler_regeln add column if not exists topf_id uuid;
alter table public.fin_haendler_regeln add column if not exists art text not null default 'ausgabe'
    check (art in ('ausgabe', 'einnahme'));

do $$
declare t text;
begin
    foreach t in array array['fin_bot', 'fin_bot_kopplung', 'fin_bot_offen'] loop
        execute format('alter table public.%I enable row level security', t);
        execute format('revoke all on public.%I from anon', t);
        execute format('grant select, insert, update, delete on public.%I to authenticated', t);
        execute format('drop policy if exists "Eigene Zeilen" on public.%I', t);
        execute format('create policy "Eigene Zeilen" on public.%I for all to authenticated
            using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id)', t);
        execute format('drop policy if exists "Nur mit 2FA und Freischaltung" on public.%I', t);
        execute format('create policy "Nur mit 2FA und Freischaltung" on public.%I
            as restrictive for all to authenticated
            using ((select auth.jwt() ->> ''aal'') = ''aal2''
                   and coalesce(((select auth.jwt()) -> ''app_metadata'' ->> ''finanzen'')::boolean, false))
            with check ((select auth.jwt() ->> ''aal'') = ''aal2''
                        and coalesce(((select auth.jwt()) -> ''app_metadata'' ->> ''finanzen'')::boolean, false))', t);
    end loop;
end $$;

-- Letzte Bot-Aktionen (fuer "Rueckgaengig" und Korrekturen wie "war Freizeit")
alter table public.fin_bot add column if not exists letzte jsonb not null default '[]'::jsonb;

-- Artikel-Regeln (z. B. "L&M Blue" -> Freizeit) fuer die Aufteilung von Kassenbons
alter table public.fin_haendler_regeln drop constraint if exists fin_haendler_regeln_art_check;
alter table public.fin_haendler_regeln add constraint fin_haendler_regeln_art_check
    check (art in ('ausgabe', 'einnahme', 'artikel'));
