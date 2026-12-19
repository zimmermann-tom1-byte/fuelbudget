"""Bon-Scan: Foto eines Kassenbons/einer Rechnung -> Claude Haiku liest Haendler,
Datum, Summe und Positionen -> vorausgefuelltes Formular -> Buchung nach Bestaetigung.

- Positionen werden je Kategorie gruppiert und als eigene Buchungen in der
  passenden Sparte gebucht (ein Rewe-Bon mit Lebensmitteln und Duschgel ergibt
  zwei Buchungen: Essen und Gesundheit & Pflege).
- Das Bild wird nur gespeichert, wenn du es willst; die KI gibt dazu eine
  Empfehlung mit Begruendung (Garantie, Werkstatt, Steuer ...).
- Ohne API-Schluessel oder Guthaben ist der Scan ausgegraut, alles andere laeuft weiter.
"""

from __future__ import annotations

import base64
import io
import uuid

import pandas as pd
import streamlit as st

import anmeldung
from finanzen import berechnung as b
from finanzen import daten, sparten

MODELL = "claude-haiku-5-5"
API_URL = "https://api.anthropic.com/v1/messages"
BUCKET = "belege"
MAX_KANTE = 1600  # px; groessere Fotos werden verkleinert (spart Kosten, reicht fuer Bons)
eur = b.eur

KATEGORIE_REGELN = """Kategorien (genau eine je Position):
- Essen: Lebensmittel-Einkauf (Supermarkt, Discounter, Bäcker), Mensa, Kantine, Snack-Automat
- Freizeit: Restaurant, Café, Fast Food (McDonald's, Subway, Burger King IMMER Freizeit), Bar, Kino, Ausflüge, Urlaub, Tabak und Zigaretten (IMMER Freizeit)
- Gesundheit & Pflege: Drogerie, Hygiene, Kosmetik, Medikamente, Haushalts- und Putzmittel
- Kleidung: Kleidung, Schuhe, Unterwäsche
- Bildung: Bücher, Fachbücher, Schreibwaren, Zeitungen, Lernmaterial
- Geschenke: Geschenke, Geschenkpapier, Karten
- Auto: Kraftstoff, Autopflege, Ersatzteile, Öl, Werkstatt
- Abos & Verträge, Mitgliedschaften, Versicherungen, Wohnen: nur wenn eindeutig
Pfand-Rückgabe und Rabatte sind eigene Positionen mit NEGATIVEM Betrag (gleiche Kategorie wie der Artikel)."""

AUFBEWAHREN_REGELN = """Empfehlung zum Aufbewahren des Belegs (aufbewahren.empfehlung):
- JA bei: Elektronik/Geräten oder Artikeln ab ca. 50 € (Garantie, Gewährleistung 2 Jahre), Werkstatt-
  rechnungen und Autoteilen (Nachweis bei Gewährleistung und Autoverkauf), Fachbüchern und Arbeitsmitteln
  (der Nutzer studiert dual – kann als Werbungskosten steuerlich absetzbar sein), Geschenken (Umtausch).
- NEIN bei: normalem Lebensmitteleinkauf, Mensa, Fast Food, Kleinbeträgen ohne Garantiebezug.
Begründung: ein kurzer deutscher Satz, konkret auf diesen Beleg bezogen."""

WERKZEUG = {
    "name": "beleg_erfassen",
    "description": "Erfasst die Daten eines Kassenbons oder einer Rechnung.",
    "input_schema": {
        "type": "object",
        "properties": {
            "haendler": {"type": "string", "description": "Name des Geschäfts, kurz (z. B. 'Rewe', 'Shell')"},
            "datum": {"type": "string", "description": "Kaufdatum im Format YYYY-MM-DD, leer wenn unlesbar"},
            "summe": {"type": "number", "description": "Bezahlter Gesamtbetrag in Euro"},
            "positionen": {"type": "array", "items": {"type": "object", "properties": {
                "text": {"type": "string", "description": "Artikel, gut lesbar ausgeschrieben"},
                "betrag": {"type": "number", "description": "Preis der Zeile in Euro (Menge schon eingerechnet)"},
                "kategorie": {"type": "string", "enum": b.AUSGABE_KATEGORIEN},
            }, "required": ["text", "betrag", "kategorie"]}},
            "tankung": {"type": ["object", "null"], "description": "Nur bei Tankbelegen", "properties": {
                "liter": {"type": "number"}, "preis_pro_liter": {"type": "number"}}},
            "aufbewahren": {"type": "object", "properties": {
                "empfehlung": {"type": "boolean"}, "begruendung": {"type": "string"}},
                "required": ["empfehlung", "begruendung"]},
        },
        "required": ["haendler", "datum", "summe", "positionen", "aufbewahren"],
    },
}


def _secret(name: str):
    try:
        return st.secrets.get(name)
    except Exception:
        return None


def verfuegbar() -> bool:
    """Scan nur fuer freigeschaltete Nutzer mit hinterlegtem API-Schluessel
    (Kollegen sollen kein Guthaben verbrauchen)."""
    return bool(_secret("ANTHROPIC_API_KEY")) and anmeldung.finanzen_freigeschaltet()


def _verkleinern(bild: bytes, mime: str) -> tuple[bytes, str]:
    if mime == "application/pdf":
        return bild, mime
    try:
        from PIL import Image, ImageOps
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(bild))).convert("RGB")
        img.thumbnail((MAX_KANTE, MAX_KANTE))
        aus = io.BytesIO()
        img.save(aus, format="JPEG", quality=85)
        return aus.getvalue(), "image/jpeg"
    except Exception:
        return bild, mime


def auslesen(bild: bytes, mime: str, heute) -> dict:
    """Schickt das Bild an Claude Haiku und liefert das ausgefuellte Werkzeug-Ergebnis."""
    import requests
    bild, mime = _verkleinern(bild, mime)
    daten_b64 = base64.standard_b64encode(bild).decode()
    quelle = {"type": "base64", "media_type": mime, "data": daten_b64}
    teil = {"type": "document", "source": quelle} if mime == "application/pdf" else {"type": "image", "source": quelle}
    antwort = requests.post(API_URL, timeout=60, headers={
        "x-api-key": _secret("ANTHROPIC_API_KEY"), "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }, json={
        "model": MODELL, "max_tokens": 2500,
        "system": ("Du liest deutsche Kassenbons und Rechnungen exakt aus. Erfinde nichts; was unlesbar ist, "
                   f"lässt du weg. Heute ist der {pd.Timestamp(heute):%d.%m.%Y}.\n\n{KATEGORIE_REGELN}\n\n{AUFBEWAHREN_REGELN}"),
        "tools": [WERKZEUG], "tool_choice": {"type": "tool", "name": "beleg_erfassen"},
        "messages": [{"role": "user", "content": [teil, {"type": "text", "text": "Bitte diesen Beleg erfassen."}]}],
    })
    if antwort.status_code != 200:
        try:
            meldung = antwort.json().get("error", {}).get("message", antwort.text)
        except Exception:
            meldung = antwort.text
        if "credit" in meldung.lower() or antwort.status_code == 402:
            meldung = "Kein Guthaben mehr bei Anthropic – bitte aufladen oder manuell buchen."
        raise RuntimeError(meldung)
    for block in antwort.json().get("content", []):
        if block.get("type") == "tool_use":
            return block["input"]
    raise RuntimeError("Die KI hat keine Belegdaten geliefert.")


def ergebnis_normalisieren(roh: dict, heute) -> dict:
    """Robust gegen Luecken: Datum, Positionen, Summe."""
    try:
        datum = pd.Timestamp(roh.get("datum")).normalize() if roh.get("datum") else pd.Timestamp(heute)
    except Exception:
        datum = pd.Timestamp(heute)
    if datum > pd.Timestamp(heute) or datum < pd.Timestamp(heute) - pd.Timedelta(days=400):
        datum = pd.Timestamp(heute)   # offensichtlich falsch gelesen
    pos = pd.DataFrame(roh.get("positionen") or [], columns=["text", "betrag", "kategorie"])
    pos["betrag"] = pd.to_numeric(pos["betrag"], errors="coerce").fillna(0.0).round(2)
    pos["kategorie"] = pos["kategorie"].where(pos["kategorie"].isin(b.AUSGABE_KATEGORIEN), "Essen")
    pos["text"] = pos["text"].fillna("").astype(str).str.slice(0, 200)
    summe = roh.get("summe")
    summe = float(summe) if isinstance(summe, (int, float)) else float(pos["betrag"].sum())
    auf = roh.get("aufbewahren") or {}
    return {"haendler": (roh.get("haendler") or "").strip()[:120], "datum": datum, "summe": round(summe, 2),
            "positionen": pos, "tankung": roh.get("tankung") or None,
            "empfehlung": bool(auf.get("empfehlung")), "begruendung": auf.get("begruendung") or ""}


def gruppen(positionen: pd.DataFrame) -> pd.DataFrame:
    """Summe je Kategorie (eine Buchung pro Kategorie)."""
    g = positionen.groupby("kategorie", sort=False)["betrag"].sum().round(2)
    return g[g.abs() >= 0.005].reset_index()


def standard_topf(d: dict, kategorie: str, konto_id: str) -> str | None:
    """Welcher Topf auf dem bezahlenden Konto passt zur Kategorie?
    1. Topf mit gleichem Namen (Essen, Freizeit, Kleidung …), 2. Topf der Sparte,
    3. erster DailyBudget-Topf (der Betrag zaehlt ueber die Kategorie trotzdem zur richtigen Sparte)."""
    t = d["toepfe"]
    t = t[t["aktiv"] & (t["konto_id"] == konto_id)]
    if t.empty:
        return None
    gleich = t[t["name"] == kategorie]
    if not gleich.empty:
        return gleich["id"].iloc[0]
    sp = sparten.KATEGORIE_SPARTE.get(kategorie)
    passend = t[t["sparte"] == sp]
    if not passend.empty:
        return passend["id"].iloc[0]
    daily = t[t["sparte"] == "daily"]
    return (daily if not daily.empty else t)["id"].iloc[0]


def bild_speichern(bild: bytes, mime: str, beleg_id: str) -> str:
    endung = {"image/png": "png", "image/webp": "webp", "application/pdf": "pdf"}.get(mime, "jpg")
    pfad = f"{st.session_state['auth']['user_id']}/{beleg_id}.{endung}"
    anmeldung.client().storage.from_(BUCKET).upload(pfad, bild, {"content-type": mime, "upsert": "true"})
    return pfad


def bild_link(pfad: str) -> str | None:
    try:
        res = anmeldung.client().storage.from_(BUCKET).create_signed_url(pfad, 600)
        return res.get("signedURL") or res.get("signedUrl")
    except Exception:
        return None


def beleg_anlegen(e: dict, bild: bytes | None, mime: str | None, speichern: bool, notiz: str | None = None) -> str:
    """Beleg-Zeile (und ggf. Bild) speichern, gibt die Beleg-ID zurueck."""
    beleg_id = str(uuid.uuid4())
    pfad = bild_speichern(bild, mime, beleg_id) if (speichern and bild) else None
    daten.einfuegen("belege", {
        "id": beleg_id, "datum": str(e["datum"].date()), "haendler": e["haendler"] or None, "summe": e["summe"],
        "bild_pfad": pfad, "empfehlung": f"{'Aufbewahren' if e['empfehlung'] else 'Nicht nötig'}: {e['begruendung']}",
        "notiz": notiz})
    return beleg_id


def _hochladen(key: str, heute) -> dict | None:
    """Datei-Upload + 'Auslesen'-Knopf. Liefert das (zwischengespeicherte) Ergebnis."""
    s = st.session_state
    datei = st.file_uploader("Foto oder PDF vom Beleg", type=["jpg", "jpeg", "png", "webp", "pdf"],
                             key=f"{key}_datei", help="Auf dem iPhone: „Foto aufnehmen“ wählen.")
    if datei is not None and st.button("🔍 Beleg auslesen", key=f"{key}_lesen", type="primary", width="stretch"):
        bild = datei.getvalue()
        mime = datei.type or "image/jpeg"
        with st.spinner("Claude Haiku liest den Beleg …"):
            try:
                roh = auslesen(bild, mime, heute)
            except Exception as exc:
                st.error(f"Scan fehlgeschlagen: {exc} Du kannst wie gewohnt manuell buchen.")
                return None
        s[f"{key}_ergebnis"] = {**ergebnis_normalisieren(roh, heute), "bild": bild, "mime": mime}
    return s.get(f"{key}_ergebnis")


def aufbewahren_feld(e: dict, key: str) -> bool:
    st.caption(f"🤖 **KI-Empfehlung: {'aufbewahren' if e['empfehlung'] else 'nicht nötig'}** – {e['begruendung']}")
    return st.toggle("Beleg-Bild speichern", value=e["empfehlung"], key=f"{key}_speichern")


def scan_bereich(d: dict, heute, key: str, konto_standard: str | None = None) -> None:
    """Kompletter Ablauf fuer Einkaeufe (DailyBudget, Kleidung, Bildung, Geschenke, Werkstatt)."""
    if not verfuegbar():
        st.caption("📷 Beleg-Scan ist nicht eingerichtet (API-Schlüssel fehlt) – manuell buchen geht wie immer.")
        return
    e = _hochladen(key, heute)
    if not e:
        return
    s = st.session_state
    konten = d["konten"]
    k_opt = list(konten.loc[konten["aktiv"], "id"])
    k_name = dict(zip(konten["id"], konten["name"]))
    t_name = dict(zip(d["toepfe"]["id"], d["toepfe"]["name"]))
    if konto_standard not in k_opt:
        konto_standard = k_opt[0] if k_opt else None

    st.markdown(f"**{e['haendler'] or 'Beleg'}** · {e['datum']:%d.%m.%Y} · {eur(e['summe'])}")
    c1, c2, c3 = st.columns(3)
    haendler = c1.text_input("Händler", value=e["haendler"], key=f"{key}_haendler")
    datum = c2.date_input("Datum", value=e["datum"].date(), format="DD.MM.YYYY", key=f"{key}_bdatum")
    konto = c3.selectbox("Bezahlt von", k_opt, index=k_opt.index(konto_standard) if konto_standard else 0,
                         format_func=k_name.get, key=f"{key}_konto")
    pos = st.data_editor(e["positionen"], key=f"{key}_pos", num_rows="dynamic", hide_index=True, width="stretch",
                         column_config={
                             "text": st.column_config.TextColumn("Artikel"),
                             "betrag": st.column_config.NumberColumn("Betrag (€)", format="%.2f", step=0.01),
                             "kategorie": st.column_config.SelectboxColumn("Kategorie", options=b.AUSGABE_KATEGORIEN),
                         })
    pos = pos.dropna(subset=["betrag"])
    pos["kategorie"] = pos["kategorie"].fillna("Essen")
    pos["text"] = pos["text"].fillna("").replace("", "Position")
    diff = round(float(pos["betrag"].sum()) - e["summe"], 2)
    if abs(diff) >= 0.01:
        st.warning(f"Die Positionen ergeben {eur(float(pos['betrag'].sum()))}, auf dem Beleg stehen {eur(e['summe'])} "
                   f"(Differenz {eur(diff)}). Bitte prüfen – gebucht werden die Positionen.")

    g = gruppen(pos)
    st.markdown("**Wird so gebucht:**")
    t_opt = list(d["toepfe"].loc[d["toepfe"]["aktiv"] & (d["toepfe"]["konto_id"] == konto), "id"])
    q_opt = [None] + [t for t in finanzierungs_quellen(d)]
    plan = []
    for i, r in g.iterrows():
        sp = sparten.KATEGORIE_SPARTE.get(r["kategorie"])
        std = standard_topf(d, r["kategorie"], konto)
        a, bb, cc = st.columns([2, 2, 2])
        a.markdown(f"{sparten.sparte_label(sp)} · **{r['kategorie']}**: {eur(r['betrag'])}")
        topf = bb.selectbox("Topf", t_opt, index=t_opt.index(std) if std in t_opt else 0, format_func=t_name.get,
                            key=f"{key}_topf_{i}", label_visibility="collapsed") if t_opt else None
        ohne_budget = sp in ("kleidung", "bildung", "geschenke") and not _hat_budget(d, topf)
        q_std = next((j for j, q in enumerate(q_opt) if q and t_name.get(q) == "Sparbuch"), 0) if ohne_budget else 0
        quelle = cc.selectbox("Entnommen aus", q_opt, index=q_std, key=f"{key}_quelle_{i}",
                              format_func=lambda t: "– aus dem Topf –" if t is None else f"aus {t_name.get(t)}",
                              label_visibility="collapsed")
        plan.append({"kategorie": r["kategorie"], "betrag": float(r["betrag"]), "topf": topf, "quelle": quelle})
    speichern = aufbewahren_feld(e, key)

    b1, b2 = st.columns(2)
    if b1.button("✅ Buchen", key=f"{key}_buchen", type="primary", width="stretch"):
        if not t_opt:
            st.error("Auf diesem Konto gibt es keinen Topf.")
            return
        e2 = {**e, "haendler": haendler.strip(), "datum": pd.Timestamp(datum), "summe": round(float(pos["betrag"].sum()), 2)}
        try:
            beleg_id = beleg_anlegen(e2, e["bild"], e["mime"], speichern)
            tag = str(pd.Timestamp(datum).date())
            buchung_je_kat = {}
            toepfe = d["toepfe"].set_index("id")
            for p in plan:
                zeilen = []
                if p["quelle"] and p["betrag"] > 0:
                    zeilen += b.umbuchung(tag, toepfe.at[p["quelle"], "konto_id"], p["quelle"], konto, p["topf"],
                                          p["betrag"], f"Finanzierung {p['kategorie']}: {e2['haendler']}")
                zeilen.append({"datum": tag, "konto_id": konto, "topf_id": p["topf"], "betrag": -round(p["betrag"], 2),
                               "typ": "ausgabe", "kategorie": p["kategorie"], "beleg_id": beleg_id,
                               "beschreibung": e2["haendler"] or "Beleg-Scan"})
                gespeichert = daten.konto_buchungen_speichern(zeilen, d["kurse"], d["zinssaetze"], konten)
                buchung_je_kat[p["kategorie"]] = next((z["id"] for z in gespeichert if z.get("typ") == "ausgabe"), None)
            daten.einfuegen("beleg_positionen", [
                {"beleg_id": beleg_id, "text": r["text"], "betrag": round(float(r["betrag"]), 2),
                 "kategorie": r["kategorie"], "buchung_id": buchung_je_kat.get(r["kategorie"])}
                for _, r in pos.iterrows()])
        except Exception as exc:
            st.error(daten.fehlertext(exc))
            return
        for k in [k for k in list(s.keys()) if str(k).startswith(key + "_")]:
            s.pop(k, None)
        daten.nach_schreibzugriff(f"Beleg {e2['haendler']} gebucht: {len(plan)} Buchung(en), {eur(e2['summe'])}"
                                  + (" · Bild gespeichert." if speichern else "."))
    if b2.button("Verwerfen", key=f"{key}_verwerfen", width="stretch"):
        for k in [k for k in list(s.keys()) if str(k).startswith(key + "_")]:
            s.pop(k, None)
        st.rerun()


def finanzierungs_quellen(d: dict) -> list[str]:
    t = sparten.toepfe_der_sparte(d["toepfe"], "holding")
    return list(t[t["notfall_rang"].notna()].sort_values(["notfall_rang", "name"])["id"])


def _hat_budget(d: dict, topf_id) -> bool:
    fix = d["fixkosten"]
    return bool(topf_id) and not fix.empty and bool((fix["aktiv"] & (fix["topf_id"] == topf_id)).any())


# --- FuelBudget: Tankbeleg --------------------------------------------------------------------

def tank_scan_sidebar(heute) -> dict | None:
    """Tankbeleg scannen und das Tankformular vorbelegen (Betrag, Datum, €/Liter, Tankstelle).
    Den Kilometerstand liest die KI nicht – der steht nicht auf dem Beleg."""
    from finanzen import zwei_faktor
    if not verfuegbar() or zwei_faktor._stufe() != "aal2":
        return None
    s = st.session_state
    e = None
    with st.sidebar.expander("📷 Tankbeleg scannen", expanded=bool(s.get("tank_ergebnis"))):
        e = _hochladen("tank", heute)
        if e:
            if not s.get("tank_vorbelegt"):
                s["tank_betrag"] = float(e["summe"])
                s["tank_datum"] = e["datum"].date()
                preis = (e.get("tankung") or {}).get("preis_pro_liter")
                s["tank_preis"] = float(preis) if preis else None
                s["tank_vorbelegt"] = True
            liter = (e.get("tankung") or {}).get("liter")
            st.caption(f"**{e['haendler'] or 'Tankstelle'}** · {eur(e['summe'])}"
                       + (f" · {liter:.2f} l".replace(".", ",") if liter else "")
                       + " – unten übernommen. Kilometerstand bitte selbst eintragen.")
            aufbewahren_feld(e, "tank")
            if st.button("Verwerfen", key="tank_verwerfen", width="stretch"):
                for k in ("tank_ergebnis", "tank_vorbelegt", "tank_speichern", "tank_betrag", "tank_datum", "tank_preis"):
                    s.pop(k, None)
                st.rerun()
    return e


def tank_scan_abschliessen(e: dict, datum, betrag) -> str:
    """Nach dem Speichern der Tankung: Beleg (und ggf. Bild) ablegen, Scan zuruecksetzen."""
    s = st.session_state
    zusatz = ""
    if s.get("tank_speichern"):
        try:
            anmeldung.token_fuer_abfragen_setzen()
            beleg_anlegen({**e, "datum": pd.Timestamp(datum), "summe": round(float(betrag), 2)},
                          e["bild"], e["mime"], True, notiz="Tankbeleg")
            zusatz = " Beleg-Bild gespeichert."
        except Exception as exc:
            zusatz = f" Beleg-Bild konnte nicht gespeichert werden: {daten.fehlertext(exc)}"
    for k in ("tank_ergebnis", "tank_vorbelegt", "tank_speichern", "tank_datum_scan"):
        s.pop(k, None)
    return zusatz
