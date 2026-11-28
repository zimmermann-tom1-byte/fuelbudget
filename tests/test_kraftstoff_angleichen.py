import sys
import types

import pandas as pd
import pytest

from tests import stub_streamlit


@pytest.fixture
def daten(monkeypatch):
    stub_streamlit.installieren()
    sb = types.ModuleType("supabase")
    sb.create_client = lambda *a, **k: None
    sb.ClientOptions = lambda **k: None
    monkeypatch.setitem(sys.modules, "supabase", sb)
    for m in [m for m in sys.modules if m == "anmeldung" or m.startswith("finanzen")]:
        del sys.modules[m]
    from finanzen import daten as modul
    return modul


def _fix(**k):
    from finanzen import berechnung as b
    basis = {"id": "f_kraft", "name": "Kraftstoff", "betrag": 450.0, "intervall_monate": 1,
             "naechste_faelligkeit": "2026-12-01", "konto_id": "t212", "topf_id": "t_kraft", "modus": "budget",
             "rate_monat": 450.0, "rest_regel": "verrechnen", "rest_topf_id": None, "auto_abbuchen": False,
             "prognose_fuelbudget": True, "aktiv": True, "kategorie": "Auto", "notiz": None}
    gym = {**basis, "id": "f_gym", "name": "Gym", "betrag": 30.0, "rate_monat": 30.0, "modus": "direkt",
           "prognose_fuelbudget": False}
    return b.fixkosten_normalisieren(pd.DataFrame([{**basis, **k}, gym]))


def test_kraftstoff_budget_folgt_der_prognose(daten, monkeypatch):
    geaendert = []
    monkeypatch.setattr(daten, "kraftstoff_prognose", lambda heute: {"monat": 394.137, "label": "x"})
    monkeypatch.setattr(daten, "aendern", lambda name, fid, werte: geaendert.append((name, fid, werte)))
    assert daten.kraftstoff_budget_angleichen({"fixkosten": _fix()}, "2026-11-28") == 1
    assert geaendert == [("fixkosten", "f_kraft", {"betrag": 394.14, "rate_monat": 394.14})]


def test_kraftstoff_budget_unveraendert_ohne_aenderung(daten, monkeypatch):
    geaendert = []
    monkeypatch.setattr(daten, "kraftstoff_prognose", lambda heute: {"monat": 394.14})
    monkeypatch.setattr(daten, "aendern", lambda *a: geaendert.append(a))
    assert daten.kraftstoff_budget_angleichen({"fixkosten": _fix(betrag=394.14, rate_monat=394.14)}, "2026-11-28") == 0
    assert daten.kraftstoff_budget_angleichen({"fixkosten": _fix(prognose_fuelbudget=False)}, "2026-11-28") == 0
    assert geaendert == []
