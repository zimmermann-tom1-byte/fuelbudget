"""Sparten-Logik: Ratenzaehler, Notfall-Reihenfolge, Vermoegensklassen, DailyBudget-Prognose."""

import pandas as pd
import pytest

import forecast
from finanzen import sparten


@pytest.mark.parametrize("heute, faellig, erwartet", [
    ("2027-05-10", "2027-05-01", "6/6 · diesen Monat fällig"),   # Kauf-Monat
    ("2027-06-02", "2027-11-01", "1/6"),                          # Monat danach, neue Faelligkeit
    ("2026-12-01", "2027-05-01", "1/6"),
    ("2027-02-15", "2027-05-01", "3/6"),
    ("2027-06-02", "2027-05-01", "6/6 · überfällig"),
])
def test_raten_zaehler(heute, faellig, erwartet):
    assert sparten.raten_zaehler(pd.Timestamp(faellig), 6, pd.Timestamp(heute))[2] == erwartet


def test_raten_zaehler_zieht_bei_verschiebung_mit():
    # Zahnarzttermin einen Monat nach hinten: Zaehler sinkt, ohne dass etwas anderes geaendert wird
    vorher = sparten.raten_zaehler(pd.Timestamp("2027-01-08"), 6, pd.Timestamp("2026-12-01"))[0]
    nachher = sparten.raten_zaehler(pd.Timestamp("2027-02-08"), 6, pd.Timestamp("2026-12-01"))[0]
    assert (vorher, nachher) == (5, 4)


def _salden(rows):
    return pd.DataFrame(rows, columns=["topf_id", "topf_name", "konto_name", "wert", "art"])


def test_notfall_kaskade_reihenfolge_und_summe():
    toepfe = pd.DataFrame({"id": ["a", "b", "c", "d"], "notfall_rang": [6, 1, None, 8]})
    salden = _salden([("a", "TR Cash", "TR", 500.0, "tagesgeld"), ("b", "Sparbuch", "T212", 5.0, "tagesgeld"),
                      ("c", "Miete", "VB", 400.0, "giro"), ("d", "Depot", "TR", 4000.0, "depot")])
    k = sparten.notfall_kaskade(salden, toepfe)
    assert list(k["topf_name"]) == ["Sparbuch", "TR Cash", "Depot"]      # Fixkosten (ohne Rang) fehlen
    assert list(k["kumuliert"]) == [5.0, 505.0, 4505.0]


def test_vermoegen_wachstum_trennt_cash_und_investiert():
    toepfe = pd.DataFrame({"id": ["d", "c", "s", "b"], "vermoegen_klasse": ["wachstum", "wachstum", "spekulation", "krise"]})
    salden = _salden([("d", "Altersvorsorge", "TR Depot", 4000.0, "depot"), ("c", "Nachkauf", "TR Cash", 500.0, "tagesgeld"),
                      ("s", "SpaceX", "T212", 120.0, "depot"), ("b", "Notreserve", "Bar", 35.0, "bargeld")])
    v = sparten.vermoegen_nach_klasse(salden, toepfe)
    teile = dict(zip(v["topf_name"], v["teil"]))
    assert teile["Altersvorsorge"] == "investiert" and teile["Nachkauf"] == "Cash" and teile["SpaceX"] == ""
    assert list(v["klasse"]) == ["wachstum", "wachstum", "spekulation", "krise"]


def test_ausgaben_sparte_nach_kategorie_egal_aus_welchem_topf():
    bu = pd.DataFrame({"typ": ["ausgabe", "ausgabe", "ausgabe", "umbuchung"],
                       "kategorie": ["Freizeit", "Freizeit", "Auto", None],
                       "topf_id": ["t_freizeit", "t_lohn", "t_kraft", "t_freizeit"],
                       "betrag": [-8.0, -110.0, -60.0, 50.0],
                       "datum": pd.to_datetime(["2026-11-17"] * 4)})
    assert sparten.ausgaben_sparte(bu, "daily")["betrag"].sum() == -118.0
    # die Prognose nutzt dagegen nur den eigenen Topf (Pferdemarkt aus dem Lohneingang zaehlt nicht)
    assert sparten.topf_ausgaben(bu, "t_freizeit")["amount"].sum() == 8.0


def _woechentlich(ab, wochen, betrag):
    tage = pd.date_range(ab, periods=wochen * 2, freq="3D")
    return pd.DataFrame({"date": tage, "amount": betrag})


def test_ausgaben_prognose_startwert_bis_vier_wochen():
    df = _woechentlich("2026-12-01", 1, 20.0)
    p = forecast.ausgaben_prognose(df, pd.Timestamp("2026-12-15"), startwert_monat=235.0, ab="2026-12-01")
    assert p["phase"] == "start" and p["monat"] == 235.0


def test_ausgaben_prognose_uebergang_mit_puffer():
    df = _woechentlich("2026-12-07", 4, 30.0)            # 2 Einkaeufe/Woche -> ca. 60 €/Woche
    p = forecast.ausgaben_prognose(df, pd.Timestamp("2027-01-20"), startwert_monat=235.0, ab="2026-12-07")
    assert p["phase"] == "uebergang" and p["puffer"] == forecast.UEBERGANG_PUFFER
    assert p["woche"] == pytest.approx(p["basis_woche"] * 1.15)
    assert p["monat"] == pytest.approx(p["basis_woche"] * 52 / 12)


def test_ausgaben_prognose_automatik_ab_zwoelf_wochen():
    df = _woechentlich("2026-12-07", 16, 30.0)
    p = forecast.ausgaben_prognose(df, pd.Timestamp("2027-04-10"), startwert_monat=235.0, ab="2026-12-07")
    assert p["phase"] == "auto" and p["auto"] is not None


def test_strukturbruch_ignoriert_alte_ausgaben():
    alt = _woechentlich("2026-09-07", 10, 100.0)
    neu = _woechentlich("2026-12-07", 5, 20.0)
    df = pd.concat([alt, neu], ignore_index=True)
    p = forecast.ausgaben_prognose(df, pd.Timestamp("2027-01-20"), 235.0, ab="2026-12-07")
    assert p["basis_woche"] < 60                        # die teuren Wochen vor dem Umzug zaehlen nicht
    assert p["weekly"].index.min() == pd.Timestamp("2026-12-07")


def _tank_wochen(ab, wochen, betrag):
    return pd.Series(betrag, index=pd.date_range(ab, periods=wochen, freq="7D"))


def test_fuel_bruch_erst_alte_prognose_dann_neue_wochen():
    alt = _tank_wochen("2026-06-01", 26, 100.0)                 # vor dem Umzug: 100 €/Woche
    neu2 = pd.concat([alt, _tank_wochen("2026-11-30", 2, 50.0)])
    b, phase, n = forecast.basis_nach_bruch(neu2, "2026-12-01")
    assert (phase, n, len(b)) == ("vorher", 2, 28)             # erste Wochen: alte Basis bleibt
    neu5 = pd.concat([alt, _tank_wochen("2026-11-30", 5, 50.0)])
    b, phase, n = forecast.basis_nach_bruch(neu5, "2026-12-01")
    assert (phase, n) == ("uebergang", 5) and b.mean() == 50.0
    _, mode, _, _, puffer, _ = forecast.bruch_parameter(b, phase)
    assert (mode, puffer) == ("SMA", forecast.UEBERGANG_PUFFER)
    neu14 = pd.concat([alt, _tank_wochen("2026-11-30", 14, 50.0)])
    assert forecast.basis_nach_bruch(neu14, "2026-12-01")[1] == "auto"


def test_monatsprognose_mit_bruch_senkt_budget():
    tage = list(pd.date_range("2026-06-01", "2026-11-29", freq="7D")) + list(pd.date_range("2026-12-01", "2027-01-20", freq="7D"))
    betraege = [100.0 if t < pd.Timestamp("2026-12-01") else 50.0 for t in tage]
    df = pd.DataFrame({"date": tage, "amount": betraege})
    ohne = forecast.monatsprognose(df, pd.Timestamp("2027-01-25"))
    mit = forecast.monatsprognose(df, pd.Timestamp("2027-01-25"), "2026-12-01")
    assert mit["monat"] == pytest.approx(50 * 52 / 12) and ohne["monat"] > mit["monat"]


def test_csv_abgleich_fasst_mehrere_kartenzahlungen_zusammen():
    from finanzen import csv_abgleich
    karte = pd.DataFrame({"datum": pd.to_datetime(["2026-11-02", "2026-11-02", "2026-11-03"]),
                          "betrag": [-2.00, -1.90, -12.50], "haendler": ["Stwdo", "Stwdo", "Rewe"],
                          "mcc": ["", "", ""], "ref": ["a", "b", "c"]})
    bu = pd.DataFrame({"id": ["x", "y"], "konto_id": ["k", "k"], "typ": ["ausgabe", "ausgabe"],
                       "datum": pd.to_datetime(["2026-11-02", "2026-11-05"]), "betrag": [-3.90, -12.50],
                       "beschreibung": ["Mensa", "Rewe"], "beleg_id": [None, None]})
    k, uebrig = csv_abgleich.abgleichen(karte, bu, "k")
    assert list(k["buchung"]) == ["x", "x", "y"] and uebrig.empty


def test_spenden_stand_ein_prozent_vom_netto():
    b = pd.DataFrame([
        {"typ": "ausgabe", "kategorie": "Spenden", "betrag": -100.0, "datum": "2026-12-15"},
        {"typ": "ausgabe", "kategorie": "Spenden", "betrag": -50.0, "datum": "2025-12-20"},
        {"typ": "ausgabe", "kategorie": "Essen", "betrag": -10.0, "datum": "2026-12-15"},
    ])
    s = sparten.spenden_stand(8274.42, b, 2026)
    assert s == {"ziel": 82.74, "gespendet": 100.0, "rest": 0.0}
    assert sparten.spenden_stand(-50, b.iloc[:0], 2026) == {"ziel": 0.0, "gespendet": 0.0, "rest": 0.0}
    assert sparten.KATEGORIE_SPARTE["Spenden"] == "holding"
