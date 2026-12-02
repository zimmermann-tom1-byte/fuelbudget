"""Karten-Abgleich mit dem CSV-Export von Trading 212.

Einmal im Monat den Export hochladen: Das Tool sucht zu jeder Kartenzahlung die
passende Buchung (gleicher Betrag, Datum +-3 Tage) und zeigt
- Kartenzahlungen, die im Tool fehlen (mit Vorschlag fuer die Kategorie),
- Buchungen im Tool ohne Kartenzahlung (doppelt? anderes Konto?).
Zugeordnete Kategorien merkt sich das Tool je Haendler (fin_haendler_regeln).
Ohne API, ohne Zugriff auf das Konto: nur die Datei, die du selbst exportierst.
"""

from __future__ import annotations

import calendar
import io
import re
from datetime import date

import pandas as pd
import streamlit as st

TOLERANZ_TAGE = 3

# Haendler, die immer in eine Kategorie gehoeren (Kleinschreibung, Teilstring)
NAMENS_REGELN = [
    (("studierendenwerk", "stwdo", "mensa"), "Essen"),
    (("mcdonald", "subway", "burger king", "kfc", "domino", "pizza"), "Freizeit"),
    (("rewe", "netto", "aldi", "lidl", "edeka", "kaufland", "penny", "hit", "frilling", "bäcker", "baecker"), "Essen"),
    (("dm-drogerie", "dm drogerie", "rossmann", "müller", "apotheke"), "Gesundheit & Pflege"),
    (("thalia", "mcpaper", "hugendubel"), "Bildung"),
    (("snipes", "jd sports", "h&m", "zara", "primark", "c&a", "deichmann"), "Kleidung"),
    (("shell", "aral", "esso", "jet", "sb tank", "total", "avia", "star"), "Auto"),
]
MCC_REGELN = {"AUTOMOBILE": "Auto", "CLOTHING_STORES": "Kleidung", "RESTAURANTS": "Freizeit"}


def einlesen(datei: bytes) -> pd.DataFrame:
    """Trading-212-Export -> Kartenzahlungen (datum lokal, betrag negativ, haendler, mcc, ref)."""
    roh = pd.read_csv(io.BytesIO(datei))
    roh.columns = [c.strip() for c in roh.columns]
    noetig = {"Action", "Time (UTC)", "Gross Total"}
    if not noetig.issubset(roh.columns):
        raise ValueError("Das sieht nicht nach einem Trading-212-Export aus (Spalten Action, Time (UTC), Gross Total fehlen).")
    karte = roh[roh["Action"].astype(str).str.lower().str.startswith("card")].copy()
    zeit = pd.to_datetime(karte["Time (UTC)"], utc=True).dt.tz_convert("Europe/Berlin")
    return pd.DataFrame({
        "datum": zeit.dt.tz_localize(None).dt.normalize(),
        "betrag": pd.to_numeric(karte["Gross Total"], errors="coerce").round(2),
        "haendler": karte.get("Merchant name", pd.Series("", index=karte.index)).fillna("").astype(str).str.strip(),
        "mcc": karte.get("Merchant category", pd.Series("", index=karte.index)).fillna("").astype(str),
        "ref": karte.get("ID", pd.Series(range(len(karte)), index=karte.index)).astype(str),
    }).dropna(subset=["betrag"]).sort_values("datum").reset_index(drop=True)


def kategorie_vorschlag(haendler: str, mcc: str, regeln: dict[str, str]) -> str | None:
    if haendler in regeln:
        return regeln[haendler]
    h = haendler.lower()
    for muster, kat in NAMENS_REGELN:
        if any(re.search(rf"(?<![\w]){re.escape(m)}(?![\w])", h) for m in muster):
            return kat
    return MCC_REGELN.get(mcc)


def abgleichen(karte: pd.DataFrame, buchungen: pd.DataFrame, konto_id: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Ordnet Kartenzahlungen Buchungen zu. Gescannte Belege, die auf mehrere
    Kategorien aufgeteilt wurden, zaehlen als eine Zahlung (Summe je beleg_id).
    Liefert (karte mit Spalte 'buchung' (None = fehlt), Buchungen ohne Kartenzahlung)."""
    if karte.empty:
        return karte.assign(buchung=None), buchungen.iloc[0:0]
    von, bis = karte["datum"].min() - pd.Timedelta(days=TOLERANZ_TAGE), karte["datum"].max() + pd.Timedelta(days=TOLERANZ_TAGE)
    bu = buchungen[(buchungen["konto_id"] == konto_id) & (buchungen["typ"] == "ausgabe")
                   & (buchungen["datum"] >= von) & (buchungen["datum"] <= bis)].copy()
    bu["schluessel"] = bu["beleg_id"].where(bu["beleg_id"].notna(), bu["id"]) if "beleg_id" in bu.columns else bu["id"]
    kandidaten = bu.groupby("schluessel").agg(datum=("datum", "min"), betrag=("betrag", "sum"),
                                              text=("beschreibung", "first")).reset_index()
    kandidaten["betrag"] = kandidaten["betrag"].round(2)
    frei = set(kandidaten["schluessel"])
    zuordnung = []
    # erst exakte Tage, dann mit Abstand: so gewinnt bei gleichen Betraegen der naechste Tag
    for i, k in karte.iterrows():
        passend = kandidaten[kandidaten["schluessel"].isin(frei) & ((kandidaten["betrag"] - k["betrag"]).abs() < 0.005)]
        passend = passend.assign(abstand=(passend["datum"] - k["datum"]).abs())
        passend = passend[passend["abstand"] <= pd.Timedelta(days=TOLERANZ_TAGE)].sort_values("abstand")
        if passend.empty:
            zuordnung.append(None)
        else:
            s = passend["schluessel"].iloc[0]
            frei.discard(s)
            zuordnung.append(s)
    karte = karte.assign(buchung=zuordnung)
    # 2. Durchgang: eine Buchung fasst mehrere Kartenzahlungen zusammen
    # (z. B. "Essen in der Mensa 3,90 €" = Fruehstueck 2,00 + Mittag 1,90 am selben Tag)
    from itertools import combinations
    for _, kand in kandidaten[kandidaten["schluessel"].isin(frei)].sort_values("datum").iterrows():
        offen = karte[karte["buchung"].isna() & ((karte["datum"] - kand["datum"]).abs() <= pd.Timedelta(days=1))]
        if len(offen) < 2 or len(offen) > 10:
            continue
        treffer = None
        for n in range(2, min(4, len(offen)) + 1):
            treffer = next((c for c in combinations(offen.index, n)
                            if abs(karte.loc[list(c), "betrag"].sum() - kand["betrag"]) < 0.005), None)
            if treffer:
                break
        if treffer:
            karte.loc[list(treffer), "buchung"] = kand["schluessel"]
            frei.discard(kand["schluessel"])
    k_von, k_bis = karte["datum"].min(), karte["datum"].max()
    uebrig = kandidaten[kandidaten["schluessel"].isin(frei) & (kandidaten["datum"] >= k_von) & (kandidaten["datum"] <= k_bis)]
    return karte, uebrig


def faelliger_monat(importe: pd.DataFrame, heute) -> pd.Period | None:
    """Fuer welchen (abgeschlossenen) Monat fehlt der Abgleich noch? None = alles erledigt."""
    vormonat = (pd.Timestamp(heute).to_period("M") - 1)
    ende = vormonat.end_time.normalize()
    if importe is not None and not importe.empty:
        bis = pd.to_datetime(importe["bis"]).max()
        if bis >= ende - pd.Timedelta(days=2):   # Export am Monatsletzten zaehlt mit
            return None
    return vormonat


def erinnerung(heute) -> None:
    """Hinweis, sobald ein Monat abgeschlossen und noch nicht abgeglichen ist."""
    from finanzen import daten
    try:
        monat = faelliger_monat(daten.laden("csv_importe"), heute)
    except Exception:
        return
    if monat is None:
        return
    namen = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
             "November", "Dezember"]
    c1, c2 = st.columns([3, 1], vertical_alignment="center")
    c1.warning(f"📄 Zeit für den Karten-Abgleich: Lade den Trading-212-Export für **{namen[monat.month - 1]} "
               f"{monat.year}** hoch, damit keine Kartenzahlung fehlt.")
    c2.page_link("seiten/abgleich.py", label="Zum Abgleich", icon="📄")


def monatsgrenzen(heute) -> tuple[date, date]:
    vm = pd.Timestamp(heute).to_period("M") - 1
    return vm.start_time.date(), date(vm.year, vm.month, calendar.monthrange(vm.year, vm.month)[1])
