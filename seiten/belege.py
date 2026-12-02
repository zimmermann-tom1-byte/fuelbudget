"""Holding: gescannte Belege (Archiv) – mit gespeichertem Bild, falls aufbewahrt."""

import pandas as pd
import streamlit as st

from finanzen import beleg_scan, daten, sparte_ui, zwei_faktor
from finanzen import berechnung as b

zwei_faktor.sicherstellen()
eur = b.eur
heute = sparte_ui.heute()

st.title("Belege 🧾")
st.caption("Alle gescannten Kassenbons und Rechnungen. Bilder gibt es nur von Belegen, die du aufbewahren wolltest "
           "(Garantie, Werkstatt, Fachbücher …).")

belege = daten.laden("belege")
if belege.empty:
    st.info("Noch keine Belege. Scannen kannst du in DailyBudget, Kleidung, Bildung, Geschenke und FuelBudget.")
    st.stop()
pos = daten.laden("beleg_positionen")
belege = belege.assign(datum=pd.to_datetime(belege["datum"]), summe=pd.to_numeric(belege["summe"], errors="coerce"))
belege = belege.sort_values(["datum", "erstellt_am"], ascending=False)

nur_bild = st.toggle("Nur aufbewahrte Belege (mit Bild)", value=False, key="belege_nur_bild")
if nur_bild:
    belege = belege[belege["bild_pfad"].notna()]
suche = st.text_input("Suche (Händler oder Artikel)", key="belege_suche").strip().lower()
if suche:
    treffer = set(pos.loc[pos["text"].fillna("").str.lower().str.contains(suche, regex=False), "beleg_id"])
    belege = belege[belege["haendler"].fillna("").str.lower().str.contains(suche, regex=False) | belege["id"].isin(treffer)]

for _, beleg in belege.head(50).iterrows():
    titel = f"{beleg['datum']:%d.%m.%Y} · {beleg['haendler'] or 'Beleg'} · {eur(float(beleg['summe']))}"
    with st.expander(("📎 " if pd.notna(beleg["bild_pfad"]) else "") + titel):
        p = pos[pos["beleg_id"] == beleg["id"]]
        if not p.empty:
            st.dataframe(pd.DataFrame({"Artikel": p["text"], "Kategorie": p["kategorie"].fillna(""),
                                       "Betrag": pd.to_numeric(p["betrag"], errors="coerce")}),
                         hide_index=True, width="stretch",
                         column_config={"Betrag": st.column_config.NumberColumn(format="%.2f €")})
        if isinstance(beleg["empfehlung"], str) and beleg["empfehlung"]:
            st.caption(f"🤖 {beleg['empfehlung']}")
        if pd.notna(beleg["bild_pfad"]):
            link = beleg_scan.bild_link(beleg["bild_pfad"])
            if link:
                if str(beleg["bild_pfad"]).endswith(".pdf"):
                    st.link_button("PDF öffnen", link)
                else:
                    st.image(link, width=360)
