// Finanz-Bot: Telegram-Webhook und Chat im Tool (DailyFinance).
//
// Schreibt "Rewe 10", "Mensa 3,90 gestern", "Shell 52 € 113450 km" oder schickt ein Foto vom Bon –
// der Bot bucht. Fehlt Kategorie oder Topf, fragt er per Knopf nach und merkt sich die Antwort.
// "PayPal später zahlen 100 € bezahlt" tilgt anteilig (fragt nach dem Topf), "Neue Verbindlichkeit X 50 €"
// legt eine an, "Wie viel ist im Topf Kraftstoff?" nennt den Stand – aber nur gegen die PIN.
// "Claude: …" (oder alles, was über einfaches Buchen hinausgeht) beantwortet der Claude-Assistent
// (assistent.ts): nach PIN 15 Minuten freigeschaltet, liest Stände, schlägt vor, gebucht wird erst per ✅.
//
// Rechte: Ein-/Ausgaben/Tankungen/Tilgungen eintragen, Verbindlichkeiten anlegen, eigene Bot-Buchungen
// korrigieren oder rueckgaengig machen. Topf-Staende liest er nur, um vor einem Minus zu warnen (ohne
// Betrag) und – nach korrekter PIN, fuer jede Abfrage neu – um sie dir zu nennen. Die Buchungs-KI sieht
// keine Betraege; nur der per PIN freigeschaltete Claude-Assistent liest Staende. Telegram nur fuer die
// gekoppelte Chat-ID, das Tool nur mit gueltiger Anmeldung inkl. zweitem Faktor.
//
// Secrets (Supabase > Edge Functions > Secrets): ANTHROPIC_API_KEY, TELEGRAM_BOT_TOKEN.

import { createClient } from "jsr:@supabase/supabase-js@2";
import { encodeBase64 } from "jsr:@std/encoding@1/base64";
import * as L from "./logik.ts";
import { claude } from "./ki.ts";
import { assistent, vorschlagAusfuehren, vorschlagRueckgaengig } from "./assistent.ts";

declare const EdgeRuntime: { waitUntil(p: Promise<unknown>): void } | undefined;

const SUPABASE_URL = Deno.env.get("SUPABASE_URL")!;
const db = createClient(SUPABASE_URL, Deno.env.get("SUPABASE_SERVICE_ROLE_KEY")!, { auth: { persistSession: false } });
const ANTHROPIC_KEY = Deno.env.get("ANTHROPIC_API_KEY");  // nur fuer die Statusanzeige; Aufrufe in ki.ts
const TG_TOKEN = Deno.env.get("TELEGRAM_BOT_TOKEN");
const FUNKTION_URL = `${SUPABASE_URL}/functions/v1/finanz-bot`;

const CORS = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, content-type, apikey, x-client-info",
};

// ---------------------------------------------------------------------------------- Hilfen

async function sha256(text: string): Promise<string> {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
const webhookSecret = async () => TG_TOKEN ? (await sha256("finanz-bot:" + TG_TOKEN)).slice(0, 48) : null;

function heute(): string {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Berlin" }).format(new Date());
}

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), { status, headers: { ...CORS, "Content-Type": "application/json" } });
}

function fehlertext(e: unknown): string {
  const m = (e as { message?: string })?.message ?? String(e);
  if (m.includes("Startbestand")) return "Das Datum liegt vor dem Startbestand des Kontos.";
  return m.slice(0, 300);
}

// ---------------------------------------------------------------------------------- Kontext

type Kontext = {
  uid: string;
  toepfe: L.Topf[];
  konten: { id: string; name: string; bewertung: string }[];
  regeln: L.Regel[];
  budgets: Set<string>;
  standardKonto: string | null;
  letzte: Record<string, unknown>[];
  verbindlichkeiten: L.Verbindlichkeit[];
  gespraechAktiv: boolean;
};

async function kontextLaden(uid: string): Promise<Kontext> {
  const [t, k, r, f, e, bot, v, vb] = await Promise.all([
    db.from("fin_toepfe").select("id,name,sparte,konto_id,aktiv,notfall_rang").eq("user_id", uid),
    db.from("fin_konten").select("id,name,bewertung").eq("user_id", uid).eq("aktiv", true),
    db.from("fin_haendler_regeln").select("haendler,kategorie,topf_id,art").eq("user_id", uid),
    db.from("fin_fixkosten").select("topf_id").eq("user_id", uid).eq("aktiv", true),
    db.from("fin_einstellungen").select("tank_konto_id").eq("user_id", uid).maybeSingle(),
    db.from("fin_bot").select("letzte,verlauf_am,assistent_bis").eq("user_id", uid).maybeSingle(),
    db.from("fin_verbindlichkeiten").select("id,name,betrag_gesamt,erledigt").eq("user_id", uid),
    db.from("fin_buchungen").select("verbindlichkeit_id,betrag").eq("user_id", uid).not("verbindlichkeit_id", "is", null),
  ]);
  const getilgt = new Map<string, number>();
  (vb.data ?? []).forEach((x: { verbindlichkeit_id: string; betrag: number }) =>
    getilgt.set(x.verbindlichkeit_id, (getilgt.get(x.verbindlichkeit_id) ?? 0) - Number(x.betrag)));
  return {
    uid,
    toepfe: (t.data ?? []) as L.Topf[],
    konten: (k.data ?? []) as Kontext["konten"],
    regeln: (r.data ?? []) as L.Regel[],
    budgets: new Set((f.data ?? []).map((x: { topf_id: string }) => x.topf_id).filter(Boolean)),
    standardKonto: e.data?.tank_konto_id ?? null,
    letzte: (bot.data?.letzte ?? []) as Record<string, unknown>[],
    verbindlichkeiten: (v.data ?? []).map((x: { id: string; name: string; betrag_gesamt: number; erledigt: boolean }) =>
      ({ ...x, betrag_gesamt: Number(x.betrag_gesamt), getilgt: L.rund2(getilgt.get(x.id) ?? 0) })),
    gespraechAktiv: L.freigeschaltet(bot.data?.assistent_bis, new Date()) && !!bot.data?.verlauf_am &&
      Date.now() - new Date(bot.data.verlauf_am).getTime() < 10 * 60000,
  };
}

/** Gebuchter Stand eines Topfs (Summe aller Buchungen, serverseitig gerechnet). */
async function topfSaldo(ctx: Kontext, topfId: string): Promise<number> {
  const { data, error } = await db.rpc("bot_topf_saldo", { p_user: ctx.uid, p_topf: topfId });
  if (error) throw error;
  return Number(data ?? 0);
}

async function minusHinweis(ctx: Kontext, topf: L.Topf, abbuchung: number): Promise<string | null> {
  try {
    return L.minusWarnung(await topfSaldo(ctx, topf.id), abbuchung, topf.name);
  } catch {
    return null; // Warnung ist Komfort – Buchung nie daran scheitern lassen
  }
}

const fondsKonten = (ctx: Kontext) => new Set(ctx.konten.filter((k) => k.bewertung === "anteile").map((k) => k.id));

const kontoName = (ctx: Kontext, id: string) => ctx.konten.find((k) => k.id === id)?.name ?? "?";
const topfLabel = (ctx: Kontext, t: L.Topf) => `${kontoName(ctx, t.konto_id)} › ${t.name}`;

async function letzteMerken(ctx: Kontext, aktion: Record<string, unknown>) {
  ctx.letzte = [aktion, ...ctx.letzte].slice(0, 10);
  await db.from("fin_bot").upsert({ user_id: ctx.uid, letzte: ctx.letzte }, { onConflict: "user_id" });
}

// ---------------------------------------------------------------------------------- KI

const WERKZEUG_TEXT = {
  name: "verarbeiten",
  description: "Wandelt die Nachricht in Buchungen, eine Korrektur oder eine kurze Antwort um.",
  input_schema: {
    type: "object",
    properties: {
      eintraege: {
        type: "array", items: {
          type: "object", properties: {
            art: { type: "string", enum: ["ausgabe", "einnahme", "tankung", "tilgung", "schuld"] },
            haendler: { type: "string", description: "Geschäft bzw. Quelle (bei Einnahmen z. B. 'Oma', 'Lohn'); bei tilgung/schuld der Name der Verbindlichkeit" },
            betrag: { type: "number", description: "Betrag in Euro, immer positiv" },
            datum: { type: "string", description: "YYYY-MM-DD" },
            kategorie: { type: ["string", "null"], description: "Nur wenn eindeutig oder genannt, sonst null" },
            topf: { type: ["string", "null"], description: "Nur wenn der Nutzer einen Topf ausdrücklich nennt" },
            km: { type: ["number", "null"], description: "Kilometerstand bei Tankung" },
            preis_pro_liter: { type: ["number", "null"] },
            notiz: { type: ["string", "null"] },
          }, required: ["art", "haendler", "betrag", "datum"],
        },
      },
      korrektur: {
        type: ["object", "null"],
        description: "Wenn der Nutzer die LETZTE Buchung korrigiert ('war Freizeit') oder einen Artikel des letzten Bons ('L&M war Freizeit')",
        properties: {
          kategorie: { type: ["string", "null"] }, topf: { type: ["string", "null"] },
          artikel: { type: ["string", "null"], description: "Nur wenn ein einzelner Artikel vom Bon gemeint ist" },
        },
      },
      rueckgaengig: { type: "boolean", description: "Nutzer will die letzte Buchung löschen" },
      topf_abfrage: { type: ["string", "null"], description: "Name des Topfs, wenn der Nutzer nach dessen Stand fragt ('Wie viel ist im Kraftstoff-Topf?')" },
      fuer_assistent: { type: "boolean", description: "true, wenn die Nachricht über einfaches Buchen hinausgeht: Fragen, Beratung, Aufteilen von Geld, Umbuchungen/Übertragungen zwischen eigenen Töpfen oder Konten, Abgleich mehrerer Kontostände, Auswertungen" },
      antwort: { type: ["string", "null"], description: "Kurze Antwort, wenn die Nachricht keine Buchung ist" },
    },
    required: ["eintraege", "rueckgaengig"],
  },
};

async function verstehen(text: string, ctx: Kontext) {
  const toepfe = ctx.toepfe.filter((t) => t.aktiv).map((t) => `${t.name} (${t.sparte ?? "-"})`).join(", ");
  const regeln = ctx.regeln.filter((r) => r.art !== "artikel").slice(0, 80)
    .map((r) => `${r.haendler} → ${r.kategorie} (${r.art})`).join("; ");
  const letzte = ctx.letzte.slice(0, 3).map((a) => a.text).join(" | ");
  const system = `Du bist der Buchungs-Assistent eines privaten Finanztools. Heute ist ${heute()} (Europe/Berlin).
Wandle die Nachricht in Buchungen um. Mehrere Ausgaben in einer Nachricht sind mehrere Einträge.
Beträge: "3,90" = 3.90 €. Datum: "gestern", "Freitag" usw. relativ zu heute; ohne Angabe heute.
Tanken (Tankstelle, Liter, km) ist art "tankung". Geld bekommen ist art "einnahme" (Kategorien: ${L.EINNAHME_KATEGORIEN.join(", ")}).
Eine Verbindlichkeit (ganz oder teilweise) abbezahlen ist art "tilgung" (haendler = Name der Verbindlichkeit, z. B. "PayPal später zahlen 100 € bezahlt").
Nur wenn ausdrücklich eine NEUE Verbindlichkeit/Schuld angelegt werden soll: art "schuld" (haendler = Name, betrag = Gesamtbetrag).
Offene Verbindlichkeiten (nur Namen): ${ctx.verbindlichkeiten.filter((v) => L.offen(v) > 0).map((v) => v.name).join(", ") || "keine"}.
Fragt der Nutzer nach dem Stand eines EINZELNEN Topfs, setze topf_abfrage (keine Einträge); die PIN-Abfrage erledigt der Bot.
Übertragungen/Umbuchungen zwischen eigenen Töpfen oder Konten sind KEINE Ausgaben: dann fuer_assistent = true und keine Einträge.
Alles, was über einfaches Buchen von Ausgaben, Einnahmen, Tankungen und Tilgungen hinausgeht (Fragen, Beratung, Aufteilen, Abgleich, Auswertung): fuer_assistent = true, keine Einträge.${ctx.gespraechAktiv ? "\nGerade läuft ein Gespräch mit dem Assistenten: Rückfragen, Antworten oder Folgewünsche dazu („ja“, „mach 50 statt 30“, „und Freizeit?“) ebenfalls fuer_assistent = true." : ""}
${L.KATEGORIE_REGELN}
Gelernte Zuordnungen des Nutzers (haben Vorrang): ${regeln || "noch keine"}.
Töpfe (Name und Sparte): ${toepfe}.
Letzte Buchungen des Bots: ${letzte || "keine"}.
Du selbst siehst keine Kontostände und nennst nie Beträge von Töpfen.`;
  return await claude(system, [{ type: "text", text }], WERKZEUG_TEXT);
}

const WERKZEUG_BELEG = {
  name: "beleg_erfassen",
  description: "Erfasst einen Kassenbon oder eine Rechnung.",
  input_schema: {
    type: "object",
    properties: {
      haendler: { type: "string" }, datum: { type: "string", description: "YYYY-MM-DD" },
      summe: { type: "number" },
      positionen: {
        type: "array", items: {
          type: "object", properties: {
            text: { type: "string" }, betrag: { type: "number", description: "negativ bei Pfand/Rabatt" },
            kategorie: { type: "string", enum: [...L.AUSGABE_KATEGORIEN, "unklar"] },
          }, required: ["text", "betrag", "kategorie"],
        },
      },
      tankung: { type: ["object", "null"], properties: { liter: { type: "number" }, preis_pro_liter: { type: "number" } } },
    },
    required: ["haendler", "datum", "summe", "positionen"],
  },
};

async function belegLesen(bild: Uint8Array, mime: string, ctx: Kontext) {
  const artikel = ctx.regeln.filter((r) => r.art === "artikel").slice(0, 80)
    .map((r) => `${r.haendler} → ${r.kategorie}`).join("; ");
  const quelle = { type: "base64", media_type: mime, data: encodeBase64(bild) };
  const teil = mime === "application/pdf" ? { type: "document", source: quelle } : { type: "image", source: quelle };
  return await claude(
    `Lies deutsche Kassenbons exakt aus. Heute ist ${heute()}.\n${L.KATEGORIE_REGELN}\n${L.BELEG_REGELN}\n` +
      `Gelernte Artikel-Regeln: ${artikel || "keine"}.`,
    [teil, { type: "text", text: "Bitte erfassen." }], WERKZEUG_BELEG);
}

// ---------------------------------------------------------------------------------- Buchen

function sparbuch(ctx: Kontext): L.Topf | undefined {
  const h = ctx.toepfe.filter((t) => t.aktiv && t.sparte === "holding");
  return h.find((t) => t.name === "Sparbuch") ?? h.filter((t) => t.notfall_rang === 1)[0];
}

async function buchen(ctx: Kontext, e: L.Eintrag): Promise<L.Antwort> {
  if (e.art === "tankung") {
    const { data, error } = await db.from("transactions").insert({
      user_id: ctx.uid, date: e.datum, amount: e.betrag, km_stand: e.km ?? null,
      preis_pro_liter: e.preis_pro_liter ?? null, location: e.haendler || null,
    }).select("id").single();
    if (error) throw error;
    const text = `⛽ ${e.haendler || "Tankung"} · ${L.eur(e.betrag)} · ${L.datumDe(e.datum)}` +
      (e.km ? ` · ${e.km.toLocaleString("de-DE")} km` : " · ohne km-Stand");
    await letzteMerken(ctx, { typ: "tank", id: data.id, text });
    return { text: `✅ ${text}`, knoepfe: [[{ text: "↩️ Rückgängig", data: `x|${data.id}` }]] };
  }
  if (e.art === "schuld") return await schuldAnlegen(ctx, e);
  if (e.art === "tilgung") return await tilgen(ctx, e);
  const topf = ctx.toepfe.find((t) => t.id === e.topf_id)!;
  const konto = ctx.konten.find((k) => k.id === topf.konto_id);
  if (konto?.bewertung === "anteile") {
    return { text: `⚠️ ${topf.name} liegt in einem Fonds – solche Buchungen bitte im Tool erfassen.` };
  }
  const gruppe = crypto.randomUUID();
  const zeilen: Record<string, unknown>[] = [];
  let finanziert = false;
  const sb = sparbuch(ctx);
  let warnung: string | null = null;
  if (e.art === "ausgabe" && L.SPARBUCH_SPARTEN.has(topf.sparte ?? "") && !ctx.budgets.has(topf.id) && sb && sb.id !== topf.id) {
    finanziert = true;
    warnung = await minusHinweis(ctx, sb, e.betrag);
    zeilen.push(
      { datum: e.datum, konto_id: sb.konto_id, topf_id: sb.id, betrag: -e.betrag, typ: "umbuchung", gruppe,
        beschreibung: `Finanzierung ${e.kategorie}: ${e.haendler}` },
      { datum: e.datum, konto_id: topf.konto_id, topf_id: topf.id, betrag: e.betrag, typ: "umbuchung", gruppe,
        beschreibung: `Finanzierung ${e.kategorie}: ${e.haendler}` },
    );
  }
  if (e.art === "ausgabe" && !finanziert) warnung = await minusHinweis(ctx, topf, e.betrag);
  zeilen.push({
    datum: e.datum, konto_id: topf.konto_id, topf_id: topf.id, typ: e.art, kategorie: e.kategorie, gruppe,
    betrag: e.art === "ausgabe" ? -e.betrag : e.betrag, beleg_id: e.beleg_id ?? null,
    beschreibung: [e.haendler, e.notiz].filter(Boolean).join(" · ") + " (Bot)",
  });
  const { data, error } = await db.from("fin_buchungen").insert(zeilen.map((z) => ({ ...z, user_id: ctx.uid }))).select("id,typ");
  if (error) throw error;
  if (e.beleg_id) {
    const id = data.find((z: { typ: string }) => z.typ === e.art)?.id;
    let q = db.from("fin_beleg_positionen").update({ buchung_id: id, kategorie: e.kategorie })
      .eq("user_id", ctx.uid).eq("beleg_id", e.beleg_id);
    q = e.artikel ? q.eq("text", e.artikel) : q.eq("kategorie", e.kategorie);
    await q;
  }
  if (e.artikel) {
    // Lernen je Artikel ("L&M Blue" -> Freizeit), nicht je Geschaeft
    await artikelLernen(ctx, e.artikel, e.kategorie!);
  } else if (e.haendler && !e.beleg_id) {
    // Lernen: Haendler -> Kategorie und Topf (bei Bons nicht: dort entscheiden die Artikel)
    await db.from("fin_haendler_regeln").upsert({
      user_id: ctx.uid, haendler: e.haendler.trim().slice(0, 120), kategorie: e.kategorie, topf_id: topf.id,
      art: e.art, geaendert_am: new Date().toISOString(),
    }, { onConflict: "user_id,haendler" });
    ctx.regeln = [{ haendler: e.haendler, kategorie: e.kategorie!, topf_id: topf.id, art: e.art },
      ...ctx.regeln.filter((r) => L.schluessel(r.haendler) !== L.schluessel(e.haendler))];
  }
  const pfeil = e.art === "ausgabe" ? "→" : "←";
  const wer = e.artikel ? `${e.artikel} (${e.haendler})` : e.haendler;
  const text = `${wer} · ${L.eur(e.betrag)} ${pfeil} ${e.kategorie} (${topfLabel(ctx, topf)}) · ${L.datumDe(e.datum)}`;
  await letzteMerken(ctx, { typ: "buchung", gruppe, text, art: e.art, haendler: e.haendler, kategorie: e.kategorie,
    topf_id: topf.id, beleg_id: e.beleg_id ?? null, datum: e.datum });
  return {
    text: `✅ ${text}${finanziert ? "\n💳 aus dem Sparbuch finanziert" : ""}${warnung ? "\n" + warnung : ""}`,
    knoepfe: [[{ text: "↩️ Rückgängig", data: `u|${gruppe}` }]],
  };
}

// ---------------------------------------------------------------------------------- Verbindlichkeiten

async function tilgen(ctx: Kontext, e: L.Eintrag): Promise<L.Antwort> {
  const v = ctx.verbindlichkeiten.find((x) => x.id === e.verbindlichkeit_id);
  const topf = ctx.toepfe.find((t) => t.id === e.topf_id);
  if (!v || !topf) return { text: "⚠️ Verbindlichkeit oder Topf nicht gefunden – bitte im Tool buchen." };
  if (fondsKonten(ctx).has(topf.konto_id)) {
    return { text: `⚠️ ${topf.name} liegt in einem Fonds – solche Tilgungen bitte im Tool erfassen.` };
  }
  const rest = L.offen(v);
  if (e.betrag > rest + 0.005) {
    return { text: `⚠️ ${L.eur(e.betrag)} ist mehr, als bei „${v.name}“ noch offen ist (${L.eur(rest)}). Nicht gebucht.` };
  }
  // Kleidung/Bildung/Geschenke haben kein eigenes Geld: wie bei Ausgaben aus dem Sparbuch finanzieren
  const sb = sparbuch(ctx);
  const finanziert = L.SPARBUCH_SPARTEN.has(topf.sparte ?? "") && !ctx.budgets.has(topf.id) && !!sb && sb.id !== topf.id;
  const warnung = await minusHinweis(ctx, finanziert ? sb! : topf, e.betrag);
  const gruppe = crypto.randomUUID();
  const zeilen: Record<string, unknown>[] = [];
  if (finanziert) {
    const txt = `Finanzierung ${topf.name}: Tilgung ${v.name}`;
    zeilen.push(
      { konto_id: sb!.konto_id, topf_id: sb!.id, betrag: -e.betrag, typ: "umbuchung", beschreibung: txt },
      { konto_id: topf.konto_id, topf_id: topf.id, betrag: e.betrag, typ: "umbuchung", beschreibung: txt },
    );
  }
  zeilen.push({
    konto_id: topf.konto_id, topf_id: topf.id, betrag: -e.betrag, typ: "ausgabe",
    kategorie: "Verbindlichkeiten", verbindlichkeit_id: v.id,
    beschreibung: [`Tilgung ${v.name}`, e.notiz].filter(Boolean).join(" · ") + " (Bot)",
  });
  const { error } = await db.from("fin_buchungen").insert(zeilen.map((z) => ({ ...z, user_id: ctx.uid, datum: e.datum, gruppe })));
  if (error) throw error;
  const neuRest = L.rund2(rest - e.betrag);
  v.getilgt = L.rund2(v.getilgt + e.betrag);
  const erledigt = neuRest <= 0.005;
  if (erledigt) await db.from("fin_verbindlichkeiten").update({ erledigt: true }).eq("id", v.id).eq("user_id", ctx.uid);
  const text = `Tilgung ${v.name} · ${L.eur(e.betrag)} aus ${topfLabel(ctx, topf)} · ${L.datumDe(e.datum)}`;
  await letzteMerken(ctx, { typ: "buchung", gruppe, text, art: "ausgabe", haendler: v.name, kategorie: "Verbindlichkeiten",
    topf_id: topf.id, datum: e.datum, verbindlichkeit_erledigt: erledigt ? v.id : null });
  return {
    text: `✅ ${text}${finanziert ? "\n💳 aus dem Sparbuch finanziert" : ""}\n${erledigt ? "🎉 Damit vollständig getilgt." : `Rest: ${L.eur(neuRest)}`}${warnung ? "\n" + warnung : ""}`,
    knoepfe: [[{ text: "↩️ Rückgängig", data: `u|${gruppe}` }]],
  };
}

async function schuldAnlegen(ctx: Kontext, e: L.Eintrag): Promise<L.Antwort> {
  const name = (e.haendler || "").trim().slice(0, 120);
  if (!name) return { text: "⚠️ Wie soll die Verbindlichkeit heißen? Beispiel: „Neue Verbindlichkeit Zahnarztrechnung 120 €“." };
  const { data, error } = await db.from("fin_verbindlichkeiten").insert({
    user_id: ctx.uid, name, betrag_gesamt: e.betrag, erledigt: false, notiz: e.notiz ? `${e.notiz} (Bot)` : "Bot",
  }).select("id").single();
  if (error) throw error;
  ctx.verbindlichkeiten.push({ id: data.id, name, betrag_gesamt: e.betrag, getilgt: 0, erledigt: false });
  const text = `Neue Verbindlichkeit ${name} · ${L.eur(e.betrag)}`;
  await letzteMerken(ctx, { typ: "schuld", id: data.id, text });
  return { text: `✅ ${text}`, knoepfe: [[{ text: "↩️ Rückgängig", data: `s|${data.id}` }]] };
}

// ---------------------------------------------------------------------------------- PIN & Topf-Abfrage

async function pinHash(pin: string, saltHex: string): Promise<string> {
  const salt = new Uint8Array(saltHex.match(/../g)!.map((h) => parseInt(h, 16)));
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(pin), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: 210000 }, key, 256);
  return [...new Uint8Array(bits)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function pinSetzen(uid: string, pin: string): Promise<{ ok: boolean; text: string }> {
  if (!L.istPin(pin)) return { ok: false, text: `Die PIN muss aus genau ${L.PIN_LAENGE} Ziffern bestehen.` };
  const salt = [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
  const { error } = await db.from("fin_bot").upsert({
    user_id: uid, pin_salt: salt, pin_hash: await pinHash(pin.trim(), salt), pin_fehler: 0, pin_gesperrt_bis: null,
  }, { onConflict: "user_id" });
  if (error) return { ok: false, text: fehlertext(error) };
  return { ok: true, text: "PIN gespeichert." };
}

async function pinStatus(uid: string) {
  const { data } = await db.from("fin_bot").select("pin_hash,pin_gesperrt_bis").eq("user_id", uid).maybeSingle();
  return { gesetzt: !!data?.pin_hash, gesperrt_bis: data?.pin_gesperrt_bis ?? null };
}

async function offenePinAbfrage(uid: string) {
  const { data } = await db.from("fin_bot_offen").select("id,eintrag").eq("user_id", uid);
  return (data ?? []).find((o: { eintrag: Record<string, unknown> }) => o.eintrag?._pin) as
    { id: string; eintrag: { _pin: true; topf_id?: string; agent_text?: string } } | undefined;
}

const uhrzeit = (iso: string) =>
  new Intl.DateTimeFormat("de-DE", { timeZone: "Europe/Berlin", hour: "2-digit", minute: "2-digit" }).format(new Date(iso));

async function topfAbfragen(ctx: Kontext, name: string): Promise<L.Antwort> {
  const topf = L.topfNachName(ctx.toepfe, name);
  if (!topf) return { text: `Einen Topf „${name}“ finde ich nicht.` };
  const st = await pinStatus(ctx.uid);
  if (!st.gesetzt) return { text: "🔐 Lege zuerst im Tool unter 💬 Chat eine PIN fest – ohne PIN nenne ich keine Stände." };
  if (st.gesperrt_bis && new Date(st.gesperrt_bis) > new Date()) {
    return { text: `🔒 Zu viele falsche PINs – Abfragen sind bis ${uhrzeit(st.gesperrt_bis)} Uhr gesperrt.` };
  }
  // pro Abfrage neu: alte offene PIN-Abfragen verwerfen
  await db.from("fin_bot_offen").delete().eq("user_id", ctx.uid).filter("eintrag->>_pin", "eq", "true");
  await db.from("fin_bot_offen").insert({ user_id: ctx.uid, eintrag: { _pin: true, topf_id: topf.id } });
  return { text: `🔐 Bitte PIN eingeben für den Stand von ${topfLabel(ctx, topf)}.` };
}

async function assistentStarten(uid: string, text: string): Promise<L.Antwort[]> {
  const { data: b } = await db.from("fin_bot").select("assistent_bis,pin_hash,pin_gesperrt_bis").eq("user_id", uid).maybeSingle();
  if (L.freigeschaltet(b?.assistent_bis, new Date())) return await assistent(db, uid, text);
  if (!b?.pin_hash) return [{ text: "🔐 Das übernimmt Claude – dafür im Tool unter 💬 Chat zuerst eine PIN festlegen." }];
  if (b.pin_gesperrt_bis && new Date(b.pin_gesperrt_bis) > new Date()) {
    return [{ text: `🔒 Zu viele falsche PINs – gesperrt bis ${uhrzeit(b.pin_gesperrt_bis)} Uhr.` }];
  }
  await db.from("fin_bot_offen").delete().eq("user_id", uid).filter("eintrag->>_pin", "eq", "true");
  await db.from("fin_bot_offen").insert({ user_id: uid, eintrag: { _pin: true, agent_text: text } });
  return [{ text: `🤖 Das übernimmt Claude. 🔐 Bitte PIN eingeben – schaltet ihn für ${L.ASSISTENT_MINUTEN} Minuten frei.` }];
}

async function pinPruefen(uid: string, pin: string,
  offen: { id: string; eintrag: { topf_id?: string; agent_text?: string } }): Promise<L.Antwort[]> {
  const { data: b } = await db.from("fin_bot").select("pin_hash,pin_salt,pin_fehler,pin_gesperrt_bis").eq("user_id", uid).maybeSingle();
  if (!b?.pin_hash) return [{ text: "🔐 Es ist keine PIN festgelegt." }];
  if (b.pin_gesperrt_bis && new Date(b.pin_gesperrt_bis) > new Date()) {
    await db.from("fin_bot_offen").delete().eq("id", offen.id);
    return [{ text: `🔒 Gesperrt bis ${uhrzeit(b.pin_gesperrt_bis)} Uhr.` }];
  }
  if (await pinHash(pin.trim(), b.pin_salt) !== b.pin_hash) {
    const f = L.pinFehlversuch(Number(b.pin_fehler ?? 0), new Date());
    await db.from("fin_bot").update({ pin_fehler: f.fehler, pin_gesperrt_bis: f.gesperrt_bis }).eq("user_id", uid);
    if (f.gesperrt_bis) {
      await db.from("fin_bot_offen").delete().eq("id", offen.id);
      return [{ text: `❌ Falsche PIN. Abfragen sind jetzt ${L.PIN_SPERRE_MIN} Minuten gesperrt.` }];
    }
    return [{ text: `❌ Falsche PIN – noch ${L.PIN_MAX_FEHLER - f.fehler} Versuch(e).` }];
  }
  await db.from("fin_bot").update({ pin_fehler: 0, pin_gesperrt_bis: null }).eq("user_id", uid);
  await db.from("fin_bot_offen").delete().eq("id", offen.id);
  if (offen.eintrag.agent_text) {
    const bis = new Date(Date.now() + L.ASSISTENT_MINUTEN * 60000).toISOString();
    await db.from("fin_bot").update({ assistent_bis: bis }).eq("user_id", uid);
    return [{ text: `🔓 Claude ist bis ${uhrzeit(bis)} Uhr freigeschaltet.` }, ...await assistent(db, uid, offen.eintrag.agent_text)];
  }
  const ctx = await kontextLaden(uid);
  const topf = ctx.toepfe.find((t) => t.id === offen.eintrag.topf_id);
  if (!topf) return [{ text: "Den Topf gibt es nicht mehr." }];
  const saldo = await topfSaldo(ctx, topf.id);
  const fonds = fondsKonten(ctx).has(topf.konto_id) ? " (Buchwert, ohne aktuellen Kurs)" : "";
  return [{ text: `💰 ${topfLabel(ctx, topf)}: ${L.eur(saldo)}${fonds}` }];
}

// ---------------------------------------------------------------------------------- Rueckfragen

async function weiter(ctx: Kontext, e: L.Eintrag, offenId?: string): Promise<L.Antwort> {
  const was = L.fehlt(e);
  if (!was) {
    if (offenId) await db.from("fin_bot_offen").delete().eq("id", offenId).eq("user_id", ctx.uid);
    try {
      return await buchen(ctx, e);
    } catch (err) {
      return { text: `⚠️ ${e.haendler} ${L.eur(e.betrag)} nicht gebucht: ${fehlertext(err)}` };
    }
  }
  let optionen: string[];
  let frage: string;
  if (was === "verbindlichkeit") {
    const treffer = L.verbindlichkeitFinden(ctx.verbindlichkeiten, e.haendler);
    if (!treffer.length) return { text: "Es gibt keine offene Verbindlichkeit, die ich tilgen könnte." };
    if (treffer.length === 1) return await weiter(ctx, { ...e, verbindlichkeit_id: treffer[0].id }, offenId);
    optionen = treffer.map((v) => v.id);
    frage = `❓ Tilgung ${L.eur(e.betrag)} – welche Verbindlichkeit?`;
  } else if (e.art === "tilgung") {
    const v = ctx.verbindlichkeiten.find((x) => x.id === e.verbindlichkeit_id)!;
    const k = L.tilgungsToepfe(ctx.toepfe, fondsKonten(ctx));
    if (!k.length) return { text: "⚠️ Kein Topf gefunden – bitte im Tool buchen." };
    optionen = k.map((t) => t.id);
    frage = `❓ Tilgung ${v.name} · ${L.eur(e.betrag)} – aus welchem Topf? (noch offen: ${L.eur(L.offen(v))})`;
  } else if (was === "kategorie") {
    optionen = e.art === "einnahme" ? L.EINNAHME_KATEGORIEN
      : ["Essen", "Freizeit", "Gesundheit & Pflege", "Kleidung", "Bildung", "Geschenke", "Auto", "Abos & Verträge"];
    frage = e.artikel
      ? `❓ ${e.artikel} (${e.haendler}) · ${L.eur(e.betrag)} – welche Kategorie? Ich merke es mir für künftige Bons.`
      : `❓ ${e.haendler} · ${L.eur(e.betrag)} – welche Kategorie?`;
  } else {
    const k = L.kandidaten(ctx.toepfe, e.art, e.kategorie ?? null, ctx.standardKonto);
    if (!k.length) return { text: `⚠️ Kein passender Topf für ${e.kategorie} gefunden – bitte im Tool buchen.` };
    optionen = k.map((t) => t.id);
    frage = `❓ ${e.artikel ? `${e.artikel} (${e.haendler})` : e.haendler} · ${L.eur(e.betrag)} · ${e.kategorie} – aus welchem Topf?`;
  }
  const eintrag = { ...e, _optionen: optionen, _was: was };
  let id = offenId;
  if (id) {
    await db.from("fin_bot_offen").update({ eintrag }).eq("id", id).eq("user_id", ctx.uid);
  } else {
    const { data, error } = await db.from("fin_bot_offen").insert({ user_id: ctx.uid, eintrag }).select("id").single();
    if (error) throw error;
    id = data.id;
  }
  const knoepfe = optionen.map((o, i) => ({
    text: was === "topf" ? ctx.toepfe.find((t) => t.id === o)?.name ?? "?"
      : was === "verbindlichkeit" ? ctx.verbindlichkeiten.find((v) => v.id === o)?.name ?? "?" : o,
    data: `${was === "topf" ? "t" : was === "verbindlichkeit" ? "v" : "k"}|${id}|${i}`,
  }));
  const proZeile = optionen.length > 8 ? 3 : 2;
  return { text: frage, knoepfe: [...L.knoepfeInZeilen(knoepfe, proZeile), [{ text: "✖ Verwerfen", data: `a|${id}` }]] };
}

async function rueckgaengig(ctx: Kontext, aktion: Record<string, unknown> | undefined): Promise<L.Antwort> {
  if (!aktion) return { text: "Es gibt keine Bot-Buchung, die ich rückgängig machen könnte." };
  if (aktion.typ === "tank") {
    await db.from("transactions").delete().eq("id", aktion.id as string).eq("user_id", ctx.uid);
  } else if (aktion.typ === "vorschlag") {
    await vorschlagRueckgaengig(db, ctx.uid, aktion as Parameters<typeof vorschlagRueckgaengig>[2]);
  } else if (aktion.typ === "schuld") {
    const { count } = await db.from("fin_buchungen").select("id", { count: "exact", head: true })
      .eq("user_id", ctx.uid).eq("verbindlichkeit_id", aktion.id as string);
    if (count) return { text: "⚠️ Auf diese Verbindlichkeit wurde schon getilgt – bitte im Tool löschen." };
    await db.from("fin_verbindlichkeiten").delete().eq("id", aktion.id as string).eq("user_id", ctx.uid);
  } else {
    await db.from("fin_buchungen").delete().eq("gruppe", aktion.gruppe as string).eq("user_id", ctx.uid);
    if (aktion.verbindlichkeit_erledigt) {
      await db.from("fin_verbindlichkeiten").update({ erledigt: false })
        .eq("id", aktion.verbindlichkeit_erledigt as string).eq("user_id", ctx.uid);
    }
  }
  ctx.letzte = ctx.letzte.filter((a) => a !== aktion);
  await db.from("fin_bot").upsert({ user_id: ctx.uid, letzte: ctx.letzte }, { onConflict: "user_id" });
  return { text: `🗑️ Gelöscht: ${aktion.text}` };
}

async function artikelLernen(ctx: Kontext, artikel: string, kategorie: string) {
  await db.from("fin_haendler_regeln").upsert({
    user_id: ctx.uid, haendler: artikel.trim().slice(0, 120), kategorie, topf_id: null, art: "artikel",
    geaendert_am: new Date().toISOString(),
  }, { onConflict: "user_id,haendler" });
  ctx.regeln = [{ haendler: artikel, kategorie, topf_id: null, art: "artikel" },
    ...ctx.regeln.filter((r) => L.schluessel(r.haendler) !== L.schluessel(artikel))];
}

/** "L&M war Freizeit": Artikel des letzten Bons in eine andere Kategorie verschieben und merken. */
async function artikelKorrigieren(ctx: Kontext, artikel: string, kategorie: string): Promise<L.Antwort> {
  const a = ctx.letzte.find((x) => x.typ === "buchung" && x.beleg_id);
  if (!a) return { text: "Ich finde keinen gescannten Bon, in dem ich den Artikel ändern könnte." };
  const { data: pos } = await db.from("fin_beleg_positionen").select("id,text,betrag,buchung_id,kategorie")
    .eq("user_id", ctx.uid).eq("beleg_id", a.beleg_id as string).ilike("text", `%${artikel.trim()}%`);
  const treffer = (pos ?? []).filter((p: { kategorie: string }) => p.kategorie !== kategorie);
  if (!treffer.length) return { text: `Im letzten Bon finde ich „${artikel}“ nicht (oder er ist schon ${kategorie}).` };
  const summe = Math.round(treffer.reduce((s: number, p: { betrag: number }) => s + Number(p.betrag), 0) * 100) / 100;
  // Betrag aus den bisherigen Buchungen herausnehmen
  const jeBuchung = new Map<string, number>();
  treffer.forEach((p: { buchung_id: string | null; betrag: number }) => {
    if (p.buchung_id) jeBuchung.set(p.buchung_id, (jeBuchung.get(p.buchung_id) ?? 0) + Number(p.betrag));
  });
  for (const [id, teil] of jeBuchung) {
    const { data: b } = await db.from("fin_buchungen").select("betrag").eq("id", id).eq("user_id", ctx.uid).maybeSingle();
    if (!b) continue;
    const neu = Math.round((Number(b.betrag) + teil) * 100) / 100;
    if (Math.abs(neu) < 0.005) await db.from("fin_buchungen").delete().eq("id", id).eq("user_id", ctx.uid);
    else await db.from("fin_buchungen").update({ betrag: neu }).eq("id", id).eq("user_id", ctx.uid);
  }
  const text = treffer[0].text as string;
  await artikelLernen(ctx, text, kategorie);
  const e = L.aufloesen({
    art: "ausgabe", haendler: String(a.haendler), betrag: summe, datum: String(a.datum ?? heute()),
    kategorie, beleg_id: a.beleg_id as string, artikel: text,
  }, ctx.toepfe, ctx.regeln);
  const weiterAntwort = await weiter(ctx, e);
  return { ...weiterAntwort, text: `✏️ ${text} → ${kategorie} verschoben und gemerkt.\n${weiterAntwort.text}` };
}

async function korrigieren(ctx: Kontext, k: { kategorie?: string | null; topf?: string | null; artikel?: string | null }): Promise<L.Antwort> {
  if (k.artikel && k.kategorie && L.AUSGABE_KATEGORIEN.includes(k.kategorie)) {
    return await artikelKorrigieren(ctx, k.artikel, k.kategorie);
  }
  const a = ctx.letzte.find((x) => x.typ === "buchung");
  if (!a) return { text: "Es gibt keine Bot-Buchung, die ich korrigieren könnte." };
  if (a.kategorie === "Verbindlichkeiten") return { text: "Tilgungen korrigierst du mit „rückgängig“ und neu buchen." };
  const alterTopf = ctx.toepfe.find((t) => t.id === a.topf_id)!;
  const kategorie = k.kategorie && L.AUSGABE_KATEGORIEN.concat(L.EINNAHME_KATEGORIEN).includes(k.kategorie)
    ? k.kategorie : (a.kategorie as string);
  const topf = L.topfNachName(ctx.toepfe, k.topf) ??
    ctx.toepfe.find((t) => t.aktiv && t.konto_id === alterTopf.konto_id && t.name === kategorie) ?? alterTopf;
  if (topf.konto_id !== alterTopf.konto_id) {
    return { text: `⚠️ ${topf.name} liegt auf einem anderen Konto. Bitte „rückgängig“ schreiben und neu buchen.` };
  }
  await db.from("fin_buchungen").update({ kategorie, topf_id: topf.id })
    .eq("gruppe", a.gruppe as string).eq("user_id", ctx.uid).eq("typ", a.art as string);
  await db.from("fin_haendler_regeln").upsert({
    user_id: ctx.uid, haendler: String(a.haendler).slice(0, 120), kategorie, topf_id: topf.id, art: a.art,
    geaendert_am: new Date().toISOString(),
  }, { onConflict: "user_id,haendler" });
  a.kategorie = kategorie; a.topf_id = topf.id;
  a.text = String(a.text).replace(/(→|←) .*? \(.*?\)/, `$1 ${kategorie} (${topfLabel(ctx, topf)})`);
  await db.from("fin_bot").upsert({ user_id: ctx.uid, letzte: ctx.letzte }, { onConflict: "user_id" });
  return { text: `✏️ Korrigiert und gemerkt: ${a.haendler} → ${kategorie} (${topf.name})` };
}

// ---------------------------------------------------------------------------------- Nachrichten

async function nachricht(uid: string, text: string | null, bild?: { daten: Uint8Array; mime: string }): Promise<L.Antwort[]> {
  // PIN-Antwort auf eine offene Topf-Abfrage (geht nie an die KI)
  const pinOffen = await offenePinAbfrage(uid);
  if (pinOffen && !bild) {
    if (L.istPin(text)) return await pinPruefen(uid, text!, pinOffen);
    await db.from("fin_bot_offen").delete().eq("id", pinOffen.id); // andere Nachricht: Abfrage verfaellt
  } else if (!bild && L.istPin(text)) {
    return [{ text: "Für welchen Topf? Frag z. B. „Wie viel ist im Topf Kraftstoff?“ – dann frage ich nach der PIN." }];
  }
  const frage = bild ? null : L.claudeAnsprache(text);
  if (frage !== null) return await assistentStarten(uid, frage || "Hallo");
  const ctx = await kontextLaden(uid);
  const antworten: L.Antwort[] = [];
  let eintraege: L.Eintrag[] = [];
  if (bild) {
    const b = await belegLesen(bild.daten, bild.mime, ctx);
    const datum = L.datumPruefen(b.datum, heute());
    const { data: beleg } = await db.from("fin_belege").insert({
      user_id: uid, datum, haendler: (b.haendler || "").slice(0, 120) || null, summe: b.summe,
      notiz: "Bot", empfehlung: null,
    }).select("id").single();
    if (beleg) {
      await db.from("fin_beleg_positionen").insert((b.positionen ?? []).filter((p: { text: string }) => p.text)
        .map((p: { text: string; betrag: number; kategorie: string }) => ({
          user_id: uid, beleg_id: beleg.id, text: p.text.slice(0, 200), betrag: p.betrag, kategorie: p.kategorie,
        })));
    }
    if (b.tankung?.liter) {
      eintraege = [{ art: "tankung", haendler: b.haendler, betrag: b.summe, datum, preis_pro_liter: b.tankung.preis_pro_liter }];
      antworten.push({ text: "ℹ️ Tankbeleg erkannt – den Kilometerstand trägst du bitte in FuelBudget nach (oder schreib ihn mir gleich mit)." });
    } else {
      const auf = L.belegAufteilen(b.positionen ?? [], ctx.regeln);
      if (beleg) {
        // gelernte Artikel-Regeln auch in den gespeicherten Positionen nachziehen
        for (const r of ctx.regeln.filter((x) => x.art === "artikel")) {
          await db.from("fin_beleg_positionen").update({ kategorie: r.kategorie })
            .eq("user_id", uid).eq("beleg_id", beleg.id).ilike("text", r.haendler);
        }
      }
      eintraege = [
        ...auf.gruppen.map((g) => ({
          art: "ausgabe" as const, haendler: b.haendler, betrag: g.betrag, datum, kategorie: g.kategorie, beleg_id: beleg?.id ?? null,
        })),
        ...auf.unklar.map((u) => ({
          art: "ausgabe" as const, haendler: b.haendler, betrag: u.betrag, datum, kategorie: null, beleg_id: beleg?.id ?? null,
          artikel: u.text,
        })),
      ];
      antworten.push({
        text: `🧾 ${b.haendler} · ${L.eur(b.summe)} · ${(b.positionen ?? []).length} Positionen\n${L.aufteilungText(auf)}\n` +
          "Falsch einsortiert? Schreib z. B. „Zigaretten waren Freizeit“.",
      });
    }
  } else if (text) {
    const r = await verstehen(text, ctx);
    if (r.fuer_assistent && !r.rueckgaengig) return await assistentStarten(uid, text);
    if (r.rueckgaengig) antworten.push(await rueckgaengig(ctx, ctx.letzte[0]));
    if (r.korrektur && (r.korrektur.kategorie || r.korrektur.topf)) antworten.push(await korrigieren(ctx, r.korrektur));
    eintraege = r.eintraege ?? [];
    if (r.topf_abfrage) antworten.push(await topfAbfragen(ctx, String(r.topf_abfrage)));
    if (!eintraege.length && !antworten.length) {
      antworten.push({ text: r.antwort || "Das habe ich nicht als Buchung verstanden. Beispiel: „Rewe 12,40“ oder „Mensa 3,90 gestern“." });
    }
  }
  for (const roh of eintraege) {
    const betrag = Math.round(Math.abs(Number(roh.betrag)) * 100) / 100;
    if (!betrag) continue;
    const e = L.aufloesen({ ...roh, betrag, datum: L.datumPruefen(roh.datum, heute()), haendler: (roh.haendler || "").trim() },
      ctx.toepfe, ctx.regeln);
    antworten.push(await weiter(ctx, e));
  }
  return antworten;
}

async function knopf(uid: string, data: string): Promise<L.Antwort[]> {
  const [art, id, idx] = data.split("|");
  const ctx = await kontextLaden(uid);
  if (art === "u") return [await rueckgaengig(ctx, ctx.letzte.find((a) => a.gruppe === id) ?? undefined)];
  if (art === "x" || art === "s" || art === "y") return [await rueckgaengig(ctx, ctx.letzte.find((a) => a.id === id) ?? undefined)];
  const { data: offen } = await db.from("fin_bot_offen").select("id,eintrag").eq("id", id).eq("user_id", uid).maybeSingle();
  if (!offen) return [{ text: "Diese Rückfrage ist schon erledigt." }];
  if (art === "a") {
    await db.from("fin_bot_offen").delete().eq("id", id).eq("user_id", uid);
    return [{ text: "✖ Verworfen." }];
  }
  if (art === "p" && offen.eintrag?._vorschlag) {
    await db.from("fin_bot_offen").delete().eq("id", id).eq("user_id", uid);
    try {
      const r = await vorschlagAusfuehren(db, uid, offen.eintrag._vorschlag);
      const aid = crypto.randomUUID();
      const text = (offen.eintrag._text as string[]).join("\n");
      await letzteMerken(ctx, { typ: "vorschlag", id: aid, text: `Vorschlag von Claude:\n${text}`, ...r });
      return [{ text: L.kuerzen(`✅ Gebucht:\n${text}`), knoepfe: [[{ text: "↩️ Rückgängig", data: `y|${aid}` }]] }];
    } catch (err) {
      return [{ text: `⚠️ Nicht gebucht: ${fehlertext(err)}` }];
    }
  }
  const e = offen.eintrag as L.Eintrag & { _optionen: string[] };
  const wahl = e._optionen[Number(idx)];
  let neu: L.Eintrag = { ...e };
  if (art === "k") {
    if (e.artikel && L.AUSGABE_KATEGORIEN.includes(wahl)) await artikelLernen(ctx, e.artikel, wahl);
    neu = L.aufloesen({ ...neu, kategorie: wahl }, ctx.toepfe, ctx.regeln);
  }
  if (art === "t") neu.topf_id = wahl;
  if (art === "v") neu.verbindlichkeit_id = wahl;
  return [await weiter(ctx, neu, id)];
}

// ---------------------------------------------------------------------------------- Telegram

async function tg(methode: string, body: Record<string, unknown>) {
  const r = await fetch(`https://api.telegram.org/bot${TG_TOKEN}/${methode}`, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
  });
  return await r.json();
}

async function senden(chatId: number, a: L.Antwort) {
  await tg("sendMessage", {
    chat_id: chatId, text: a.text,
    ...(a.knoepfe ? { reply_markup: { inline_keyboard: a.knoepfe.map((z) => z.map((k) => ({ text: k.text, callback_data: k.data }))) } } : {}),
  });
}

async function telegramDatei(fileId: string): Promise<Uint8Array> {
  const info = await tg("getFile", { file_id: fileId });
  const r = await fetch(`https://api.telegram.org/file/bot${TG_TOKEN}/${info.result.file_path}`);
  return new Uint8Array(await r.arrayBuffer());
}

async function telegramUpdate(u: Record<string, any>) {
  const cb = u.callback_query;
  const msg = u.message ?? cb?.message;
  const chatId: number | undefined = msg?.chat?.id;
  if (!chatId) return;
  const text: string = u.message?.text ?? u.message?.caption ?? "";

  // Kopplung: /start CODE (Code wird im Tool unter "Chat" erzeugt)
  if (text.startsWith("/start")) {
    const code = text.split(/\s+/)[1]?.trim().toUpperCase();
    if (!code) return senden(chatId, { text: "👋 Zum Koppeln im Tool unter 💬 Chat einen Code erzeugen und hier /start CODE senden." });
    const { data: k } = await db.from("fin_bot_kopplung").select("user_id,gueltig_bis").eq("code", code).maybeSingle();
    if (!k || new Date(k.gueltig_bis) < new Date()) return senden(chatId, { text: "❌ Code ungültig oder abgelaufen." });
    await db.from("fin_bot").update({ telegram_chat_id: null }).eq("telegram_chat_id", chatId);
    await db.from("fin_bot").upsert({ user_id: k.user_id, telegram_chat_id: chatId, gekoppelt_am: new Date().toISOString() },
      { onConflict: "user_id" });
    await db.from("fin_bot_kopplung").delete().eq("code", code);
    return senden(chatId, { text: "✅ Gekoppelt! Schreib z. B. „Rewe 12,40“, „Mensa 3,90 gestern“, „Shell 52 € 113450 km“ oder schick ein Foto vom Bon." });
  }

  const { data: bot } = await db.from("fin_bot").select("user_id").eq("telegram_chat_id", chatId).maybeSingle();
  if (!bot) return senden(chatId, { text: "🔒 Dieser Bot ist privat. Koppeln: im Tool unter 💬 Chat einen Code erzeugen und /start CODE senden." });

  let antworten: L.Antwort[];
  try {
    if (cb) {
      await tg("answerCallbackQuery", { callback_query_id: cb.id });
      await tg("editMessageReplyMarkup", { chat_id: chatId, message_id: msg.message_id, reply_markup: { inline_keyboard: [] } });
      antworten = await knopf(bot.user_id, cb.data);
    } else if (u.message?.photo?.length) {
      const foto = u.message.photo[u.message.photo.length - 1];
      await tg("sendChatAction", { chat_id: chatId, action: "typing" });
      antworten = await nachricht(bot.user_id, text || null, { daten: await telegramDatei(foto.file_id), mime: "image/jpeg" });
    } else if (u.message?.document && /^(image\/|application\/pdf)/.test(u.message.document.mime_type ?? "")) {
      antworten = await nachricht(bot.user_id, text || null,
        { daten: await telegramDatei(u.message.document.file_id), mime: u.message.document.mime_type });
    } else if (text && L.istPin(text)) {
      // PIN nicht im Chatverlauf stehen lassen; "schreibt …" zeigen, weil Claude danach etwas braucht
      await tg("deleteMessage", { chat_id: chatId, message_id: u.message.message_id });
      await tg("sendChatAction", { chat_id: chatId, action: "typing" });
      antworten = await nachricht(bot.user_id, text);
    } else if (text) {
      await tg("sendChatAction", { chat_id: chatId, action: "typing" });
      antworten = await nachricht(bot.user_id, text);
    } else {
      antworten = [{ text: "Schick mir Text oder ein Foto vom Bon." }];
    }
  } catch (err) {
    antworten = [{ text: `⚠️ ${fehlertext(err)}` }];
  }
  for (const a of antworten) await senden(chatId, a);
}

// ---------------------------------------------------------------------------------- Tool (App)

function jwtClaims(jwt: string): Record<string, any> {
  try {
    const teil = jwt.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return JSON.parse(atob(teil + "=".repeat((4 - (teil.length % 4)) % 4)));
  } catch {
    return {};
  }
}

async function appAnfrage(req: Request): Promise<Response> {
  const jwt = (req.headers.get("authorization") ?? "").replace(/^Bearer\s+/i, "");
  const { data: { user } } = await db.auth.getUser(jwt);
  const c = jwtClaims(jwt);
  if (!user || c.aal !== "aal2" || c.app_metadata?.finanzen !== true) {
    return json({ fehler: "Nicht angemeldet (zweiter Faktor und Finanzfreischaltung nötig)." }, 401);
  }
  const body = await req.json().catch(() => ({}));
  try {
    if (body.knopf) return json({ antworten: await knopf(user.id, String(body.knopf)) });
    if (body.pin_setzen !== undefined) return json(await pinSetzen(user.id, String(body.pin_setzen)));
    if (body.pin_status) return json(await pinStatus(user.id));
    const bild = body.bild_b64
      ? { daten: Uint8Array.from(atob(body.bild_b64), (ch) => ch.charCodeAt(0)), mime: body.mime || "image/jpeg" }
      : undefined;
    return json({ antworten: await nachricht(user.id, body.text ?? null, bild) });
  } catch (err) {
    return json({ antworten: [{ text: `⚠️ ${fehlertext(err)}` }] });
  }
}

// ---------------------------------------------------------------------------------- Einstieg

Deno.serve(async (req) => {
  if (req.method === "OPTIONS") return new Response("ok", { headers: CORS });
  const url = new URL(req.url);

  // Einrichtung: Webhook bei Telegram registrieren und Bot-Namen liefern (ohne Geheimnisse)
  if (req.method === "GET") {
    if (!TG_TOKEN) return json({ ok: false, fehler: "TELEGRAM_BOT_TOKEN fehlt in den Supabase-Secrets." });
    const ich = await tg("getMe", {});
    if (url.searchParams.has("setup")) {
      const r = await tg("setWebhook", {
        url: FUNKTION_URL, secret_token: await webhookSecret(), allowed_updates: ["message", "callback_query"],
      });
      return json({ ok: r.ok, bot: ich.result?.username, beschreibung: r.description, ki: !!ANTHROPIC_KEY });
    }
    return json({ ok: ich.ok, bot: ich.result?.username, ki: !!ANTHROPIC_KEY });
  }

  // Telegram
  const secret = req.headers.get("x-telegram-bot-api-secret-token");
  if (secret !== null) {
    if (!TG_TOKEN || secret !== await webhookSecret()) return new Response("forbidden", { status: 403 });
    const update = await req.json().catch(() => null);
    if (!update) return new Response("ok");
    const arbeit = (async () => {
      try {
        await telegramUpdate(update);
      } catch (err) {
        console.error("Telegram-Update fehlgeschlagen", err);
      }
    })();
    // Claude kann etwas dauern: sofort 200 an Telegram (sonst wiederholt es das Update), Arbeit im Hintergrund
    if (typeof EdgeRuntime !== "undefined") EdgeRuntime.waitUntil(arbeit);
    else await arbeit;
    return new Response("ok");
  }

  // Chat im Tool
  return await appAnfrage(req);
});
