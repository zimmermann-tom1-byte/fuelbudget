"""Sparten-Modell (ohne Streamlit, testbar).

DailyFinance ist die Holding: Sie sieht alles, verteilt Kapital (Lohn,
Umbuchungen), gleicht Konten ab und pflegt Konten und Toepfe – bucht aber
keine Ausgaben. Ausgaben entstehen nur in den Sparten, und jede Sparte kann
nur auf ihre eigenen Toepfe buchen (fin_toepfe.sparte).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

SPARTEN = {
    "holding": {"name": "DailyFinance", "icon": "🏛️", "kategorien": ["Verbindlichkeiten", "Spenden"],
                "text": "Liquidität: Lohneingang, Sparbuch, Rücklagen. Verteilt Kapital an die Sparten."},
    "fuel": {"name": "FuelBudget", "icon": "⛽", "kategorien": ["Auto"],
             "text": "Kraftstoff und Verschleiß rund ums Auto."},
    "daily": {"name": "DailyBudget", "icon": "🍽️", "kategorien": ["Essen", "Freizeit"],
              "text": "Essen (Einkauf, Mensa) und Freizeit (Restaurant, Abende mit Freunden)."},
    "fixkosten": {"name": "Fixkosten", "icon": "📆",
                  "kategorien": ["Wohnen", "Abos & Verträge", "Mitgliedschaften", "Versicherungen",
                                 "Gesundheit & Pflege"],
                  "text": "Regelmäßige Kosten, monatlich oder angespart."},
    "vermoegen": {"name": "Vermögen", "icon": "📈", "kategorien": ["Investment"],
                  "text": "Langfristige Anlagen und die Reserve für den Ausnahmezustand."},
    "kleidung": {"name": "Kleidung", "icon": "👕", "kategorien": ["Kleidung"],
                 "text": "Nur das Nötigste? Hier siehst du, ob das stimmt."},
    "bildung": {"name": "Bildung", "icon": "📚", "kategorien": ["Bildung"],
                "text": "Bücher, Material, Zeitungen fürs Studium."},
    "geschenke": {"name": "Geschenke", "icon": "🎁", "kategorien": ["Geschenke"],
                  "text": "Übers Jahr ansparen, damit der Dezember nicht explodiert."},
}
SPARTEN_REIHENFOLGE = list(SPARTEN)

# Fixkosten-Gruppen (Kategorien der Sparte Fixkosten)
FIX_KATEGORIEN = SPARTEN["fixkosten"]["kategorien"]

VERMOEGEN_KLASSEN = {
    "ertrag": {"name": "Ertrag", "farbe": "#34d399",
               "text": "Schüttet aus und entlastet ab 2027 die Fixkosten."},
    "wachstum": {"name": "Langfristiges Wachstum", "farbe": "#a78bfa",
                 "text": "Depot und Cash für Nachkäufe im Crash – gehören zusammen, bleiben aber getrennt sichtbar."},
    "spekulation": {"name": "Spekulation", "farbe": "#fb923c",
                    "text": "Einzelwerte mit hohem Risiko (z. B. SpaceX)."},
    "krise": {"name": "Ausnahmezustand", "farbe": "#f87171",
              "text": "Bargeld und Silber – nur wenn das System selbst ausfällt."},
}
WACHSTUM_CASH_FARBE = "#c4b5fd"  # hellere Variante: Cash im Wachstumsdepot

KATEGORIE_SPARTE = {k: s for s, info in SPARTEN.items() for k in info["kategorien"]}


def sparte_label(s: str | None) -> str:
    if s is None or (isinstance(s, float) and np.isnan(s)) or s not in SPARTEN:
        return "– keine –"
    return f"{SPARTEN[s]['icon']} {SPARTEN[s]['name']}"


def toepfe_der_sparte(toepfe: pd.DataFrame, sparte: str, nur_aktiv: bool = True) -> pd.DataFrame:
    """Nur die Toepfe, die fuer diese Sparte 'zustaendig' sind."""
    if toepfe.empty or "sparte" not in toepfe.columns:
        return toepfe.iloc[0:0]
    t = toepfe[(toepfe["sparte"] == sparte) & toepfe["konto_id"].notna()]
    if nur_aktiv:
        t = t[t["aktiv"]]
    return t


def ausgaben_sparte(buchungen: pd.DataFrame, sparte: str, von=None, bis=None) -> pd.DataFrame:
    """Ausgaben einer Sparte (nach Kategorie, egal aus welchem Topf bezahlt).
    So zaehlen auch Ausgaben, die bewusst aus einem anderen Topf kamen."""
    kat = SPARTEN[sparte]["kategorien"]
    b = buchungen[(buchungen["typ"] == "ausgabe") & buchungen["kategorie"].isin(kat)]
    if von is not None:
        b = b[b["datum"] >= pd.Timestamp(von).normalize()]
    if bis is not None:
        b = b[b["datum"] <= pd.Timestamp(bis).normalize()]
    return b


def topf_ausgaben(buchungen: pd.DataFrame, topf_id: str, ab=None) -> pd.DataFrame:
    """Ausgaben eines Topfes als positive Betraege (Spalten date, amount) fuer die Prognose."""
    b = buchungen[(buchungen["typ"] == "ausgabe") & (buchungen["topf_id"] == topf_id)]
    if ab is not None and not pd.isna(ab):
        b = b[b["datum"] >= pd.Timestamp(ab).normalize()]
    return pd.DataFrame({"date": pd.to_datetime(b["datum"]), "amount": -b["betrag"].astype(float)})


def monate_bis(heute, faellig) -> int:
    """Ganze Kalendermonate von heute bis zur Faelligkeit (gleicher Monat = 0)."""
    h, f = pd.Timestamp(heute), pd.Timestamp(faellig)
    return (f.year - h.year) * 12 + (f.month - h.month)


def raten_zaehler(faellig, intervall: int, heute) -> tuple[int, int, str]:
    """Wo steht eine angesparte Position im Zyklus? Im Faelligkeitsmonat 6/6,
    im Monat danach (neue Faelligkeit) 1/6. Ergibt sich nur aus dem Datum:
    Wird ein Termin verschoben, aendert man die Faelligkeit, und der Zaehler
    zieht mit. Liefert (nummer, intervall, text)."""
    n = int(intervall)
    if faellig is None or pd.isna(faellig):
        return 0, n, f"–/{n}"
    rest = monate_bis(heute, faellig)
    if rest < 0:
        return n, n, f"{n}/{n} · überfällig"
    nr = int(np.clip(n - rest, 1, n))
    zusatz = " · diesen Monat fällig" if rest == 0 else ""
    return nr, n, f"{nr}/{n}{zusatz}"


def notfall_kaskade(topf_salden: pd.DataFrame, toepfe: pd.DataFrame) -> pd.DataFrame:
    """Toepfe mit Notfall-Rang, aufsteigend, mit kumulierter Summe:
    'Wie viel kann ich bis Stufe X mobilisieren?'"""
    if toepfe.empty or "notfall_rang" not in toepfe.columns:
        return pd.DataFrame(columns=["rang", "topf_name", "konto_name", "wert", "kumuliert"])
    rang = pd.to_numeric(toepfe.set_index("id")["notfall_rang"], errors="coerce")
    t = topf_salden[topf_salden["topf_id"].isin(rang.dropna().index)].copy()
    t["rang"] = t["topf_id"].map(rang).astype(int)
    t = t.sort_values(["rang", "wert"], ascending=[True, False]).reset_index(drop=True)
    t["kumuliert"] = t["wert"].cumsum()
    return t[["rang", "topf_id", "topf_name", "konto_name", "wert", "kumuliert"]]


def vermoegen_nach_klasse(topf_salden: pd.DataFrame, toepfe: pd.DataFrame) -> pd.DataFrame:
    """Je Vermoegens-Topf: Klasse und Unterteilung (Wachstum: investiert vs. Cash)."""
    if toepfe.empty or "vermoegen_klasse" not in toepfe.columns:
        return pd.DataFrame(columns=["klasse", "teil", "topf_name", "wert"])
    klasse = toepfe.set_index("id")["vermoegen_klasse"]
    t = topf_salden[topf_salden["topf_id"].isin(klasse.dropna().index)].copy()
    t["klasse"] = t["topf_id"].map(klasse)
    cash = t["art"].isin(["tagesgeld", "giro", "bargeld", "geldmarktfonds"])
    t["teil"] = np.where(t["klasse"] == "wachstum", np.where(cash, "Cash", "investiert"), "")
    ordnung = {k: i for i, k in enumerate(VERMOEGEN_KLASSEN)}
    t["_o"] = t["klasse"].map(ordnung)
    return t.sort_values(["_o", "teil", "wert"], ascending=[True, False, False]).drop(columns="_o")


SPENDEN_QUOTE = 0.01  # zum Jahresende 1 % des Nettovermoegens spenden


def spenden_stand(netto: float, buchungen: pd.DataFrame, jahr: int, quote: float = SPENDEN_QUOTE) -> dict:
    """Spendenziel (Quote vom Nettovermoegen), schon gespendet im Jahr und Rest."""
    ziel = round(max(float(netto), 0.0) * quote, 2)
    if buchungen is None or buchungen.empty:
        gespendet = 0.0
    else:
        b = buchungen[(buchungen["typ"] == "ausgabe") & (buchungen["kategorie"] == "Spenden")]
        b = b[pd.to_datetime(b["datum"]).dt.year == jahr]
        gespendet = round(float(-b["betrag"].astype(float).sum()), 2)
    return {"ziel": ziel, "gespendet": gespendet, "rest": round(max(ziel - gespendet, 0.0), 2)}

