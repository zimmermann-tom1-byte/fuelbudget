"""Bausteine fuer Sparten-Seiten: Ausgabe buchen (nur auf zustaendige Toepfe),
Monatsverlauf und die einfache Sparten-Seite (Kleidung, Bildung, Geschenke)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from finanzen import berechnung as b
from finanzen import daten, sparten, zwei_faktor

TZ = ZoneInfo("Europe/Berlin")
eur = b.eur


def heute() -> pd.Timestamp:
    return pd.Timestamp(datetime.now(TZ).date())


def topf_label_fn(d: dict):
    konto_name = dict(zip(d["konten"]["id"], d["konten"]["name"]))
    t = d["toepfe"]
    return lambda tid: f"{konto_name.get(t.set_index('id').at[tid, 'konto_id'], '?')} › " \
                       f"{t.set_index('id').at[tid, 'name']}" if tid in set(t["id"]) else "?"


def finanzierungs_toepfe(d: dict) -> list[str]:
    """Woraus eine Sparte ohne eigenes Budget bezahlt wird: liquide Holding-Toepfe
    (mit Notfall-Rang), in Notfall-Reihenfolge."""
    t = sparten.toepfe_der_sparte(d["toepfe"], "holding")
    t = t[t["notfall_rang"].notna()].sort_values(["notfall_rang", "name"])
    return list(t["id"])


def ausgabe_formular(d: dict, sparte: str, heute_: pd.Timestamp, key: str, topf_ids: list[str] | None = None,
                     kategorie: str | None = None, finanzierung: bool = False) -> None:
    """Ausgabe auf einen Topf dieser Sparte buchen. Mit `finanzierung` kann der
    Betrag im selben Schritt aus einem Holding-Topf (z. B. Sparbuch) in den
    Topf umgebucht werden: bezahlt mit der Karte, entnommen aus dem Sparbuch."""
    toepfe = d["toepfe"]
    t_opt = topf_ids if topf_ids is not None else list(sparten.toepfe_der_sparte(toepfe, sparte)["id"])
    if not t_opt:
        st.info("Diese Sparte hat noch keinen Topf. Lege ihn in der Holding unter **Konten & Töpfe** an.")
        return
    label = topf_label_fn(d)
    kategorien = sparten.SPARTEN[sparte]["kategorien"]
    q_opt = [None] + finanzierungs_toepfe(d) if finanzierung else [None]
    q_default = next((i for i, t in enumerate(q_opt) if t and toepfe.set_index("id").at[t, "name"] == "Sparbuch"), 0)
    with st.form(f"ausgabe_{key}", clear_on_submit=True):
        if len(t_opt) > 1:
            topf = st.selectbox("Topf", t_opt, format_func=label, key=f"{key}_topf")
        else:
            topf = t_opt[0]
            st.caption(f"Topf: **{label(topf)}**")
        c1, c2 = st.columns(2)
        datum = c1.date_input("Datum", value=heute_.date(), format="DD.MM.YYYY", key=f"{key}_datum")
        betrag = c2.number_input("Betrag (€)", min_value=0.0, step=0.01, format="%.2f", key=f"{key}_betrag")
        kat = kategorie or (st.selectbox("Kategorie", kategorien, key=f"{key}_kat") if len(kategorien) > 1
                            else kategorien[0])
        text = st.text_input("Beschreibung (optional)", key=f"{key}_text", placeholder="z. B. Rewe, Mensa")
        quelle = None
        if finanzierung:
            quelle = st.selectbox("Entnommen aus", q_opt, index=q_default, key=f"{key}_quelle",
                                  format_func=lambda t: "– Topf ist schon gefüllt –" if t is None else label(t),
                                  help="Bezahlt wird mit der Karte; der Betrag wird im selben Schritt aus diesem "
                                       "Topf in den Sparten-Topf umgebucht.")
        ok = st.form_submit_button("Ausgabe buchen", type="primary", width="stretch")
    if not ok:
        return
    if betrag <= 0:
        st.error("Bitte einen Betrag größer 0 eingeben.")
        return
    konto = toepfe.set_index("id").at[topf, "konto_id"]
    zeilen = []
    if quelle:
        zeilen += b.umbuchung(datum, toepfe.set_index("id").at[quelle, "konto_id"], quelle, konto, topf, betrag,
                              f"Finanzierung {kat}" + (f": {text.strip()}" if text.strip() else ""))
    zeilen.append({"datum": str(datum), "konto_id": konto, "topf_id": topf, "betrag": -round(betrag, 2),
                   "typ": "ausgabe", "kategorie": kat, "beschreibung": text.strip() or None})
    try:
        daten.konto_buchungen_speichern(zeilen, d["kurse"], d["zinssaetze"], d["konten"])
    except Exception as exc:
        st.error(daten.fehlertext(exc))
        return
    daten.nach_schreibzugriff(f"{kat}: {eur(betrag)} gebucht" + (" und aus dem Sparbuch finanziert." if quelle else "."))


def monatsverlauf(ausgaben: pd.DataFrame, monate: int, heute_: pd.Timestamp, farbe: str = "#38bdf8",
                  key: str | None = None) -> None:
    """Ausgaben je Monat (letzte n Monate) als Balken."""
    perioden = pd.period_range(end=heute_.to_period("M"), periods=monate, freq="M")
    je_monat = (-ausgaben.groupby(ausgaben["datum"].dt.to_period("M"))["betrag"].sum()).reindex(perioden, fill_value=0.0)
    fig = go.Figure()
    fig.add_trace(go.Bar(x=[p.strftime("%m/%Y") for p in perioden], y=je_monat.values, marker=dict(color=farbe),
                         hovertemplate="%{x}: %{y:.2f} €<extra></extra>"))
    fig.update_layout(template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                      margin=dict(l=20, r=20, t=20, b=20), height=260, yaxis=dict(title="€", gridcolor="#1e293b"))
    st.plotly_chart(fig, width="stretch", key=key)


def buchungsliste(ausgaben: pd.DataFrame, anzahl: int = 15) -> None:
    if ausgaben.empty:
        st.caption("Noch keine Ausgaben.")
        return
    a = ausgaben.sort_values("datum", ascending=False).head(anzahl)
    st.dataframe(pd.DataFrame({
        "Datum": a["datum"].dt.strftime("%d.%m.%Y"), "Betrag": -a["betrag"],
        "Kategorie": a["kategorie"].fillna(""), "Beschreibung": a["beschreibung"].fillna(""),
    }), hide_index=True, width="stretch", column_config={"Betrag": st.column_config.NumberColumn(format="%.2f €")})


def einfache_sparte(sparte: str) -> None:
    """Seite fuer Sparten ohne Prognose: Kleidung, Bildung, Geschenke."""
    zwei_faktor.sicherstellen()
    h = heute()
    d = daten.alles_aktuell(h)
    info = sparten.SPARTEN[sparte]
    st.title(f"{info['name']} {info['icon']}")
    st.caption(info["text"])

    alle = sparten.ausgaben_sparte(d["buchungen"], sparte)
    jahr = alle[alle["datum"].dt.year == h.year]
    monat = alle[alle["datum"].dt.to_period("M") == h.to_period("M")]
    zwoelf = alle[alle["datum"] > h - pd.DateOffset(months=12)]
    erste = alle["datum"].min() if not alle.empty else None
    monate_daten = max(sparten.monate_bis(erste, h) + 1, 1) if erste is not None else 0
    schnitt = float(-zwoelf["betrag"].sum()) / min(max(monate_daten, 1), 12) if monate_daten else 0.0

    c1, c2, c3 = st.columns(3)
    c1.metric(f"Diesen Monat", eur(float(-monat["betrag"].sum())), delta=f"{len(monat)} Ausgabe(n)", delta_color="off")
    c2.metric(f"Seit Jahresbeginn {h.year}", eur(float(-jahr["betrag"].sum())))
    c3.metric("⌀ pro Monat", eur(schnitt), delta=f"aus {min(monate_daten, 12)} Monat(en)", delta_color="off",
              help="Durchschnitt der letzten 12 Monate (bzw. seit der ersten Ausgabe).")

    toepfe = sparten.toepfe_der_sparte(d["toepfe"], sparte)
    fix = d["fixkosten"]
    budget = fix[fix["aktiv"] & fix["topf_id"].isin(toepfe["id"])] if not fix.empty else fix
    if budget.empty:
        st.info("Noch kein eigenes Monatsbudget: Ausgaben werden beim Buchen direkt aus dem **Sparbuch** "
                "finanziert. Sobald ein paar Monate Daten da sind, kann die Holding ein Monatsbudget anlegen – "
                f"der Durchschnitt oben ({eur(schnitt)}) ist dafür der Anhaltspunkt.")
    if sparte == "geschenke":
        st.caption(f"Jahressumme {h.year} bisher {eur(float(-jahr['betrag'].sum()))} → als Monatsrate "
                   f"{eur(float(-jahr['betrag'].sum()) / 12)}. Nach dem Dezember kannst du daraus die Rate fürs "
                   "nächste Jahr ableiten.")

    st.markdown("### Ausgabe buchen")
    from finanzen import beleg_scan
    with st.expander("📷 Beleg scannen", expanded=bool(st.session_state.get(f"{sparte}_scan_ergebnis"))):
        beleg_scan.scan_bereich(d, h, f"{sparte}_scan",
                                konto_standard=toepfe["konto_id"].iloc[0] if not toepfe.empty else None)
    ausgabe_formular(d, sparte, h, key=sparte, finanzierung=budget.empty)

    st.markdown("### Verlauf (12 Monate)")
    monatsverlauf(alle, 12, h, key=f"verlauf_{sparte}")
    st.markdown("### Letzte Ausgaben")
    buchungsliste(alle)


def vermoegen_klassen_anzeige(u, toepfe: pd.DataFrame) -> None:
    """Vermoegen nach Klasse: ein gestapelter Balken in den Klassenfarben,
    darunter je Klasse die Toepfe. Wachstum getrennt nach investiert / Cash."""
    v = sparten.vermoegen_nach_klasse(u.toepfe, toepfe)
    if v.empty:
        st.caption("Noch keine Vermögens-Töpfe mit Klasse. Zuordnen unter **Konten & Töpfe**.")
        return
    gesamt = float(v["wert"].sum())
    fig = go.Figure()
    for (klasse, teil), g in v.groupby(["klasse", "teil"], sort=False):
        info = sparten.VERMOEGEN_KLASSEN[klasse]
        farbe = sparten.WACHSTUM_CASH_FARBE if teil == "Cash" else info["farbe"]
        name = info["name"] + (f" · {teil}" if teil else "")
        wert = float(g["wert"].sum())
        anteil = wert / gesamt * 100 if gesamt else 0
        fig.add_trace(go.Bar(y=[""], x=[wert], orientation="h", name=name,
                             marker=dict(color=farbe, line=dict(color="#020617", width=2)),
                             text=f"{anteil:.0f} %" if anteil >= 6 else "", textposition="inside",
                             insidetextanchor="middle", textfont=dict(color="#020617", size=13),
                             hovertemplate=f"{name}: {eur(wert)} ({anteil:.1f} %)<extra></extra>"))
    fig.update_layout(barmode="stack", template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", height=120, margin=dict(l=0, r=0, t=10, b=0),
                      xaxis=dict(visible=False), yaxis=dict(visible=False), bargap=0.15,
                      legend=dict(orientation="h", yanchor="top", y=-0.05, xanchor="left", x=0))
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False}, key="vermoegen_klassen")
    for klasse, g in v.groupby("klasse", sort=False):
        info = sparten.VERMOEGEN_KLASSEN[klasse]
        zeilen = " · ".join(f"{r['topf_name']}{f' ({r.teil})' if r['teil'] else ''} {eur(r['wert'])}"
                            for _, r in g.iterrows())
        st.markdown(f"<span style='color:{info['farbe']}'>■</span> **{info['name']}** — "
                    f"{eur(float(g['wert'].sum()))}: {zeilen}", unsafe_allow_html=True)
        st.caption(info["text"])


def notfall_anzeige(u, toepfe: pd.DataFrame) -> None:
    """Notfall-Reihenfolge: was in welcher Stufe mobilisierbar ist (kumuliert)."""
    k = sparten.notfall_kaskade(u.toepfe, toepfe)
    if k.empty:
        st.caption("Noch keine Notfall-Ränge vergeben (unter **Konten & Töpfe**).")
        return
    st.dataframe(pd.DataFrame({
        "Rang": k["rang"], "Topf": k["topf_name"], "Konto": k["konto_name"],
        "Wert": k["wert"], "Bis hier verfügbar": k["kumuliert"],
    }), hide_index=True, width="stretch", column_config={
        "Wert": st.column_config.NumberColumn(format="%.2f €"),
        "Bis hier verfügbar": st.column_config.NumberColumn(format="%.2f €")})
    st.caption("Fixkosten-Töpfe (auch der Geldmarktfonds) sind bewusst nicht angreifbar. Bargeld und Silber stehen "
               "außerhalb: Sie sind für den Ausnahmezustand, nicht für Liquiditätsengpässe. Das Depot kommt zuletzt, "
               "weil beim Verkauf Verluste entstehen können.")
