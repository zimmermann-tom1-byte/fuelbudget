"""Sparte Fixkosten: Positionen nach Kategorie (mit Ratenzaehler), Faelligkeiten, Pflege.

Nur Positionen, deren Topf zur Sparte Fixkosten gehoert. Kraftstoff (FuelBudget)
sowie Essen/Freizeit (DailyBudget) sind Budgets anderer Sparten; den Lohn
verteilt die Holding (Seite Kapital verteilen).

Arten:
- direkt:   Monatlich einzahlen, wird abgebucht (Volksbank, Ausgabentopf, Bargeld)
- ansparen: Rate pro Monat im Geldmarktfonds, Auszahlung bei Faelligkeit
- budget:   Monatsbetrag, der nach und nach verbraucht wird (Kraftstoff, Tankungen
            kommen automatisch aus FuelBudget)
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from finanzen import berechnung as b
from finanzen import daten, sparten, zwei_faktor

zwei_faktor.sicherstellen()

TZ = ZoneInfo("Europe/Berlin")
heute = pd.Timestamp(datetime.now(TZ).date())
eur = b.eur

d = daten.alles_aktuell(heute)
konten, toepfe, fix_alle = d["konten"], d["toepfe"], d["fixkosten"]
# Nur Positionen dieser Sparte (ohne Topf: hier, damit sie nicht verloren gehen)
eigene_toepfe = set(sparten.toepfe_der_sparte(toepfe, "fixkosten", nur_aktiv=False)["id"])
fix = fix_alle[fix_alle["topf_id"].isin(eigene_toepfe) | fix_alle["topf_id"].isna()] if not fix_alle.empty else fix_alle
konto_name = dict(zip(konten["id"], konten["name"]))
topf_name = dict(zip(toepfe["id"], toepfe["name"]))
topf_konto = dict(zip(toepfe["id"], toepfe["konto_id"]))
bewertung = dict(zip(konten["id"], konten["bewertung"]))


def topf_label(tid):
    return f"{konto_name.get(topf_konto.get(tid), '?')} › {topf_name.get(tid, '?')}"


def _schreiben(aktion, meldung):
    try:
        aktion()
    except Exception as exc:
        st.error(daten.fehlertext(exc))
        return
    daten.nach_schreibzugriff(meldung)


u = b.ueberblick(konten, toepfe, d["buchungen"], d["zinssaetze"], d["verbindlichkeiten"], heute, d["kurse"])
ts = u.toepfe
werte = ts.set_index("topf_key")["wert"].to_dict()
einstand = ts.set_index("topf_key")["einstand"].to_dict()
status = b.fixkosten_status(fix, ts, heute)
aktiv = status

st.title("Fixkosten 📆")

st.caption("Lohn verteilen? Das macht jetzt die Holding unter **Kapital verteilen** – dort werden alle Sparten "
           "auf einmal gefüllt.")
st.page_link("seiten/kapital.py", label="Zu Kapital verteilen", icon="💶")

if fix.empty:
    st.info("Noch keine Fixkosten erfasst. Lege unten die erste an.")

# --- UEBERBLICK -------------------------------------------------------------------------
if not aktiv.empty:
    pro_monat = float(aktiv["pro_monat"].sum())
    k1, k2, k3 = st.columns(3)
    k1.metric("Fixkosten pro Monat", eur(pro_monat),
              help="Alles auf einen Monat umgerechnet (Raten), z. B. KFZ 210 € vierteljährlich = 70 € Rate.")
    k2.metric("davon monatlich", eur(float(aktiv.loc[aktiv["modus"] != "ansparen", "pro_monat"].sum())))
    k3.metric("davon angespart", eur(float(aktiv.loc[aktiv["modus"] == "ansparen", "pro_monat"].sum())),
              help="Positionen, die alle paar Monate fällig werden – erkennbar am Ratenzähler, z. B. 3/6.")

    warnungen = aktiv[aktiv["fehlt_bei_faelligkeit"] > 0.005]
    for _, f in warnungen.iterrows():
        st.warning(
            f"**{f['name']}**: Fällig am {f['naechste_faelligkeit']:%d.%m.%Y} sind {eur(f['betrag'])} nötig. "
            f"Mit {f['raten']:.0f} von {f['intervall_monate']} Raten und {f['einzahlungen_bis_faellig']} weiteren "
            f"Einzahlung(en) bis dahin fehlen voraussichtlich **{eur(f['fehlt_bei_faelligkeit'])}**. "
            "Stimmt die Fälligkeit? Sonst kommt der Rest aus dem Rest-Topf."
        )

    st.markdown("### Nach Kategorie")
    reihenfolge = {k: i for i, k in enumerate(sparten.FIX_KATEGORIEN)}
    aktiv = aktiv.assign(_kat=aktiv["kategorie"].fillna("ohne Kategorie"),
                         _o=aktiv["kategorie"].map(reihenfolge).fillna(99))
    for kat, gruppe in aktiv.sort_values(["_o", "name"]).groupby("_kat", sort=False):
        with st.expander(f"**{kat}** — {eur(float(gruppe['pro_monat'].sum()))} / Monat", expanded=False):
            for _, f in gruppe.iterrows():
                w = werte.get(f["topf_id"], 0.0)
                ort = konto_name.get(f["konto_id"], "?")
                if f["modus"] == "ansparen":
                    _, _, zaehler = sparten.raten_zaehler(f["naechste_faelligkeit"], f["intervall_monate"], heute)
                    st.progress(max(min(w / f["betrag"], 1.0), 0.0) if f["betrag"] else 0.0,
                                text=f"**{f['name']} {zaehler}** — {eur(f['pro_monat'])} / Monat · 🔁 angespart")
                    st.caption(f"{eur(w)} von {eur(f['betrag'])} · fällig {f['naechste_faelligkeit']:%d.%m.%Y} · {ort}")
                else:
                    auto = "automatisch" if f["auto_abbuchen"] else "per Klick"
                    st.markdown(f"**{f['name']}** — {eur(f['betrag'])} · nächste Abbuchung "
                                f"{f['naechste_faelligkeit']:%d.%m.%Y} ({auto}) · {ort} · im Topf {eur(w)}")
    rest_toepfe = {t for t in aktiv["rest_topf_id"].dropna()}
    if rest_toepfe:
        st.caption("Puffer: " + " · ".join(f"**{topf_name.get(rt, '?')}** {eur(werte.get(rt, 0.0))}" for rt in rest_toepfe))
    st.caption("Ratenzähler: Im Fälligkeitsmonat steht z. B. 6/6, im Monat danach 1/6. Verschiebt sich ein Termin, "
               "änderst du nur die Fälligkeit unten – Zähler und Rate ziehen mit.")

    # --- FAELLIGKEITEN ------------------------------------------------------------------
    st.markdown("### Nächste Fälligkeiten (60 Tage)")
    bald = aktiv[(aktiv["modus"] != "budget") & (aktiv["naechste_faelligkeit"] <= heute + pd.Timedelta(days=60))]
    if bald.empty:
        st.caption("Nichts fällig in den nächsten 60 Tagen.")
    for _, f in bald.sort_values("naechste_faelligkeit").iterrows():
        tage = (f["naechste_faelligkeit"] - heute).days
        wann = "überfällig" if tage < 0 else ("heute" if tage == 0 else f"in {tage} Tagen")
        c1, c2 = st.columns([3, 1], vertical_alignment="center")
        c1.markdown(f"**{f['name']}** — {eur(f['betrag'])} · {f['naechste_faelligkeit']:%d.%m.%Y} ({wann}) · "
                    f"{topf_label(f['topf_id']) if isinstance(f['topf_id'], str) else 'kein Topf'}")
        if f["auto_abbuchen"]:
            c2.caption("🔁 wird automatisch gebucht")
            continue
        with c2.popover("✅ Bezahlt", width="stretch"):
            with st.form(f"bezahlt_{f['id']}"):
                ist = st.number_input("Tatsächlicher Betrag (€)", min_value=0.0, value=float(f["betrag"]),
                                      step=0.01, format="%.2f", key=f"ist_{f['id']}")
                bdat = st.date_input("Datum", value=heute.date(), format="DD.MM.YYYY", key=f"bdat_{f['id']}")
                ok = st.form_submit_button("Buchen", type="primary", width="stretch")
            if ok:
                if not isinstance(f["topf_id"], str):
                    st.error("Bitte der Position zuerst einen Topf zuordnen.")
                else:
                    kurs, _ = b.kurs_geschaetzt(d["kurse"], d["zinssaetze"], f["konto_id"], bdat)
                    neu_dat = b.monate_weiter(f["naechste_faelligkeit"], f["intervall_monate"])

                    def _bezahlt(f=f, ist=ist, bdat=bdat, kurs=kurs, neu_dat=neu_dat):
                        zeilen = b.zahlung_buchen(f, ist, bdat, werte.get(f["topf_id"], 0.0),
                                                  bewertung.get(f["konto_id"], "saldo"), kurs)
                        daten.einfuegen("buchungen", zeilen)
                        daten.aendern("fixkosten", f["id"], {"naechste_faelligkeit": str(neu_dat.date())})
                    _schreiben(_bezahlt, f"{f['name']} gebucht, nächste Fälligkeit {neu_dat:%d.%m.%Y}.")

    with st.expander("So rechnet das Tool"):
        st.markdown(
            "- **Direkt** (Volksbank, Ausgabentopf, Bargeld): Der Lohn-Assistent zahlt ein, was bis Ende des nächsten "
            "Monats abgebucht wird, abzüglich dessen, was noch im Topf liegt. Lastschriften mit „automatisch“ bucht "
            "das Tool am Fälligkeitstag selbst. Zahlst du weniger (z. B. ZZV unter 5 €), geht der Rest in die "
            "Sicherheitsmarge.\n"
            "- **Ansparen** (Geldmarktfonds): jeden Monat die Rate. Bei „Rest-Topf“ (KFZ, Linsen, Zahnarzt, GoodNotes) "
            "wandern Aufrundung und Zinsen nach der Zahlung in „Überschuss & Zinsen“, und ein Fehlbetrag kommt von "
            "dort. Bei „verrechnen“ (ESN) bleibt die Differenz im Topf, und die nächste Rate wird entsprechend kleiner.\n"
            "- **Warnung:** Reichen angesparte Raten plus die noch möglichen Einzahlungen bis zur Fälligkeit nicht, "
            "zeigt das Tool den Fehlbetrag an."
        )

# --- PFLEGE ------------------------------------------------------------------------------
st.markdown("### Position anlegen oder bearbeiten")
f_opt = [None] + list(fix["id"])
f_namen = dict(zip(fix["id"], fix["name"] + fix["aktiv"].map({True: "", False: " (inaktiv)"}))) if not fix.empty else {}
f_id = st.selectbox("Position", f_opt, key="fix_auswahl",
                    format_func=lambda i: "➕ Neu anlegen" if i is None else f_namen.get(i, i))
alt = fix.set_index("id").loc[f_id] if f_id else None

t_opt = list(sparten.toepfe_der_sparte(toepfe, "fixkosten")["id"])
if alt is not None and isinstance(alt["topf_id"], str) and alt["topf_id"] not in t_opt:
    t_opt.append(alt["topf_id"])
NEUER_TOPF = "__neu__"
k_opt = list(konten.loc[konten["aktiv"], "id"])
modi, regeln, intervalle, kategorien = ["direkt", "ansparen"], list(b.REST_REGELN), list(b.INTERVALLE), sparten.FIX_KATEGORIEN

with st.form(f"fix_form_{f_id}"):
    name = st.text_input("Name", value="" if alt is None else alt["name"], max_chars=60, placeholder="z. B. Kfz-Versicherung")
    modus = st.selectbox("Art", modi, format_func=b.FIXKOSTEN_MODI.get,
                         index=modi.index(alt["modus"]) if alt is not None and alt["modus"] in modi else 0)
    c1, c2, c3 = st.columns(3)
    betrag = c1.number_input("Rechnungsbetrag (€)", min_value=0.0, step=1.0, format="%.2f",
                             value=float(alt["betrag"]) if alt is not None else 0.0)
    intervall = c2.selectbox("Intervall", intervalle, format_func=b.INTERVALLE.get,
                             index=intervalle.index(int(alt["intervall_monate"])) if alt is not None else 0)
    rate = c3.number_input("Rate pro Monat (€, leer = Betrag ÷ Intervall)", min_value=0.0, step=1.0, format="%.2f",
                           value=float(alt["rate_monat"]) if alt is not None and pd.notna(alt["rate_monat"]) else None,
                           help="z. B. 102 € statt 101,33 € (aufgerundet)")
    c4, c5 = st.columns(2)
    faellig = c4.date_input("Nächste Fälligkeit", format="DD.MM.YYYY",
                            value=alt["naechste_faelligkeit"].date() if alt is not None else heute.date())
    kat_alt = alt["kategorie"] if alt is not None and pd.notna(alt["kategorie"]) else "Abos & Verträge"

    kategorie = c5.selectbox("Kategorie", kategorien, index=kategorien.index(kat_alt) if kat_alt in kategorien else 0)
    topf_opt = t_opt + [NEUER_TOPF]
    topf = st.selectbox("Topf", topf_opt,
                        format_func=lambda t: "➕ Neuer Topf (Name der Position) im Konto unten" if t == NEUER_TOPF else topf_label(t),
                        index=topf_opt.index(alt["topf_id"]) if alt is not None and alt["topf_id"] in topf_opt
                        else len(topf_opt) - 1)
    neues_konto = st.selectbox("Konto für den neuen Topf", k_opt, format_func=konto_name.get,
                               help="Nur relevant bei „Neuer Topf“.")
    c6, c7 = st.columns(2)
    regel = c6.selectbox("Überschuss / Fehlbetrag", regeln, format_func=b.REST_REGELN.get,
                         index=regeln.index(alt["rest_regel"]) if alt is not None else 0)
    rest_opt = [None] + t_opt
    rest_topf = c7.selectbox("Rest-Topf", rest_opt,
                             format_func=lambda t: "– keiner –" if t is None else topf_label(t),
                             index=rest_opt.index(alt["rest_topf_id"]) if alt is not None and alt["rest_topf_id"] in rest_opt else 0,
                             help="z. B. Sicherheitsmarge (Volksbank) oder Überschuss & Zinsen (Geldmarktfonds)")
    auto = st.checkbox("Lastschrift automatisch buchen", value=False if alt is None else bool(alt["auto_abbuchen"]),
                       help="Nur bei Art „Direkt“ und festem Betrag. Das Tool bucht am Fälligkeitstag selbst.")
    notiz = st.text_input("Notiz", value="" if alt is None or pd.isna(alt["notiz"]) else alt["notiz"])
    aktiv_cb = st.checkbox("Aktiv", value=True if alt is None else bool(alt["aktiv"]))
    ok = st.form_submit_button("Speichern", type="primary", width="stretch")
if ok:
    if not name.strip() or betrag <= 0:
        st.error("Bitte Name und einen Betrag größer 0 eingeben.")
    elif rest_topf is not None and topf != NEUER_TOPF and topf_konto.get(rest_topf) != topf_konto.get(topf):
        st.error("Der Rest-Topf muss im selben Konto liegen wie der Topf der Position.")
    else:
        def _speichern():
            tid = topf
            if tid == NEUER_TOPF:
                tid = daten.topf_anlegen({"name": name.strip(), "stufe": "fixkosten", "konto_id": neues_konto,
                                          "sparte": "fixkosten"})
            werte_fix = {"name": name.strip(), "betrag": round(betrag, 2), "intervall_monate": int(intervall),
                         "rate_monat": round(rate, 2) if rate else None, "naechste_faelligkeit": str(faellig),
                         "topf_id": tid, "konto_id": topf_konto.get(tid, neues_konto), "modus": modus,
                         "rest_regel": regel, "rest_topf_id": rest_topf, "auto_abbuchen": bool(auto and modus == "direkt"),
                         "kategorie": kategorie,
                         "notiz": notiz.strip() or None, "aktiv": aktiv_cb}
            if f_id is None:
                daten.einfuegen("fixkosten", werte_fix)
            else:
                daten.aendern("fixkosten", f_id, werte_fix)
        _schreiben(_speichern, f"„{name.strip()}“ gespeichert.")
if f_id:
    with st.popover("🗑️ Position löschen"):
        st.write("Bereits gebuchte Zahlungen und der Topf bleiben erhalten.")
        if st.button("Endgültig löschen", key="fix_loeschen"):
            _schreiben(lambda: daten.loeschen("fixkosten", [f_id]), "Position gelöscht.")

if not fix.empty:
    alle = b.fixkosten_status(fix.assign(aktiv=True), ts, heute)
    st.dataframe(pd.DataFrame({
        "Name": alle["name"],
        "Art": alle["modus"].map({"direkt": "Direkt", "ansparen": "Ansparen", "budget": "Budget"}),
        "Rate": [sparten.raten_zaehler(fa, iv, heute)[2] if m == "ansparen" else ""
                 for fa, iv, m in zip(alle["naechste_faelligkeit"], alle["intervall_monate"], alle["modus"])],
        "Betrag": alle["betrag"],
        "Intervall": alle["intervall_monate"].map(b.INTERVALLE),
        "Rate / Monat": alle["pro_monat"],
        "Nächste Fälligkeit": alle["naechste_faelligkeit"].dt.strftime("%d.%m.%Y"),
        "Topf": [topf_label(t) if isinstance(t, str) else "–" for t in alle["topf_id"]],
        "Im Topf": alle["wert"],
        "Auto": alle["auto_abbuchen"],
        "Aktiv": fix.set_index("id").loc[alle["id"], "aktiv"].values,
    }), hide_index=True, width="stretch", column_config={
        "Betrag": st.column_config.NumberColumn(format="%.2f €"),
        "Rate / Monat": st.column_config.NumberColumn(format="%.2f €"),
        "Im Topf": st.column_config.NumberColumn(format="%.2f €"),
    })
