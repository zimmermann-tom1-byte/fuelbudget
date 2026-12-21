"""Verbindung zum Finanz-Bot (Supabase Edge Function "finanz-bot").

Der Chat im Tool und der Telegram-Bot nutzen dieselbe Funktion: Text oder
Belegfoto hinein, Buchungen bzw. Rueckfragen mit Knoepfen heraus.
"""

from __future__ import annotations

import base64
import secrets as _secrets

import streamlit as st

import anmeldung
from finanzen import daten

FUNKTION = "finanz-bot"
CODE_ZEICHEN = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # ohne 0/O, 1/I
PIN_LAENGE = 4


def _url() -> str:
    return f"{st.secrets['SUPABASE_URL'].rstrip('/')}/functions/v1/{FUNKTION}"


def _post(body: dict) -> tuple[int, dict]:
    import requests
    session = anmeldung.client().auth.get_session()
    if session is None:
        return 401, {"fehler": "Nicht angemeldet."}
    r = requests.post(_url(), json=body, timeout=90, headers={
        "Authorization": f"Bearer {session.access_token}", "apikey": st.secrets["SUPABASE_KEY"]})
    return r.status_code, r.json()


def ist_pin(text: str | None) -> bool:
    """4-stellige PIN (wird im Verlauf maskiert und nie an die KI geschickt)."""
    return bool(text) and text.strip().isdigit() and len(text.strip()) == PIN_LAENGE


def pin_setzen(pin: str) -> dict:
    """PIN fuer Topf-Abfragen festlegen; gespeichert wird nur ein Hash (in der Edge Function)."""
    try:
        code, d = _post({"pin_setzen": pin})
    except Exception as exc:
        return {"ok": False, "text": f"Bot nicht erreichbar: {exc}"}
    return d if code == 200 else {"ok": False, "text": d.get("fehler") or str(code)}


def pin_status() -> dict:
    try:
        code, d = _post({"pin_status": True})
    except Exception:
        return {}
    return d if code == 200 else {}


def aufrufen(text: str | None = None, bild: bytes | None = None, mime: str | None = None,
             knopf: str | None = None) -> list[dict]:
    """Nachricht oder Knopfdruck an den Bot; liefert die Antworten [{text, knoepfe}]."""
    import requests
    session = anmeldung.client().auth.get_session()
    if session is None:
        return [{"text": "⚠️ Nicht angemeldet."}]
    body: dict = {}
    if knopf:
        body["knopf"] = knopf
    else:
        body["text"] = text
        if bild:
            body["bild_b64"] = base64.b64encode(bild).decode()
            body["mime"] = mime or "image/jpeg"
    try:
        r = requests.post(_url(), json=body, timeout=90, headers={
            "Authorization": f"Bearer {session.access_token}", "apikey": st.secrets["SUPABASE_KEY"]})
        daten_ = r.json()
    except Exception as exc:
        return [{"text": f"⚠️ Bot nicht erreichbar: {exc}"}]
    if r.status_code != 200:
        return [{"text": f"⚠️ {daten_.get('fehler') or daten_.get('message') or r.status_code}"}]
    return daten_.get("antworten") or []


def info() -> dict:
    """Bot-Name und ob die Schluessel hinterlegt sind (ohne Geheimnisse). Pro Sitzung zwischengespeichert."""
    if "_bot_info" not in st.session_state:
        import requests
        try:
            st.session_state["_bot_info"] = requests.get(_url(), timeout=15).json()
        except Exception as exc:
            st.session_state["_bot_info"] = {"ok": False, "fehler": str(exc)}
    return st.session_state["_bot_info"]


def einrichten() -> dict:
    """Webhook bei Telegram registrieren (die Funktion erledigt das selbst mit ihrem Token)."""
    import requests
    st.session_state.pop("_bot_info", None)
    try:
        return requests.get(_url() + "?setup=1", timeout=20).json()
    except Exception as exc:
        return {"ok": False, "fehler": str(exc)}


def kopplungscode() -> str:
    """Einmal-Code (15 Minuten gueltig) zum Koppeln des Telegram-Chats."""
    code = "".join(_secrets.choice(CODE_ZEICHEN) for _ in range(8))
    daten.einfuegen("bot_kopplung", {"code": code})
    return code


def status() -> dict:
    try:
        res = anmeldung.client().table("fin_bot").select("telegram_chat_id,gekoppelt_am").execute()
        return (res.data or [{}])[0]
    except Exception:
        return {}
