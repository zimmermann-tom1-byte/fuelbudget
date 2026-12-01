"""Holding: Kapital verteilen. Der Lohn-Assistent fuellt die Toepfe aller Sparten
(Fixkosten, Kraftstoff, Essen, Freizeit …) und bucht alles mit einem Klick."""

import pandas as pd
import streamlit as st

from finanzen import berechnung as b
from finanzen import daten, sparte_ui, sparten, zwei_faktor

zwei_faktor.sicherstellen()

heute = sparte_ui.heute()
eur = b.eur
d = daten.alles_aktuell(heute)
konten, toepfe, fix = d["konten"], d["toepfe"], d["fixkosten"]
konto_name = dict(zip(konten["id"], konten["name"]))
topf_name = dict(zip(toepfe["id"], toepfe["name"]))
topf_konto = dict(zip(toepfe["id"], toepfe["konto_id"]))
topf_sparte = dict(zip(toepfe["id"], toepfe["sparte"]))
bewertung = dict(zip(konten["id"], konten["bewertung"]))


def topf_label(tid):
    return f"{konto_name.get(topf_konto.get(tid), '?')} › {topf_name.get(tid, '?')}"


st.title("Kapital verteilen 💶")
st.caption("Die Holding verteilt das Kapital an die Sparten. Ausgaben bucht jede Sparte selbst.")

u = b.ueberblick(konten, toepfe, d["buchungen"], d["zinssaetze"], d["verbindlichkeiten"], heute, d["kurse"])
ts = u.toepfe
werte = ts.set_index("topf_key")["wert"].to_dict()
einstand = ts.set_index("topf_key")["einstand"].to_dict()
aktiv = b.fixkosten_status(fix, ts, heute)
einst = daten.einstellungen()
kraftstoff = daten.kraftstoff_prognose(heute) if not fix.empty and fix["prognose_fuelbudget"].any() else None

s = st.session_state
zuletzt = einst.get("lohn_assistent_seit")
kopf_l, kopf_r = st.columns([3, 1], vertical_alignment="center")
kopf_l.caption("Sobald dein Lohn da ist: Der Assistent rechnet aus, was in welchen Topf muss – inklusive der "
               "Monatsbudgets aus FuelBudget und DailyBudget." +
               (f" Zuletzt genutzt am {pd.Timestamp(zuletzt):%d.%m.%Y}." if zuletzt else ""))
if kopf_r.button("💶 Lohn ist da", type="primary", width="stretch", key="lohn_button"):
    s["lohn_assistent"] = True

if s.get("lohn_assistent") and not aktiv.empty:
    with st.container(border=True):
        st.subheader("💶 Lohn-Assistent")
        lohn_topf = einst.get("lohn_topf_id")
        t_opt = list(toepfe.loc[toepfe["aktiv"] & toepfe["konto_id"].notna(), "id"])
        c1, c2, c3 = st.columns([2, 1, 1])
        quelle = c1.selectbox("Lohn geht ein auf", t_opt, format_func=topf_label,
                              index=t_opt.index(lohn_topf) if lohn_topf in t_opt else 0, key="lohn_quelle")
        lohn = c2.number_input("Lohn netto (€)", min_value=0.0, step=10.0, format="%.2f", value=None,
                               key="lohn_betrag", help="Leer lassen, wenn der Lohn schon gebucht ist.")
        datum = c3.date_input("Datum", value=heute.date(), format="DD.MM.YYYY", key="lohn_datum")

        zeilen = []
        for _, f in aktiv.iterrows():
            if not isinstance(f["topf_id"], str):
                continue
            prognose = daten.prognose_monat_fuer(d, f, heute, kraftstoff)
            vorschlag = b.einzahlung_vorschlag(f, einstand.get(f["topf_id"], 0.0), pd.Timestamp(datum), prognose)
            hinweis = ""
            if f["modus"] == "ansparen":
                raten = b.raten_nach_einzahlung(einstand.get(f["topf_id"], 0.0), vorschlag, f["pro_monat"])
                raten_txt = "–" if raten is None else (f"{raten:.0f}" if abs(raten - round(raten)) < 0.05
                                                         else f"{raten:.1f}".replace(".", ","))
                hinweis = f"{raten_txt} von {f['intervall_monate']} Raten"
                if vorschlag == 0:
                    hinweis += " · voll, wartet auf Rechnung"
                elif f["rest_regel"] == "verrechnen" and abs(vorschlag - f["pro_monat"]) >= 0.005:
                    hinweis += f" · {eur(f['pro_monat'] - vorschlag)} verrechnet"
            elif f["modus"] == "budget":
                hinweis = f"noch {eur(einstand.get(f['topf_id'], 0.0))} im Topf"
                if prognose:
                    hinweis += f" · Prognose {eur(prognose)}"
            sp = topf_sparte.get(f["topf_id"])
            zeilen.append({"id": f["id"], "Sparte": sparten.sparte_label(sp),
                           "_o": sparten.SPARTEN_REIHENFOLGE.index(sp) if sp in sparten.SPARTEN else 99,
                           "Position": f["name"], "Konto": konto_name.get(f["konto_id"], "?"),
                           "Vorschlag": vorschlag, "Betrag (€)": vorschlag, "Hinweis": hinweis,
                           "topf_id": f["topf_id"], "konto_id": f["konto_id"]})
        plan = pd.DataFrame(zeilen)
        if plan.empty:
            st.info("Keiner Position ist ein Topf zugeordnet.")
        else:
            plan = plan.sort_values(["_o", "Konto", "Position"]).reset_index(drop=True)
            bearbeitet = st.data_editor(
                plan, hide_index=True, width="stretch", key="lohn_plan",
                disabled=["Sparte", "Position", "Konto", "Vorschlag", "Hinweis"],
                column_order=["Sparte", "Position", "Konto", "Vorschlag", "Betrag (€)", "Hinweis"],
                column_config={"Vorschlag": st.column_config.NumberColumn(format="%.2f €"),
                               "Betrag (€)": st.column_config.NumberColumn(format="%.2f", step=0.01, min_value=0.0)},
            )
            bearbeitet["Betrag (€)"] = pd.to_numeric(bearbeitet["Betrag (€)"], errors="coerce").fillna(0.0)
            je_sparte = bearbeitet.groupby("Sparte", sort=False)["Betrag (€)"].sum()
            st.caption(" · ".join(f"{name}: {eur(v)}" for name, v in je_sparte.items() if v > 0.005))
            je_konto = bearbeitet.groupby("konto_id")["Betrag (€)"].sum()
            je_konto = je_konto[je_konto > 0.005]
            gesamt = float(je_konto.sum())
            st.markdown("**Das musst du jetzt verteilen:**")
            for kid, summe in je_konto.items():
                art = konten.set_index("id").at[kid, "art"]
                verb = "abheben" if art == "bargeld" else ("in den Fonds einzahlen" if bewertung.get(kid) == "anteile"
                                                         else "überweisen")
                st.markdown(f"- **{konto_name[kid]}**: {eur(summe)} {verb}")
            verfuegbar = (lohn or 0.0) + werte.get(quelle, 0.0)
            rest = verfuegbar - gesamt
            st.caption(f"Zusammen {eur(gesamt)}. Auf {topf_label(quelle)} bleiben danach {eur(rest)}"
                       + (" – das reicht nicht!" if rest < -0.005 else "."))
            b1, b2 = st.columns(2)
            if b1.button("✅ Lohn & Einzahlungen buchen", type="primary", width="stretch", key="lohn_buchen"):
                def _buchen():
                    tag = str(pd.Timestamp(datum).date())
                    neu = []
                    if lohn:
                        neu.append({"datum": tag, "konto_id": topf_konto[quelle], "topf_id": quelle,
                                    "betrag": round(lohn, 2), "typ": "einnahme", "kategorie": "Gehalt",
                                    "beschreibung": "Lohn"})
                    for _, r in bearbeitet.iterrows():
                        if r["Betrag (€)"] >= 0.005 and r["topf_id"] != quelle:
                            neu.extend(b.umbuchung(tag, topf_konto[quelle], quelle, r["konto_id"], r["topf_id"],
                                                   float(r["Betrag (€)"]), f"Monatseinzahlung {r['Position']}"))
                    daten.konto_buchungen_speichern(neu, d["kurse"], d["zinssaetze"], konten)
                    if kraftstoff:
                        for _, f in aktiv[aktiv["prognose_fuelbudget"]].iterrows():
                            monat = round(kraftstoff["monat"], 2)
                            daten.aendern("fixkosten", f["id"], {"betrag": monat, "rate_monat": monat})
                    daten.einstellungen_setzen({"lohn_assistent_seit": tag, "lohn_topf_id": quelle})
                    s.pop("lohn_assistent", None)
                try:
                    _buchen()
                except Exception as exc:
                    st.error(daten.fehlertext(exc))
                else:
                    daten.nach_schreibzugriff(f"Gebucht: {eur(gesamt)} verteilt" + (f", Lohn {eur(lohn)}" if lohn else "") + ".")
            if b2.button("Abbrechen", width="stretch", key="lohn_abbrechen"):
                s.pop("lohn_assistent", None)
                st.rerun()

# --- WAS JEDE SPARTE PRO MONAT BEKOMMT ------------------------------------------------------
st.markdown("### Monatsbedarf je Sparte")
if aktiv.empty:
    st.info("Noch keine Fixkosten oder Budgets erfasst.")
else:
    a = aktiv.copy()
    a["sparte"] = a["topf_id"].map(topf_sparte)
    a["prognose"] = [daten.prognose_monat_fuer(d, f, heute, kraftstoff) for _, f in a.iterrows()]
    a["bedarf"] = [p if p else m for p, m in zip(a["prognose"], a["pro_monat"])]
    tabelle = a.groupby("sparte", dropna=False)["bedarf"].sum()
    gesamt = float(tabelle.sum())
    for sp in sparten.SPARTEN_REIHENFOLGE + [None]:
        wert = float(tabelle.get(sp, 0.0)) if sp is not None else float(a.loc[a["sparte"].isna(), "bedarf"].sum())
        if wert < 0.005:
            continue
        st.progress(min(wert / gesamt, 1.0) if gesamt else 0.0,
                    text=f"{sparten.sparte_label(sp) if sp else 'ohne Sparte'} — {eur(wert)} / Monat")
    st.caption(f"Zusammen **{eur(gesamt)} / Monat**. Budgets mit Prognose (Kraftstoff, Essen, Freizeit) mit ihrem "
               "aktuellen Prognosewert, angesparte Positionen mit ihrer Rate.")
