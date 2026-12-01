"""Gemeinsame Anzeige der Prognose-Automatik (FuelBudget und DailyBudget).

Beide Sparten rechnen nach demselben Prinzip: Wochensummen, Rueckblick-Test
aller Modelle, Puffer aus den bisherigen Prognosefehlern.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from forecast import AUTO_HORIZONT, AUTO_MIN_TRAIN


def automatik_fenster(a: dict | None, n_basis: int, verhalten: str = "Fahrverhalten",
                      ersatz_text: str | None = None) -> None:
    """Inhalt des Fensters 'So arbeitet die Automatik'. a = Ergebnis von auto_select."""
    if a is None:
        st.info(ersatz_text or (
            f"Für einen fairen Rückblick-Test braucht die Automatik mindestens "
            f"{AUTO_MIN_TRAIN + AUTO_HORIZONT} abgeschlossene Wochen, vorhanden sind {n_basis}. "
            "Bis dahin nutzt sie den bewährten Standard EMA mit K = 0,15 und 10 % Puffer."))
        return
    rk = a["ranking"]
    zweiter = rk.iloc[1]
    abstand = (zweiter["mae"] - a["mae"]) / a["mae"] * 100 if a["mae"] else 0.0

    p1, p2, p3 = st.columns(3)
    p1.metric("Gewähltes Modell", a["label"])
    p2.metric("Puffer", f"{a['puffer']:+d} %")
    p3.metric("⌀ Fehler (4 Wochen)", f"{a['mae']:.2f} €")

    st.markdown(f"""
**Kurz gesagt:** Von {len(rk)} getesteten Einstellungen hätte **{a['label']}** deine tatsächlichen
4-Wochen-Ausgaben in der Vergangenheit am genauesten vorhergesagt – im gewichteten Mittel
**{a['mae']:.2f} €** daneben. Der Puffer von **{a['puffer']:+d} %** sorgt dafür, dass das Budget in
**{a['reicht_quote'] * 100:.0f} %** der getesteten Zeiträume gereicht hätte (Ziel: {a['ziel'] * 100:.0f} %).

Grundlage: {a['n_wochen']} abgeschlossene Wochen, davon {a['min_train']} als Anlauf,
{a['n_tests']} Testzeiträume à {a['horizont']} Wochen.
""")
    if abstand < 5:
        st.caption(
            f"Hinweis: Platz 2 ({zweiter['label']}) liegt nur {abstand:.1f} % dahinter – die Modelle sind "
            "praktisch gleich gut. Die Wahl kann daher mit neuen Daten zwischen beiden wechseln."
        )
    if a["bias"] > 0:
        st.caption(f"Bias {a['bias']:+.2f} €: Das Modell hat im Mittel eher **zu wenig** prognostiziert – der Puffer gleicht das aus.")
    else:
        st.caption(f"Bias {a['bias']:+.2f} €: Das Modell hat im Mittel eher **zu viel** prognostiziert.")

    st.markdown("##### Schritt 1 – Rückblick-Test (Backtesting)")
    st.markdown(
        "Für jede vergangene Woche *t* wird so getan, als wären nur die Wochen **davor** bekannt. "
        "Jedes Modell macht damit seine Wochenprognose $\\hat y_t$, die mit 4 multipliziert gegen "
        "die tatsächliche Summe der nächsten 4 Wochen verglichen wird:"
    )
    st.latex(r"e_t = \sum_{i=0}^{3} y_{t+i} \;-\; 4\,\hat y_t")
    st.markdown("##### Schritt 2 – Jüngere Fehler zählen mehr")
    st.markdown(
        f"Damit sich die Automatik an verändertes {verhalten} anpasst, halbiert sich das Gewicht eines "
        f"Testzeitraums alle {a['halbwertszeit']:.0f} Wochen ($a_t$ = Alter in Wochen):"
    )
    st.latex(rf"w_t = 0{{,}}5^{{\,a_t/{a['halbwertszeit']:.0f}}} \qquad "
             r"\text{gMAE} = \frac{\sum_t w_t\,|e_t|}{\sum_t w_t}")
    st.markdown("Das Modell mit dem kleinsten gMAE gewinnt (bei Gleichstand entscheidet der RMSE).")

    tabelle = rk.head(8)[["label", "mae", "rmse", "bias", "aktuell"]].rename(columns={
        "label": "Modell", "mae": "gMAE (€)", "rmse": "RMSE (€)",
        "bias": "Bias (€)", "aktuell": "Prognose/Woche heute (€)",
    })
    tabelle.index = range(1, len(tabelle) + 1)
    st.dataframe(tabelle.round(2), width="stretch")

    st.markdown("##### Schritt 3 – Puffer aus den Prognosefehlern")
    st.markdown(
        "Für jeden Testzeitraum wird das Verhältnis Ist zu Prognose gebildet. Der Puffer ist das "
        f"(gewichtete) {a['ziel'] * 100:.0f}-%-Quantil dieser Verhältnisse, aufgerundet:"
    )
    st.latex(rf"r_t = \frac{{\sum_{{i=0}}^{{3}} y_{{t+i}}}}{{4\,\hat y_t}} \qquad "
             rf"\text{{Puffer}} = \left\lceil \left(q_{{{a['ziel']:.2f}}}(r) - 1\right)\cdot 100 \right\rceil "
             rf"= \lceil ({a['quantil']:.3f} - 1)\cdot 100 \rceil = {a['puffer']}\,\%")
    st.caption("Begrenzt auf −10 % bis +100 %, wie beim manuellen Regler.")

    f = a["fenster"]
    bt_fig = go.Figure()
    bt_fig.add_trace(go.Bar(
        x=f["start"], y=f["ist"], name="Ist (4 Wochen)", marker=dict(color="#38bdf8"),
        hovertemplate="ab %{x|%d.%m.%Y}: %{y:.2f} €<extra></extra>",
    ))
    bt_fig.add_trace(go.Scatter(
        x=f["start"], y=f["prognose"], mode="lines", name="Prognose",
        line=dict(color="#94a3b8", width=2, dash="dot"),
    ))
    bt_fig.add_trace(go.Scatter(
        x=f["start"], y=f["prognose"] * (1 + a["puffer"] / 100), mode="lines",
        name=f"Prognose + {a['puffer']} % Puffer", line=dict(color="#f59e0b", width=2.5),
    ))
    bt_fig.update_layout(
        template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=20, r=20, t=30, b=20), height=320,
        xaxis=dict(title="Beginn des 4-Wochen-Zeitraums", gridcolor="#1e293b"),
        yaxis=dict(title="€", gridcolor="#1e293b"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    st.markdown(f"**Rückblick-Test von {a['label']}:** Wo der blaue Balken über der orangen Linie liegt, hätte das Budget nicht gereicht.")
    st.plotly_chart(bt_fig, width="stretch")


def wochen_chart(weekly: pd.Series, basis: pd.Series, trend: pd.Series, wochenbudget: float,
                 trend_name: str, key: str | None = None) -> None:
    """Balken je Kalenderwoche, Prognose-Trend und aktuelles Wochenbudget."""
    fig = go.Figure()
    if not weekly.empty:
        laufend = ~weekly.index.isin(basis.index)
        fig.add_trace(go.Bar(
            x=weekly.index, y=weekly.values, name="Ausgaben pro KW (€)",
            marker=dict(color=np.where(laufend, "rgba(56, 189, 248, 0.35)", "#38bdf8")),
            hovertemplate="KW ab %{x|%d.%m.%Y}: %{y:.2f} €<extra></extra>",
        ))
        if not trend.empty:
            fig.add_trace(go.Scatter(x=trend.index, y=trend.values, mode="lines", name=trend_name,
                                     line=dict(color="#f59e0b", width=2.5, shape="spline")))
        if wochenbudget > 0:
            fig.add_hline(y=wochenbudget, line_dash="dash", line_color="#64748b", line_width=1.5,
                          annotation_text="Aktuelles Wochenbudget", annotation_position="top left",
                          annotation_font_color="#94a3b8")
    fig.update_layout(
        template="plotly_dark", paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=20, r=20, t=30, b=20), height=320,
        xaxis=dict(title="Kalenderwoche (Montag)", gridcolor="#1e293b"),
        yaxis=dict(title="Betrag (€)", gridcolor="#1e293b"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    st.plotly_chart(fig, width="stretch", key=key)
