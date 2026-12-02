"""FuelBudget als Sparte: Gesamtkosten des Autos und Buchungen fuer Verschleiss.

Wird in seiten/fuelbudget.py eingebunden. Nur fuer freigeschaltete Nutzer mit
zweitem Faktor; alle anderen sehen FuelBudget wie bisher.
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

import anmeldung
from finanzen import berechnung as b
from finanzen import beleg_scan, daten, sparten, zwei_faktor


def verschleiss_monat(d: dict, topf: pd.Series, heute) -> tuple[float, str]:
    """Monatlicher Verschleiss-Anteil eines Auto-Topfes: Sparrate, falls gesetzt,
    sonst die durchschnittlichen Ausgaben pro Monat seit dem Startbestand."""
    if pd.notna(topf.get("sparrate_monat")) and topf["sparrate_monat"] > 0:
        return float(topf["sparrate_monat"]), "Sparrate"
    bu = d["buchungen"]
    aus = bu[(bu["topf_id"] == topf["id"]) & (bu["typ"] == "ausgabe")]
    start = b.startdatum(bu, topf["konto_id"])
    if aus.empty:
        return 0.0, "noch keine Ausgaben"
    beginn = start if start is not None else aus["datum"].min()
    monate = max(sparten.monate_bis(beginn, heute) + 1, 1)
    return float(-aus["betrag"].sum()) / monate, f"⌀ Ausgaben über {monate} Monat(e)"


def abschnitt(heute, kraftstoff_monat: float) -> None:
    if not anmeldung.finanzen_freigeschaltet() or zwei_faktor._stufe() != "aal2":
        return
    anmeldung.token_fuer_abfragen_setzen()
    try:
        d = daten.alles()
    except Exception as exc:
        st.caption(f"Finanzdaten nicht erreichbar: {daten.fehlertext(exc)}")
        return
    toepfe, fix = d["toepfe"], d["fixkosten"]
    tank_topf = daten.einstellungen().get("tank_topf_id")
    auto_toepfe = sparten.toepfe_der_sparte(toepfe, "fuel")
    verschleiss = auto_toepfe[auto_toepfe["id"] != tank_topf]
    verknuepft = set(toepfe.loc[toepfe["auto_kosten"], "id"]) if "auto_kosten" in toepfe.columns else set()
    positionen = fix[fix["aktiv"] & fix["topf_id"].isin(verknuepft)] if not fix.empty else fix

    st.markdown("### Was kostet mich das Auto wirklich?")
    zeilen = [("⛽ Kraftstoff (Prognose ohne Puffer)", kraftstoff_monat, "FuelBudget")]
    for _, f in positionen.iterrows():
        zeilen.append((f"📆 {f['name']}", b.pro_monat(f), f"Rate aus Fixkosten ({b.INTERVALLE.get(f['intervall_monate'])})"))
    for _, t in verschleiss.iterrows():
        wert, herkunft = verschleiss_monat(d, t, heute)
        zeilen.append((f"🔧 {t['name']} (Verschleiß)", wert, herkunft))
    gesamt = sum(z[1] for z in zeilen)
    k1, k2 = st.columns([1, 2])
    k1.metric("Auto gesamt / Monat", b.eur(gesamt), delta=f"≈ {b.eur(gesamt * 12, 0)} / Jahr", delta_color="off")
    with k2:
        for name, wert, herkunft in zeilen:
            st.markdown(f"{name}: **{b.eur(wert)}** · {herkunft}")
    st.caption("Nur Anzeige: KFZ-Versicherung und Verschleißpuffer werden in ihren eigenen Töpfen geführt und hier "
               "nicht ein zweites Mal eingeplant. Welche Fixkosten mitzählen, legst du in der Holding unter "
               "Konten & Töpfe fest („zählt zu den Autokosten“).")

    if verschleiss.empty:
        return
    with st.expander("📷 Werkstattrechnung / Teile-Beleg scannen",
                     expanded=bool(st.session_state.get("auto_scan_ergebnis"))):
        beleg_scan.scan_bereich(d, heute, "auto_scan", konto_standard=verschleiss["konto_id"].iloc[0])
    with st.expander("🔧 Werkstatt, Teile, Öl buchen"):
        t_opt = list(verschleiss["id"])
        name = dict(zip(toepfe["id"], toepfe["name"]))
        with st.form("auto_ausgabe_form", clear_on_submit=True):
            topf = st.selectbox("Topf", t_opt, format_func=name.get, key="auto_topf")
            c1, c2 = st.columns(2)
            datum = c1.date_input("Datum", value=heute.date(), format="DD.MM.YYYY", key="auto_datum")
            betrag = c2.number_input("Betrag (€)", min_value=0.0, step=0.01, format="%.2f", key="auto_betrag")
            text = st.text_input("Beschreibung", placeholder="z. B. Ölfilter, Bremsbeläge", key="auto_text")
            ok = st.form_submit_button("Ausgabe buchen", type="primary", width="stretch")
        if ok:
            if betrag <= 0:
                st.error("Bitte einen Betrag größer 0 eingeben.")
                return
            konto = toepfe.set_index("id").at[topf, "konto_id"]
            try:
                daten.konto_buchungen_speichern([{
                    "datum": str(datum), "konto_id": konto, "topf_id": topf, "betrag": -round(betrag, 2),
                    "typ": "ausgabe", "kategorie": "Auto", "beschreibung": text.strip() or None,
                }], d["kurse"], d["zinssaetze"], d["konten"])
            except Exception as exc:
                st.error(daten.fehlertext(exc))
                return
            daten.nach_schreibzugriff(f"{b.eur(betrag)} auf {name[topf]} gebucht.")
