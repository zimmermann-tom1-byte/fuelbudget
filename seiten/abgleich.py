"""Holding: Karten-Abgleich mit dem Trading-212-Export (CSV)."""

import hashlib

import pandas as pd
import streamlit as st

from finanzen import beleg_scan, csv_abgleich, daten, sparte_ui, sparten, zwei_faktor
from finanzen import berechnung as b

zwei_faktor.sicherstellen()

heute = sparte_ui.heute()
eur = b.eur
d = daten.alles_aktuell(heute)
konten, toepfe = d["konten"], d["toepfe"]
k_name = dict(zip(konten["id"], konten["name"]))
t_name = dict(zip(toepfe["id"], toepfe["name"]))
s = st.session_state

st.title("Karten-Abgleich 📄")
st.caption("Einmal im Monat: In der Trading-212-App unter *Verlauf → Exportieren* die Transaktionen als CSV "
           "exportieren und hier hochladen. Das Tool findet fehlende und doppelte Buchungen. Es braucht keinen "
           "Zugriff auf dein Konto – nur die Datei.")
csv_abgleich.erinnerung(heute)

importe = daten.laden("csv_importe")
if not importe.empty:
    letzte = importe.sort_values("bis").iloc[-1]
    st.caption(f"Zuletzt abgeglichen bis **{pd.Timestamp(letzte['bis']):%d.%m.%Y}** "
               f"({int(letzte['zeilen'])} Kartenzahlungen, {k_name.get(letzte['konto_id'], '?')}).")

einst = daten.einstellungen()
k_opt = list(konten.loc[konten["aktiv"], "id"])
k_std = einst.get("tank_konto_id")
if k_std not in k_opt:
    k_std = next((k for k in k_opt if "ausgabentopf" in k_name[k].lower()), k_opt[0] if k_opt else None)
konto = st.selectbox("Konto, zu dem die Karte gehört", k_opt, index=k_opt.index(k_std) if k_std else 0,
                     format_func=k_name.get, key="abgl_csv_konto")
datei = st.file_uploader("Trading-212-Export (CSV)", type=["csv"], key="abgl_csv_datei")
if datei is None:
    st.stop()

inhalt = datei.getvalue()
try:
    karte = csv_abgleich.einlesen(inhalt)
except Exception as exc:
    st.error(f"Datei konnte nicht gelesen werden: {exc}")
    st.stop()
if karte.empty:
    st.info("In der Datei sind keine Kartenzahlungen.")
    st.stop()

# Abgleich protokollieren (fuer die monatliche Erinnerung) – einmal je Datei
fingerabdruck = hashlib.sha256(inhalt).hexdigest()
if s.get("abgl_csv_protokolliert") != fingerabdruck:
    try:
        daten.einfuegen("csv_importe", {"konto_id": konto, "von": str(karte["datum"].min().date()),
                                        "bis": str(karte["datum"].max().date()), "zeilen": int(len(karte))})
        s["abgl_csv_protokolliert"] = fingerabdruck
    except Exception as exc:
        st.caption(f"Abgleich konnte nicht protokolliert werden: {daten.fehlertext(exc)}")

karte, uebrig = csv_abgleich.abgleichen(karte, d["buchungen"], konto)
fehlt = karte[karte["buchung"].isna()].copy()
n_ok = int(karte["buchung"].notna().sum())

c1, c2, c3 = st.columns(3)
c1.metric("Kartenzahlungen", len(karte), delta=f"{karte['datum'].min():%d.%m.} – {karte['datum'].max():%d.%m.%Y}",
          delta_color="off")
c2.metric("✅ gefunden", n_ok)
c3.metric("⚠️ fehlen im Tool", len(fehlt), delta=eur(float(-fehlt["betrag"].sum())) if len(fehlt) else None,
          delta_color="off")

# --- FEHLENDE KARTENZAHLUNGEN -------------------------------------------------------------
if not fehlt.empty:
    st.markdown("### Fehlen im Tool")
    _r = daten.laden("haendler_regeln")
    _r = _r[_r["art"].fillna("ausgabe") == "ausgabe"] if "art" in _r.columns else _r   # keine Bon-Artikel
    regeln = dict(zip(_r["haendler"], _r["kategorie"]))
    fehlt["Kategorie"] = [csv_abgleich.kategorie_vorschlag(h, m, regeln) for h, m in zip(fehlt["haendler"], fehlt["mcc"])]
    fehlt["Übernehmen"] = fehlt["Kategorie"].notna() & (fehlt["Kategorie"] != "Auto")
    tabelle = pd.DataFrame({
        "Übernehmen": fehlt["Übernehmen"], "Datum": fehlt["datum"].dt.date, "Händler": fehlt["haendler"],
        "Betrag": -fehlt["betrag"], "Kategorie": fehlt["Kategorie"], "ref": fehlt["ref"],
    })
    bearbeitet = st.data_editor(
        tabelle, hide_index=True, width="stretch", key="abgl_csv_fehlt",
        disabled=["Datum", "Händler", "Betrag"], column_order=["Übernehmen", "Datum", "Händler", "Betrag", "Kategorie"],
        column_config={"Übernehmen": st.column_config.CheckboxColumn("✓"),
                       "Betrag": st.column_config.NumberColumn(format="%.2f €"),
                       "Kategorie": st.column_config.SelectboxColumn("Kategorie", options=b.AUSGABE_KATEGORIEN)})
    st.caption("Tankungen (Kategorie Auto) bitte in **FuelBudget** nachtragen – dort gehört der Kilometerstand dazu. "
               "Die Kategorie merkt sich das Tool je Händler für den nächsten Abgleich.")
    auswahl = bearbeitet[bearbeitet["Übernehmen"] & bearbeitet["Kategorie"].notna()]
    if st.button(f"✅ {len(auswahl)} Zahlung(en) übernehmen", type="primary", width="stretch",
                 key="abgl_csv_uebernehmen", disabled=auswahl.empty):
        zeilen, ohne_topf = [], []
        for _, r in auswahl.iterrows():
            topf = beleg_scan.standard_topf(d, r["Kategorie"], konto)
            if topf is None:
                ohne_topf.append(r["Händler"])
                continue
            zeilen.append({"datum": str(r["Datum"]), "konto_id": konto, "topf_id": topf,
                           "betrag": -round(float(r["Betrag"]), 2), "typ": "ausgabe", "kategorie": r["Kategorie"],
                           "beschreibung": f"{r['Händler']} (Karten-Abgleich)"})
        try:
            if zeilen:
                daten.konto_buchungen_speichern(zeilen, d["kurse"], d["zinssaetze"], konten)
            for h, kat in {r["Händler"]: r["Kategorie"] for _, r in auswahl.iterrows() if r["Händler"]}.items():
                daten.einfuegen_oder_ersetzen("haendler_regeln", {"haendler": h[:120], "kategorie": kat}, "user_id,haendler")
        except Exception as exc:
            st.error(daten.fehlertext(exc))
        else:
            daten.nach_schreibzugriff(f"{len(zeilen)} Kartenzahlung(en) übernommen."
                                      + (f" Ohne passenden Topf: {', '.join(ohne_topf)}" if ohne_topf else ""))
else:
    st.success("Alle Kartenzahlungen sind im Tool. 👍")

# --- IM TOOL, ABER NICHT AUF DER KARTE -------------------------------------------------------
if not uebrig.empty:
    st.markdown("### Im Tool, aber keine Kartenzahlung")
    st.caption("Buchungen auf diesem Konto im Zeitraum der Datei, zu denen keine Kartenzahlung passt: doppelt "
               "gebucht, mit einer anderen Karte bezahlt oder Betrag vertippt? Löschen kannst du sie unter "
               "**Buchungen & Abgleich**.")
    st.dataframe(pd.DataFrame({"Datum": uebrig["datum"].dt.strftime("%d.%m.%Y"), "Betrag": -uebrig["betrag"],
                               "Beschreibung": uebrig["text"].fillna("")}),
                 hide_index=True, width="stretch", column_config={"Betrag": st.column_config.NumberColumn(format="%.2f €")})
