"""DailyBudget: Essen und Freizeit – buchen, Budget im Blick, Prognose wie FuelBudget.

Je Topf (Essen, Freizeit) eine eigene Prognose auf Wochensummen. Bis genug
Wochen seit dem Strukturbruch (z. B. Umzug) vorliegen, gilt ein Startwert.
"""

import calendar

import pandas as pd
import streamlit as st

from finanzen import berechnung as b
from finanzen import beleg_scan, csv_abgleich, daten, prognose_ui, sparte_ui, sparten, zwei_faktor
from forecast import AUTO_HORIZONT, AUTO_MIN_TRAIN, UEBERGANG_MIN_WOCHEN, UEBERGANG_PUFFER

zwei_faktor.sicherstellen()

heute = sparte_ui.heute()
eur = b.eur
d = daten.alles_aktuell(heute)
toepfe = sparten.toepfe_der_sparte(d["toepfe"], "daily")
fix = d["fixkosten"]

st.title("DailyBudget 🍽️")
st.caption(sparten.SPARTEN["daily"]["text"])

if toepfe.empty:
    st.info("Noch keine Töpfe für DailyBudget. Lege sie in der Holding unter **Konten & Töpfe** an "
            "(Sparte „DailyBudget“).")
    st.stop()

u = b.ueberblick(d["konten"], d["toepfe"], d["buchungen"], d["zinssaetze"], d["verbindlichkeiten"], heute, d["kurse"])
werte = u.toepfe.set_index("topf_key")["wert"].to_dict()
tage_im_monat = calendar.monthrange(heute.year, heute.month)[1]
resttage = tage_im_monat - heute.day + 1


def position(topf_id):
    p = fix[fix["topf_id"] == topf_id] if not fix.empty else fix
    return p.iloc[0] if not p.empty else None


# --- KOPF: beide Töpfe auf einen Blick ---------------------------------------------------
spalten = st.columns(len(toepfe))
for spalte, (_, t) in zip(spalten, toepfe.iterrows()):
    pos = position(t["id"])
    monat = sparten.topf_ausgaben(d["buchungen"], t["id"])
    monat = monat[monat["date"].dt.to_period("M") == heute.to_period("M")]
    spalte.metric(f"{t['name']}: noch im Topf", eur(werte.get(t["id"], 0.0)),
                  delta=f"{eur(float(monat['amount'].sum()))} ausgegeben im {heute:%m/%Y}", delta_color="off")

csv_abgleich.erinnerung(heute)

with st.expander("📷 Kassenbon scannen", expanded=bool(st.session_state.get("daily_scan_ergebnis"))):
    st.caption("Foto vom Bon → die KI liest Positionen und Kategorien → du prüfst und buchst. Gemischte Bons "
               "(z. B. Lebensmittel + Duschgel) werden automatisch auf die passenden Sparten aufgeteilt.")
    beleg_scan.scan_bereich(d, heute, "daily_scan", konto_standard=toepfe["konto_id"].iloc[0])

tabs = st.tabs([f"{t['name']}" for _, t in toepfe.iterrows()])
for tab, (_, t) in zip(tabs, toepfe.iterrows()):
    with tab:
        tid = t["id"]
        pos = position(tid)
        kategorie = t["name"] if t["name"] in sparten.SPARTEN["daily"]["kategorien"] else None

        # --- Buchen ---
        sparte_ui.ausgabe_formular(d, "daily", heute, key=f"daily_{tid}", topf_ids=[tid], kategorie=kategorie)

        # --- Prognose ---
        if pos is None:
            st.info("Für diesen Topf gibt es noch keine Budget-Position – das Budget legst du unten unter "
                    "„Einstellungen“ an.")
            p = None
        else:
            p = daten.eigene_prognose(d, pos, heute)
        if p is not None:
            im_topf = werte.get(tid, 0.0)
            ausg = sparten.topf_ausgaben(d["buchungen"], tid)
            ausg_monat = float(ausg.loc[ausg["date"].dt.to_period("M") == heute.to_period("M"), "amount"].sum())
            rest_prognose = p["woche"] / 7 * resttage
            m1, m2, m3 = st.columns(3)
            m1.metric(f"Budget kommende KW ({p['label']})", eur(p["woche"]),
                      delta=f"{p['puffer']:+d} % Puffer" if p["puffer"] else "kein Puffer", delta_color="off")
            m2.metric(f"Erwartet im {heute:%m/%Y}", eur(ausg_monat + rest_prognose),
                      delta=f"{eur(ausg_monat)} bisher + {eur(rest_prognose)} Prognose", delta_color="off",
                      help=f"Ein typischer Monat ohne Puffer: {eur(p['monat'])} – dieser Wert ist das Monatsbudget, "
                           "das der Lohn-Assistent in den Topf füllt.")
            m3.metric("Reicht der Topf?", eur(im_topf - rest_prognose),
                      delta="bleibt bis Monatsende übrig" if im_topf >= rest_prognose else "fehlt bis Monatsende",
                      delta_color="normal" if im_topf >= rest_prognose else "inverse")

            with st.expander("🔍 So entsteht die Prognose"):
                if p["phase"] == "start":
                    ab = t["prognose_ab"]
                    st.info(
                        f"**Startphase:** Seit dem Strukturbruch"
                        f"{f' am {ab:%d.%m.%Y}' if pd.notna(ab) else ''} liegen erst {p['n_wochen']} abgeschlossene "
                        f"Woche(n) vor. Bis {UEBERGANG_MIN_WOCHEN} Wochen gilt dein **Startwert "
                        f"({eur(p['monat'])} / Monat)** – er lässt sich unten unter „Einstellungen“ ändern.")
                elif p["phase"] == "uebergang":
                    st.info(
                        f"**Übergang:** {p['n_wochen']} Wochen Daten – genug für einen Durchschnitt, aber noch zu "
                        f"wenig für den Rückblick-Test ({AUTO_MIN_TRAIN + AUTO_HORIZONT} Wochen). Bis dahin: "
                        f"Durchschnitt aller Wochen + {UEBERGANG_PUFFER} % Puffer.")
                else:
                    prognose_ui.automatik_fenster(p["auto"], p["n_wochen"], "Ausgabeverhalten")
                st.caption("Gerechnet wird wie in FuelBudget mit Ausgaben **pro Kalenderwoche**: Ein großer "
                           "Wocheneinkauf und viele kleine Mensa-Beträge sind einzeln nicht vergleichbar, ihre "
                           "Wochensumme schon. Ausgaben aus anderen Töpfen (z. B. Pferdemarkt aus dem Lohneingang) "
                           "zählen bewusst nicht mit.")
            prognose_ui.wochen_chart(p["weekly"], p["basis"], p["trend"], p["woche"],
                                     f"Prognose-Trend ({p['label']})", key=f"chart_{tid}")

        # --- Letzte Buchungen ---
        st.markdown("##### Letzte Ausgaben")
        bu = d["buchungen"]
        sparte_ui.buchungsliste(bu[(bu["topf_id"] == tid) & (bu["typ"] == "ausgabe")])

        # --- Einstellungen ---
        with st.expander("⚙️ Einstellungen: Startwert & Strukturbruch"):
            st.caption("**Strukturbruch:** Ab diesem Datum zählt die Prognose neu (z. B. Umzug, Semesterferien ohne "
                       "Mensa). Bis wieder 4 Wochen Daten da sind, gilt der Startwert.")
            with st.form(f"daily_einst_{tid}"):
                c1, c2 = st.columns(2)
                ab_alt = t["prognose_ab"].date() if pd.notna(t["prognose_ab"]) else heute.date()
                ab = c1.date_input("Prognose ab", value=ab_alt, format="DD.MM.YYYY", key=f"ab_{tid}")
                start = c2.number_input("Startwert / Monat (€)", min_value=0.0, step=5.0, format="%.2f",
                                        value=float(pos["betrag"]) if pos is not None else 0.0, key=f"start_{tid}")
                ok = st.form_submit_button("Speichern", type="primary", width="stretch")
            if ok:
                def _speichern(tid=tid, pos=pos, ab=ab, start=start, t=t):
                    daten.aendern("toepfe", tid, {"prognose_ab": str(ab)})
                    if pos is None:
                        daten.einfuegen("fixkosten", {
                            "name": t["name"], "betrag": round(start, 2), "rate_monat": round(start, 2),
                            "intervall_monate": 1, "naechste_faelligkeit": str(heute.date()), "konto_id": t["konto_id"],
                            "kategorie": kategorie or "Essen", "topf_id": tid, "modus": "budget",
                            "rest_regel": "verrechnen", "prognose_eigen": True, "aktiv": True})
                    else:
                        daten.aendern("fixkosten", pos["id"], {"betrag": round(start, 2), "rate_monat": round(start, 2)})
                try:
                    _speichern()
                except Exception as exc:
                    st.error(daten.fehlertext(exc))
                else:
                    daten.nach_schreibzugriff(f"{t['name']}: Einstellungen gespeichert.")
