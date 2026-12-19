"""Chat: Ausgaben per Satz oder Belegfoto buchen – derselbe Bot wie in Telegram."""

import streamlit as st

from finanzen import bot_chat, zwei_faktor

zwei_faktor.sicherstellen()
s = st.session_state
verlauf = s.setdefault("chat_verlauf", [])

st.title("Chat 💬")
st.caption("Schreib einfach, was du ausgegeben hast – z. B. „Rewe 12,40“, „Mensa 3,90 gestern, McDonald's 8“, "
           "„Shell 52 € 113450 km“ oder „Oma 150 € bekommen“. Fehlt etwas, fragt der Bot nach und merkt sich "
           "deine Antwort. Kontostände sieht er nicht.")

# --- Telegram koppeln ------------------------------------------------------------------------
info = bot_chat.info()
gekoppelt = bool(bot_chat.status().get("telegram_chat_id"))
with st.expander("📱 Telegram " + ("– gekoppelt ✅" if gekoppelt else "einrichten"), expanded=not gekoppelt):
    if not info.get("ok"):
        st.warning(info.get("fehler") or "Bot nicht erreichbar. Ist TELEGRAM_BOT_TOKEN in den Supabase-Secrets?")
    else:
        if not info.get("ki"):
            st.warning("ANTHROPIC_API_KEY fehlt noch in den Supabase-Secrets – ohne ihn versteht der Bot nichts.")
        st.markdown(f"Bot: **@{info.get('bot')}**")
        c1, c2 = st.columns(2)
        if c1.button("1️⃣ Webhook einrichten", width="stretch", key="bot_setup",
                     help="Einmalig nötig (und nach einem neuen Token): Telegram schickt Nachrichten dann an dein Tool."):
            r = bot_chat.einrichten()
            (st.success if r.get("ok") else st.error)(r.get("beschreibung") or r.get("fehler") or str(r))
        if c2.button("2️⃣ Kopplungscode erzeugen", width="stretch", key="bot_code"):
            s["bot_code"] = bot_chat.kopplungscode()
        if s.get("bot_code"):
            st.info(f"Schick in Telegram an **@{info.get('bot')}** die Nachricht:\n\n`/start {s['bot_code']}`\n\n"
                    "Der Code gilt 15 Minuten und nur einmal.")
    if gekoppelt:
        st.caption("Neu koppeln (z. B. neues Handy): einfach einen neuen Code erzeugen.")


# --- Verlauf -----------------------------------------------------------------------------------
def antworten_anhaengen(antworten: list[dict]) -> None:
    for a in antworten:
        verlauf.append({"rolle": "assistant", "text": a.get("text", ""), "knoepfe": a.get("knoepfe") or []})


for i, m in enumerate(verlauf):
    with st.chat_message(m["rolle"]):
        st.markdown(m["text"].replace("\n", "  \n"))
        offen = m.get("knoepfe") and not m.get("erledigt")
        if offen:
            for z, zeile in enumerate(m["knoepfe"]):
                spalten = st.columns(len(zeile))
                for sp, k in zip(spalten, zeile):
                    if sp.button(k["text"], key=f"chat_k_{i}_{z}_{k['data']}", width="stretch"):
                        m["erledigt"] = True
                        verlauf.append({"rolle": "user", "text": f"_{k['text']}_"})
                        with st.spinner("…"):
                            antworten_anhaengen(bot_chat.aufrufen(knopf=k["data"]))
                        st.rerun()

eingabe = st.chat_input("z. B. Rewe 12,40", accept_file=True, file_type=["jpg", "jpeg", "png", "webp", "pdf"],
                        key="chat_eingabe")
if eingabe:
    text = getattr(eingabe, "text", None) if not isinstance(eingabe, str) else eingabe
    dateien = list(getattr(eingabe, "files", None) or [])
    for m in verlauf:          # offene Knoepfe aelterer Nachrichten nicht mehr anbieten
        m["erledigt"] = True
    if dateien:
        d = dateien[0]
        verlauf.append({"rolle": "user", "text": f"📎 {d.name}" + (f" – {text}" if text else "")})
        with st.spinner("Beleg wird gelesen …"):
            antworten_anhaengen(bot_chat.aufrufen(text=text, bild=d.getvalue(), mime=d.type))
    elif text:
        verlauf.append({"rolle": "user", "text": text})
        with st.spinner("…"):
            antworten_anhaengen(bot_chat.aufrufen(text=text))
    st.rerun()

if verlauf and st.button("Verlauf leeren", key="chat_leeren"):
    s["chat_verlauf"] = []
    st.rerun()
