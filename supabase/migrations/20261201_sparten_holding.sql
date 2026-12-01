-- Sparten-Umbau: DailyFinance wird zur Holding, die Bereiche (FuelBudget,
-- DailyBudget, Fixkosten, Vermoegen, Kleidung, Bildung, Geschenke) zu Sparten.
--
-- Rein additiv: aeltere App-Staende laufen mit diesen Spalten unveraendert weiter.

-- Jeder Topf gehoert genau einer Sparte. Nur dort kann auf ihn gebucht werden
-- (Ausgaben). Die Holding sieht alles und verteilt Kapital (Umbuchungen).
alter table public.fin_toepfe
    add column if not exists sparte text
        check (sparte is null or sparte in ('holding', 'fuel', 'daily', 'fixkosten', 'vermoegen',
                                            'kleidung', 'bildung', 'geschenke')),
    -- Farbe/Gruppe im Vermoegen: Ertrag, Wachstum (Depot + Cash), Spekulation, Ausnahmezustand
    add column if not exists vermoegen_klasse text
        check (vermoegen_klasse is null or vermoegen_klasse in ('ertrag', 'wachstum', 'spekulation', 'krise')),
    -- Reihenfolge im Notfall (1 = zuerst). null = nicht angreifbar (Fixkosten, Krisenreserve).
    add column if not exists notfall_rang smallint
        check (notfall_rang is null or notfall_rang between 1 and 50),
    -- Zaehlt in FuelBudget zu "Was kostet mich das Auto wirklich?" (z. B. KFZ-Versicherung)
    add column if not exists auto_kosten boolean not null default false,
    -- Strukturbruch: Prognosen dieses Topfes nutzen nur Ausgaben ab diesem Datum
    -- (z. B. Umzug, Semesterferien)
    add column if not exists prognose_ab date;

-- Budget-Positionen, deren Monatsbetrag aus der Prognose der eigenen Ausgaben
-- kommt (DailyBudget: Essen, Freizeit). Gegenstueck zu prognose_fuelbudget.
alter table public.fin_fixkosten
    add column if not exists prognose_eigen boolean not null default false;

alter table public.fin_fixkosten
    drop constraint if exists fin_fixkosten_eine_prognose;
alter table public.fin_fixkosten
    add constraint fin_fixkosten_eine_prognose check (not (prognose_eigen and prognose_fuelbudget));

create index if not exists fin_toepfe_sparte on public.fin_toepfe (user_id, sparte);
