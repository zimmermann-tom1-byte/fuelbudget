// Claude-Assistent im Finanz-Bot: beantwortet Fragen, berät (z. B. Aufteilung von Geldgeschenken),
// gleicht Kontostände ab und schlägt Umbuchungen vor. Er liest Stände und Buchungen, bucht aber nie
// selbst: Jede Änderung ist ein Vorschlag, der erst mit "✅ Buchen" ausgeführt wird (und mit
// "↩️ Rückgängig" wieder entfernt werden kann). Freigeschaltet wird er per PIN für 15 Minuten.

import * as L from "./logik.ts";
import { claudeDialog } from "./ki.ts";

// deno-lint-ignore no-explicit-any
type Db = any;

type Topfstand = { konto_id: string; konto: string; topf_id: string; topf: string; sparte: string | null; fonds: boolean; wert: number };

const heute = () => new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Berlin" }).format(new Date());

async function stand(db: Db, uid: string) {
  const [s, v, vb] = await Promise.all([
    db.rpc("bot_salden", { p_user: uid }),
    db.from("fin_verbindlichkeiten").select("id,name,betrag_gesamt,erledigt").eq("user_id", uid).eq("erledigt", false),
    db.from("fin_buchungen").select("verbindlichkeit_id,betrag").eq("user_id", uid).not("verbindlichkeit_id", "is", null),
  ]);
  if (s.error) throw s.error;
  const getilgt = new Map<string, number>();
  (vb.data ?? []).forEach((x: { verbindlichkeit_id: string; betrag: number }) =>
    getilgt.set(x.verbindlichkeit_id, (getilgt.get(x.verbindlichkeit_id) ?? 0) - Number(x.betrag)));
  const toepfe = (s.data ?? []) as Topfstand[];
  const verbindlichkeiten: { id: string; name: string; offen: number }[] = (v.data ?? []).map((x: { id: string; name: string; betrag_gesamt: number }) =>
    ({ id: x.id, name: x.name, offen: L.rund2(Number(x.betrag_gesamt) - (getilgt.get(x.id) ?? 0)) }))
    .filter((x: { offen: number }) => x.offen > 0.005);
  return { toepfe, verbindlichkeiten };
}

const WERKZEUGE = [
  {
    name: "stand_lesen",
    description: "Aktuelle Stände aller Töpfe (gruppiert nach Konto, mit IDs und Sparte) und offene Verbindlichkeiten.",
    input_schema: { type: "object", properties: {} },
  },
  {
    name: "buchungen_lesen",
    description: "Buchungen in einem Zeitraum, optional gefiltert (max. 150 Zeilen, neueste zuerst).",
    input_schema: {
      type: "object",
      properties: {
        von: { type: "string", description: "YYYY-MM-DD" }, bis: { type: "string", description: "YYYY-MM-DD" },
        kategorie: { type: ["string", "null"] }, topf_id: { type: ["string", "null"] }, suche: { type: ["string", "null"] },
      },
      required: ["von", "bis"],
    },
  },
  {
    name: "vorschlagen",
    description: "Schlägt Buchungen vor. Sie werden NICHT sofort gebucht: der Nutzer bestätigt mit einem Knopf. " +
      "Nur IDs aus stand_lesen verwenden. Pro Antwort höchstens ein Vorschlag (mehrere Aktionen erlaubt).",
    input_schema: {
      type: "object",
      properties: {
        aktionen: {
          type: "array",
          items: {
            type: "object",
            properties: {
              art: { type: "string", enum: ["umbuchung", "ausgabe", "einnahme", "abgleich", "tilgung"] },
              von_topf_id: { type: "string" }, nach_topf_id: { type: "string" }, topf_id: { type: "string" },
              konto_id: { type: "string", description: "nur bei abgleich" },
              verbindlichkeit_id: { type: "string", description: "nur bei tilgung" },
              kategorie: { type: "string", description: `ausgabe: ${L.AUSGABE_KATEGORIEN.join(", ")}; einnahme: ${L.EINNAHME_KATEGORIEN.join(", ")}` },
              betrag: { type: "number", description: "positiv, in Euro" },
              ist: { type: "number", description: "abgleich: tatsächlicher Kontostand laut Bank" },
              datum: { type: "string", description: "YYYY-MM-DD, Standard heute" },
              text: { type: "string", description: "kurze Beschreibung" },
            },
            required: ["art"],
          },
        },
      },
      required: ["aktionen"],
    },
  },
];

function system(): string {
  return `Du bist Claude, der Finanz-Assistent im privaten Tool „DailyFinance“ (Telegram-Chat). Heute ist ${heute()}.
Antworte auf Deutsch, kurz und klar (Telegram, Handy). Keine Tabellen mit vielen Spalten; Listen sind ok.
Aufbau des Tools: Konten (Orte, z. B. Volksbank, Trading 212, BBVA) enthalten Töpfe (Zwecke). Die Holding
(Sparte "holding": Lohneingang, Sparbuch, Sichere Rücklage, Strafzettel, Geldbuße) verteilt das Kapital; Sparten
(fuel = FuelBudget/Auto, daily = Essen/Freizeit, fixkosten, kleidung, bildung, geschenke, vermoegen = Anlagen)
verwalten ihre Töpfe. Fixkosten-Töpfe sind für feste Zahlungen reserviert und werden nicht angegriffen.
Kleidung, Bildung und Geschenke haben kein Monatsbudget und werden bei Bedarf aus dem Sparbuch finanziert.
Fonds-Konten (fonds=true) werden zum letzten eingetragenen Kurs bewertet.
Regeln:
- Lies Stände mit stand_lesen, bevor du Zahlen nennst oder etwas vorschlägst. Erfinde keine Beträge.
- Du buchst nie selbst. Änderungen nur über vorschlagen; der Nutzer bestätigt per Knopf. Schreib danach kurz,
  was der Vorschlag bewirkt – behaupte nicht, es sei schon gebucht.
- Abgleich: Nennt der Nutzer reale Kontostände, schlage je Konto eine Aktion "abgleich" mit dem Ist-Stand vor.
- Geldgeschenke/Einnahmen aufteilen: als "einnahme" auf einen Topf (meist Lohneingang oder Sparbuch) plus
  "umbuchung"en verteilen; begründe die Aufteilung kurz (z. B. leere oder negative Töpfe zuerst auffüllen,
  Rücklagen, offene Verbindlichkeiten).
- Umbuchungen zwischen eigenen Töpfen/Konten sind keine Ausgaben.
- Ist etwas unklar (welches Konto, welcher Betrag), frag kurz nach statt zu raten.
- Keine Anlageempfehlungen zu einzelnen Wertpapieren; allgemeine Abwägungen sind ok.`;
}

async function werkzeug(db: Db, uid: string, name: string, input: Record<string, unknown>,
  vorschlag: { aktionen: L.Aktion[] | null }): Promise<string> {
  if (name === "stand_lesen") {
    const s = await stand(db, uid);
    const jeKonto: Record<string, unknown[]> = {};
    for (const t of s.toepfe) {
      (jeKonto[`${t.konto} (konto_id ${t.konto_id}${t.fonds ? ", Fonds" : ""})`] ??= [])
        .push({ topf: t.topf, topf_id: t.topf_id, sparte: t.sparte, wert: t.wert });
    }
    return JSON.stringify({ konten: jeKonto, offene_verbindlichkeiten: s.verbindlichkeiten });
  }
  if (name === "buchungen_lesen") {
    let q = db.from("fin_buchungen").select("datum,betrag,typ,kategorie,beschreibung,topf_id,konto_id")
      .eq("user_id", uid).gte("datum", String(input.von)).lte("datum", String(input.bis))
      .order("datum", { ascending: false }).limit(150);
    if (input.kategorie) q = q.eq("kategorie", String(input.kategorie));
    if (input.topf_id) q = q.eq("topf_id", String(input.topf_id));
    if (input.suche) q = q.ilike("beschreibung", `%${String(input.suche)}%`);
    const { data, error } = await q;
    if (error) return `Fehler: ${error.message}`;
    return JSON.stringify(data ?? []);
  }
  if (name === "vorschlagen") {
    const aktionen = (input.aktionen ?? []) as L.Aktion[];
    const s = await stand(db, uid);
    const fehler = pruefen(aktionen, s);
    if (fehler) return `Vorschlag ungültig: ${fehler}. Bitte korrigieren.`;
    vorschlag.aktionen = aktionen.map((a) => ({ ...a, datum: L.datumPruefen(a.datum, heute()) }));
    return "Vorschlag gespeichert. Der Nutzer sieht ihn mit den Knöpfen „✅ Buchen“ und „✖ Verwerfen“. " +
      "Fasse jetzt in 1–3 Sätzen zusammen, was er bewirkt.";
  }
  return "Unbekanntes Werkzeug.";
}

function pruefen(aktionen: L.Aktion[], s: Awaited<ReturnType<typeof stand>>): string | null {
  if (!aktionen.length) return "keine Aktionen";
  const topf = new Map(s.toepfe.map((t) => [t.topf_id, t]));
  const konten = new Set(s.toepfe.map((t) => t.konto_id));
  const verb = new Map(s.verbindlichkeiten.map((v) => [v.id, v]));
  for (const a of aktionen) {
    if (a.art === "abgleich") {
      if (!konten.has(a.konto_id)) return `Konto ${a.konto_id} unbekannt`;
      if (typeof a.ist !== "number" || !isFinite(a.ist)) return "Ist-Stand fehlt";
      continue;
    }
    if (!(Number(a.betrag) > 0)) return "Betrag muss positiv sein";
    if (a.art === "umbuchung") {
      if (!topf.has(a.von_topf_id) || !topf.has(a.nach_topf_id)) return "Topf-ID unbekannt";
      if (a.von_topf_id === a.nach_topf_id) return "Quelle und Ziel sind gleich";
    } else if (a.art === "tilgung") {
      const v = verb.get(a.verbindlichkeit_id);
      if (!v) return "Verbindlichkeit unbekannt oder erledigt";
      if (a.betrag > v.offen + 0.005) return `Tilgung größer als offen (${L.eur(v.offen)})`;
      if (!topf.has(a.topf_id)) return "Topf-ID unbekannt";
    } else {
      if (!topf.has(a.topf_id)) return "Topf-ID unbekannt";
      const liste = a.art === "ausgabe" ? L.AUSGABE_KATEGORIEN : L.EINNAHME_KATEGORIEN;
      if (!liste.includes(a.kategorie)) return `Kategorie ${a.kategorie} gibt es nicht`;
    }
  }
  return null;
}

/** Gespraech mit dem Assistenten (bereits per PIN freigeschaltet). */
export async function assistent(db: Db, uid: string, text: string): Promise<L.Antwort[]> {
  const { data: bot } = await db.from("fin_bot").select("verlauf,verlauf_am").eq("user_id", uid).maybeSingle();
  const jetzt = new Date();
  const vorher = L.verlaufFortsetzen((bot?.verlauf ?? []) as L.VerlaufEintrag[], bot?.verlauf_am ?? null, jetzt, []);
  // deno-lint-ignore no-explicit-any
  const messages: any[] = vorher.map((m) => ({ role: m.rolle, content: m.text }));
  messages.push({ role: "user", content: text });
  const vorschlag: { aktionen: L.Aktion[] | null } = { aktionen: null };
  let antwort = "";
  let letzterFehler: string | null = null;
  let fertig = false;
  for (let runde = 0; runde < 10; runde++) {
    const r = await claudeDialog(system(), messages, WERKZEUGE);
    messages.push({ role: "assistant", content: r.content });
    const text = r.content.filter((b) => b.type === "text").map((b) => b.text).join("\n").trim();
    if (text) antwort = text;
    if (r.stop_reason !== "tool_use") { fertig = true; break; }
    const ergebnisse = [];
    for (const b of r.content.filter((x) => x.type === "tool_use")) {
      let inhalt: string;
      try {
        inhalt = await werkzeug(db, uid, b.name!, b.input ?? {}, vorschlag);
      } catch (err) {
        inhalt = `Fehler: ${(err as Error).message}`;
      }
      if (/^(Fehler|Vorschlag ungültig)/.test(inhalt)) {
        letzterFehler = inhalt;
        console.warn("Assistent-Werkzeug", b.name, inhalt.slice(0, 200));
      }
      ergebnisse.push({ type: "tool_result", tool_use_id: b.id, content: inhalt });
    }
    messages.push({ role: "user", content: ergebnisse });
  }
  if (!antwort) {
    // Kein Text (Runden aufgebraucht oder stilles Ende): einmal ohne Werkzeuge um eine Antwort bitten
    console.warn("Assistent ohne Text", { fertig, letzterFehler });
    try {
      const bitte = { type: "text", text:
        "Bitte antworte jetzt kurz in Textform: was du verstanden hast, was du vorschlägst oder welche Angabe dir fehlt." };
      const letzte = messages[messages.length - 1];
      if (letzte.role === "assistant" && !(letzte.content ?? []).length) messages.pop();
      const ende = messages[messages.length - 1];
      if (ende.role === "user") {
        if (typeof ende.content === "string") ende.content = [{ type: "text", text: ende.content }];
        ende.content.push(bitte);
      } else {
        messages.push({ role: "user", content: [bitte] });
      }
      const r = await claudeDialog(system(), messages, WERKZEUGE, true);
      antwort = r.content.filter((b) => b.type === "text").map((b) => b.text).join("\n").trim();
    } catch (err) {
      console.error("Assistent-Abschluss", (err as Error).message);
    }
  }
  antwort ||= vorschlag.aktionen ? "Hier mein Vorschlag:"
    : letzterFehler ? `Ich konnte keinen gültigen Vorschlag bauen (${letzterFehler.slice(0, 200)}). Formulier es bitte etwas anders.`
    : "Dazu habe ich gerade keine Antwort – formulier es bitte etwas anders.";

  await db.from("fin_bot").update({
    verlauf: L.verlaufFortsetzen(vorher, jetzt.toISOString(), jetzt,
      [{ rolle: "user", text }, { rolle: "assistant", text: antwort + (vorschlag.aktionen ? " [Vorschlag mit Knöpfen angezeigt]" : "") }]),
    verlauf_am: jetzt.toISOString(),
  }).eq("user_id", uid);

  const antworten: L.Antwort[] = [{ text: L.kuerzen(`🤖 ${antwort}`) }];
  if (vorschlag.aktionen) {
    const s = await stand(db, uid);
    const t = new Map(s.toepfe.map((x) => [x.topf_id, `${x.konto} › ${x.topf}`]));
    const k = new Map(s.toepfe.map((x) => [x.konto_id, x.konto]));
    const v = new Map(s.verbindlichkeiten.map((x) => [x.id, x.name]));
    const zeilen = vorschlag.aktionen.map((a) => L.aktionText(a, (id) => t.get(id) ?? "?", (id) => k.get(id) ?? "?",
      (id) => v.get(id) ?? "?"));
    const { data: offen, error } = await db.from("fin_bot_offen")
      .insert({ user_id: uid, eintrag: { _vorschlag: vorschlag.aktionen, _text: zeilen } }).select("id").single();
    if (error) throw error;
    antworten.push({
      text: L.kuerzen(`📝 Vorschlag:\n${zeilen.join("\n")}`),
      knoepfe: [[{ text: "✅ Buchen", data: `p|${offen.id}` }, { text: "✖ Verwerfen", data: `a|${offen.id}` }]],
    });
  }
  return antworten;
}

// ---------------------------------------------------------------------------------- Ausfuehren / Rueckgaengig

async function letzteKurs(db: Db, kontoId: string): Promise<{ kurs: number } | null> {
  const { data } = await db.from("fin_kurse").select("kurs").eq("konto_id", kontoId).order("datum", { ascending: false })
    .limit(1).maybeSingle();
  return data ? { kurs: Number(data.kurs) } : null;
}

/** Vorschlag ausfuehren; liefert die Aktion fuer "Rueckgaengig" (Gruppen der Buchungen, ersetzte Kurse). */
export async function vorschlagAusfuehren(db: Db, uid: string, aktionen: L.Aktion[]) {
  const s = await stand(db, uid);
  const fehler = pruefen(aktionen, s);
  if (fehler) throw new Error(fehler);
  const topf = new Map(s.toepfe.map((t) => [t.topf_id, t]));
  const { data: konten } = await db.from("fin_konten").select("id,name,bewertung,ertragsart,standard_topf_id").eq("user_id", uid);
  const konto = new Map((konten ?? []).map((k: { id: string }) => [k.id, k])) as Map<string, any>;
  const gruppen: string[] = [];
  const kurse: { konto_id: string; datum: string; alt: { kurs: number; wert: number | null } | null }[] = [];
  const erledigt: string[] = [];

  async function anteile(t: Topfstand, betrag: number) {
    if (!t.fonds) return null;
    const k = await letzteKurs(db, t.konto_id);
    if (!k) throw new Error(`Für ${t.konto} gibt es noch keinen Kurs – bitte im Tool buchen.`);
    return Math.round((betrag / k.kurs) * 1e8) / 1e8;
  }

  for (const a of aktionen) {
    const datum = L.datumPruefen(a.datum, heute());
    const gruppe = crypto.randomUUID();
    const zeilen: Record<string, unknown>[] = [];
    if (a.art === "umbuchung") {
      const von = topf.get(a.von_topf_id)!, nach = topf.get(a.nach_topf_id)!;
      const txt = a.text ? `${a.text} (Claude)` : "Umbuchung (Claude)";
      zeilen.push(
        { konto_id: von.konto_id, topf_id: von.topf_id, betrag: -a.betrag, anteile: await anteile(von, -a.betrag), typ: "umbuchung", beschreibung: txt },
        { konto_id: nach.konto_id, topf_id: nach.topf_id, betrag: a.betrag, anteile: await anteile(nach, a.betrag), typ: "umbuchung", beschreibung: txt },
      );
    } else if (a.art === "ausgabe" || a.art === "einnahme") {
      const t = topf.get(a.topf_id)!;
      const b = a.art === "ausgabe" ? -a.betrag : a.betrag;
      zeilen.push({ konto_id: t.konto_id, topf_id: t.topf_id, betrag: b, anteile: await anteile(t, b), typ: a.art,
        kategorie: a.kategorie, beschreibung: `${a.text ?? a.kategorie} (Claude)` });
    } else if (a.art === "tilgung") {
      const t = topf.get(a.topf_id)!;
      const v = s.verbindlichkeiten.find((x) => x.id === a.verbindlichkeit_id)!;
      zeilen.push({ konto_id: t.konto_id, topf_id: t.topf_id, betrag: -a.betrag, anteile: await anteile(t, -a.betrag), typ: "ausgabe",
        kategorie: "Verbindlichkeiten", verbindlichkeit_id: v.id, beschreibung: `Tilgung ${v.name} (Claude)` });
      if (v.offen - a.betrag <= 0.005) erledigt.push(v.id);
    } else if (a.art === "abgleich") {
      const k = konto.get(a.konto_id);
      if (k?.bewertung === "anteile") {
        const { data: b } = await db.from("fin_buchungen").select("anteile").eq("user_id", uid).eq("konto_id", a.konto_id);
        const summe = (b ?? []).reduce((x: number, r: { anteile: number | null }) => x + Number(r.anteile ?? 0), 0);
        if (summe <= 0) throw new Error(`${k.name} hat keine Anteile – bitte im Tool abgleichen.`);
        const { data: alt } = await db.from("fin_kurse").select("kurs,wert").eq("konto_id", a.konto_id).eq("datum", datum).maybeSingle();
        const { error } = await db.from("fin_kurse").upsert({ user_id: uid, konto_id: a.konto_id, datum,
          kurs: Math.round((a.ist / summe) * 1e6) / 1e6, wert: L.rund2(a.ist) }, { onConflict: "konto_id,datum" });
        if (error) throw error;
        kurse.push({ konto_id: a.konto_id, datum, alt: alt ? { kurs: Number(alt.kurs), wert: alt.wert } : null });
        continue;
      }
      const { data: b } = await db.from("fin_buchungen").select("betrag").eq("user_id", uid).eq("konto_id", a.konto_id).lte("datum", datum);
      const gebucht = (b ?? []).reduce((x: number, r: { betrag: number }) => x + Number(r.betrag), 0);
      const buchung = L.abgleichBuchung(a.ist, gebucht, k?.ertragsart ?? null);
      if (!buchung) continue;
      const ziel: string | undefined = k?.standard_topf_id && topf.has(k.standard_topf_id) ? k.standard_topf_id
        : s.toepfe.find((t) => t.konto_id === a.konto_id)?.topf_id;
      if (!ziel) throw new Error(`${k?.name ?? "Konto"} hat keinen Topf.`);
      zeilen.push({ konto_id: a.konto_id, topf_id: ziel, betrag: buchung.betrag, typ: buchung.typ,
        beschreibung: `Abgleich auf ${L.eur(a.ist)} (Claude)` });
    }
    if (!zeilen.length) continue;
    const { error } = await db.from("fin_buchungen").insert(zeilen.map((z) => ({ ...z, user_id: uid, datum, gruppe })));
    if (error) throw error;
    gruppen.push(gruppe);
  }
  for (const id of erledigt) await db.from("fin_verbindlichkeiten").update({ erledigt: true }).eq("id", id).eq("user_id", uid);
  return { gruppen, kurse, erledigt };
}

export async function vorschlagRueckgaengig(db: Db, uid: string,
  a: { gruppen?: string[]; kurse?: { konto_id: string; datum: string; alt: { kurs: number; wert: number | null } | null }[]; erledigt?: string[] }) {
  if (a.gruppen?.length) await db.from("fin_buchungen").delete().eq("user_id", uid).in("gruppe", a.gruppen);
  for (const k of a.kurse ?? []) {
    if (k.alt) await db.from("fin_kurse").update(k.alt).eq("konto_id", k.konto_id).eq("datum", k.datum);
    else await db.from("fin_kurse").delete().eq("konto_id", k.konto_id).eq("datum", k.datum);
  }
  for (const id of a.erledigt ?? []) await db.from("fin_verbindlichkeiten").update({ erledigt: false }).eq("id", id).eq("user_id", uid);
}
