-- Bon-Scan, CSV-Abgleich (Trading 212) und Strukturbruch fuer FuelBudget.

-- 1. FuelBudget: Einstellungen pro Nutzer (fuer alle FuelBudget-Nutzer, ohne 2FA)
create table if not exists public.fuel_einstellungen (
    user_id uuid primary key default auth.uid() references auth.users (id) on delete cascade,
    -- Strukturbruch (Umzug, neuer Job): Ab 4 Wochen danach zaehlen nur noch neue Wochen
    prognose_ab date,
    geaendert_am timestamptz not null default now()
);
alter table public.fuel_einstellungen enable row level security;
revoke all on public.fuel_einstellungen from anon;
grant select, insert, update, delete on public.fuel_einstellungen to authenticated;
drop policy if exists "Eigene Zeilen" on public.fuel_einstellungen;
create policy "Eigene Zeilen" on public.fuel_einstellungen
    for all to authenticated
    using ((select auth.uid()) = user_id) with check ((select auth.uid()) = user_id);

-- 2. Belege (gescannte Kassenbons/Rechnungen) und ihre Positionen
create table if not exists public.fin_belege (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
    datum date not null,
    haendler text check (haendler is null or length(haendler) <= 120),
    summe numeric not null,
    bild_pfad text,                 -- Pfad im Storage-Bucket "belege" (nur wenn gespeichert)
    empfehlung text,                -- KI-Empfehlung zum Aufbewahren (mit Begruendung)
    notiz text,
    erstellt_am timestamptz not null default now(),
    unique (id, user_id)
);
create table if not exists public.fin_beleg_positionen (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
    beleg_id uuid not null,
    text text not null check (length(text) between 1 and 200),
    betrag numeric not null,
    kategorie text,
    buchung_id uuid references public.fin_buchungen (id) on delete set null,
    foreign key (beleg_id, user_id) references public.fin_belege (id, user_id) on delete cascade
);
create index if not exists fin_beleg_positionen_beleg on public.fin_beleg_positionen (beleg_id);
create index if not exists fin_beleg_positionen_buchung on public.fin_beleg_positionen (buchung_id);

alter table public.fin_buchungen add column if not exists beleg_id uuid;
alter table public.fin_buchungen drop constraint if exists fin_buchungen_beleg_fkey;
alter table public.fin_buchungen add constraint fin_buchungen_beleg_fkey
    foreign key (beleg_id, user_id) references public.fin_belege (id, user_id) on delete set null (beleg_id);
create index if not exists fin_buchungen_beleg on public.fin_buchungen (beleg_id);

-- 3. CSV-Abgleich: welche Zeitraeume schon abgeglichen sind (fuer die Erinnerung)
--    und gelernte Zuordnungen Haendler -> Kategorie
create table if not exists public.fin_csv_importe (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
    konto_id uuid not null,
    von date not null,
    bis date not null,
    zeilen integer not null default 0,
    erstellt_am timestamptz not null default now(),
    foreign key (konto_id, user_id) references public.fin_konten (id, user_id) on delete cascade
);
create table if not exists public.fin_haendler_regeln (
    user_id uuid not null default auth.uid() references auth.users (id) on delete cascade,
    haendler text not null check (length(haendler) between 1 and 120),
    kategorie text not null,
    geaendert_am timestamptz not null default now(),
    primary key (user_id, haendler)
);

-- RLS wie bei allen fin_* Tabellen: eigene Zeilen, nur mit 2FA und Freischaltung
do $$
declare t text;
begin
    foreach t in array array['fin_belege', 'fin_beleg_positionen', 'fin_csv_importe', 'fin_haendler_regeln'] loop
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

-- 4. Privater Storage-Bucket fuer Belegbilder: Pfad <user_id>/<beleg_id>.jpg
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('belege', 'belege', false, 10485760, array['image/jpeg', 'image/png', 'image/webp', 'application/pdf'])
on conflict (id) do nothing;

drop policy if exists "Belege: eigene Dateien" on storage.objects;
create policy "Belege: eigene Dateien" on storage.objects
    for all to authenticated
    using (bucket_id = 'belege' and (storage.foldername(name))[1] = (select auth.uid())::text
           and (select auth.jwt() ->> 'aal') = 'aal2'
           and coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'finanzen')::boolean, false))
    with check (bucket_id = 'belege' and (storage.foldername(name))[1] = (select auth.uid())::text
                and (select auth.jwt() ->> 'aal') = 'aal2'
                and coalesce(((select auth.jwt()) -> 'app_metadata' ->> 'finanzen')::boolean, false));
