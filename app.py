"""Einstieg: Anmeldung, Seitenleiste und Navigation.

Aufbau wie ein Konzern: DailyFinance ist die Holding (Ueberblick, Kapital
verteilen, Abgleich, Stammdaten – keine Ausgaben). Die Sparten handeln:
- fuelbudget.py   FuelBudget: Spritkosten, Verbrauch, Oelwechsel, Autokosten (fuer alle Nutzer)
- dailybudget.py  DailyBudget: Essen und Freizeit mit Prognose
- fixkosten.py    Fixkosten nach Kategorie, Ratenzaehler, Faelligkeiten
- depot.py        Vermoegen nach Klasse, Depot-Rendite
- kleidung.py, bildung.py, geschenke.py
Holding-Seiten: vermoegen.py (Uebersicht), kapital.py (Lohn verteilen),
buchungen.py (Einnahmen, Umbuchungen, Abgleich), abgleich.py (CSV-Abgleich der Karte),
belege.py (gescannte Belege), chat.py (Buchen per Satz/Foto, Telegram-Kopplung), verwaltung.py.
"""

import importlib

import streamlit as st

import anmeldung
import forecast
from finanzen import autokosten, beleg_scan, berechnung, bot_chat, csv_abgleich, daten, prognose_ui, sparte_ui, sparten, zwei_faktor

# Streamlit Cloud laedt nach einem git-Update nur app.py neu; bereits
# importierte Hilfsmodule bleiben sonst in alter Version im Speicher
# (-> ImportError bei neuen Funktionen). Reload kostet praktisch nichts.
# Reihenfolge: erst Module ohne Abhaengigkeiten, dann die, die sie nutzen.
for _modul in (forecast, anmeldung, berechnung, sparten, daten, zwei_faktor, prognose_ui, sparte_ui, csv_abgleich,
               beleg_scan, autokosten, bot_chat):
    importlib.reload(_modul)

# --- PAGE CONFIGURATION (muss der erste Streamlit-Aufruf sein) ---
st.set_page_config(
    page_title="FuelBudget",
    page_icon="⛽",
    layout="wide"
)

# Custom Dark Theme Styling
st.markdown("""
<style>
    .main { background-color: #020617; color: #f8fafc; }
    .stMetric { background-color: #0f172a; border: 1px solid #1e293b; padding: 15px; border-radius: 12px; }
    div[data-testid="stForm"] { background-color: #0f172a; border: 1px solid #1e293b; }
    div[data-testid="stDataFrame"] { background-color: #0f172a; border-radius: 12px; }
</style>
""", unsafe_allow_html=True)


# --- ANMELDUNG ---
anmeldung.link_weiterleitung()
nutzer = anmeldung.aktueller_nutzer()
if nutzer is None:
    anmeldung.login_seite()          # beendet den Lauf
if st.session_state.get("passwort_setzen"):
    anmeldung.passwort_setzen_seite()  # beendet den Lauf
anmeldung.cookie_aktualisieren()

if "flash" in st.session_state:
    st.toast(st.session_state.pop("flash"), icon="✅")


# --- NAVIGATION ---
fuelbudget = st.Page("seiten/fuelbudget.py", title="FuelBudget", icon="⛽", url_path="fuelbudget")

if anmeldung.finanzen_freigeschaltet():
    seiten = {
        "🏛️ DailyFinance (Holding)": [
            st.Page("seiten/vermoegen.py", title="Übersicht", icon="🏛️", url_path="vermoegen", default=True),
            st.Page("seiten/chat.py", title="Chat", icon="💬", url_path="chat"),
            st.Page("seiten/kapital.py", title="Kapital verteilen", icon="💶", url_path="kapital"),
            st.Page("seiten/buchungen.py", title="Buchungen & Abgleich", icon="🧾", url_path="buchungen"),
            st.Page("seiten/abgleich.py", title="Karten-Abgleich", icon="📄", url_path="abgleich"),
            st.Page("seiten/belege.py", title="Belege", icon="📎", url_path="belege"),
            st.Page("seiten/verwaltung.py", title="Konten & Töpfe", icon="🗂️", url_path="verwaltung"),
        ],
        "Sparten": [
            fuelbudget,
            st.Page("seiten/dailybudget.py", title="DailyBudget", icon="🍽️", url_path="dailybudget"),
            st.Page("seiten/fixkosten.py", title="Fixkosten", icon="📆", url_path="fixkosten"),
            st.Page("seiten/depot.py", title="Vermögen", icon="📈", url_path="depot"),
            st.Page("seiten/kleidung.py", title="Kleidung", icon="👕", url_path="kleidung"),
            st.Page("seiten/bildung.py", title="Bildung", icon="📚", url_path="bildung"),
            st.Page("seiten/geschenke.py", title="Geschenke", icon="🎁", url_path="geschenke"),
        ],
    }
else:
    # Ohne Freischaltung sieht man nur FuelBudget, wie bisher.
    seiten = [st.Page("seiten/fuelbudget.py", title="FuelBudget", icon="⛽", url_path="fuelbudget",
                      default=True)]

seite = st.navigation(seiten)

with st.sidebar:
    konto_col, abmelden_col = st.columns([3, 2], vertical_alignment="center")
    konto_col.caption(f"👤 {nutzer['email']}")
    if abmelden_col.button("Abmelden", width="stretch"):
        anmeldung.abmelden()
    anmeldung.passwort_aendern_bereich()
    st.markdown("---")

seite.run()
