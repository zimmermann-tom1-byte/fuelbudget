// Reine Logik des Finanz-Bots (ohne Netzwerk) – testbar mit Node (--experimental-strip-types).

export const AUSGABE_KATEGORIEN = [
  "Essen", "Freizeit", "Auto", "Wohnen", "Abos & Verträge", "Mitgliedschaften", "Versicherungen",
  "Gesundheit & Pflege", "Kleidung", "Bildung", "Geschenke", "Verbindlichkeiten", "Investment", "Spenden",
];
export const EINNAHME_KATEGORIEN = ["Gehalt", "Geschenk", "Zinsen & Dividenden", "Erstattung", "Verkauf", "Sonstiges"];

// Kategorie -> Sparte (wie finanzen/sparten.py)
export const KATEGORIE_SPARTE: Record<string, string> = {
  "Verbindlichkeiten": "holding", "Spenden": "holding", "Auto": "fuel", "Essen": "daily", "Freizeit": "daily",
  "Wohnen": "fixkosten", "Abos & Verträge": "fixkosten", "Mitgliedschaften": "fixkosten",
  "Versicherungen": "fixkosten", "Gesundheit & Pflege": "fixkosten", "Investment": "vermoegen",
  "Kleidung": "kleidung", "Bildung": "bildung", "Geschenke": "geschenke",
};
// Sparten ohne eigenes Budget werden beim Buchen aus dem Sparbuch finanziert
export const SPARBUCH_SPARTEN = new Set(["kleidung", "bildung", "geschenke"]);

export const KATEGORIE_REGELN = `Kategorien für Ausgaben:
- Essen: Lebensmittel-Einkauf (Supermarkt, Discounter, Bäcker), Mensa, Kantine, Snack-Automat
- Freizeit: Restaurant, Café, Fast Food (McDonald's, Subway, Burger King IMMER Freizeit), Bar, Kino, Ausflüge, Urlaub, Abende mit Freunden, Tabak und Zigaretten (IMMER Freizeit)
- Gesundheit & Pflege: Drogerie, Hygiene, Medikamente, Friseur, Haushalts- und Putzmittel
- Kleidung, Bildung (Bücher, Schreibwaren, Zeitung), Geschenke
- Auto: Werkstatt, Teile, Öl, Autopflege (Tanken ist art "tankung")
- Abos & Verträge, Mitgliedschaften, Versicherungen, Wohnen: nur wenn eindeutig
- Spenden: Spende an eine Organisation (z. B. Krebshilfe)
Wenn du unsicher bist und keine gelernte Regel passt: kategorie = null (der Bot fragt dann nach).`;

export type Topf = { id: string; name: string; sparte: string | null; konto_id: string; aktiv: boolean; notfall_rang: number | null };
export type Regel = { haendler: string; kategorie: string; topf_id: string | null; art: string };
export type Eintrag = {
  art: "ausgabe" | "einnahme" | "tankung" | "tilgung" | "schuld";
  haendler: string;
  betrag: number;
  datum: string;
  kategorie?: string | null;
  topf?: string | null;          // nur wenn ausdruecklich genannt (Name)
  topf_id?: string | null;       // aufgeloest
  km?: number | null;
  preis_pro_liter?: number | null;
  notiz?: string | null;
  beleg_id?: string | null;
  artikel?: string | null;       // einzelner Artikel eines Belegs (Rueckfrage/Lernen je Artikel)
  verbindlichkeit_id?: string | null; // Tilgung: aufgeloeste Verbindlichkeit
};
export type Verbindlichkeit = { id: string; name: string; betrag_gesamt: number; getilgt: number; erledigt: boolean };
export type Knopf = { text: string; data: string };
export type Antwort = { text: string; knoepfe?: Knopf[][] };

export function schluessel(haendler: string): string {
  return haendler.trim().toLowerCase().replace(/\s+/g, " ").slice(0, 120);
}

export function regelFuer(regeln: Regel[], haendler: string, art: string): Regel | undefined {
  const s = schluessel(haendler);
  return regeln.find((r) => schluessel(r.haendler) === s && (r.art ?? "ausgabe") === art);
}

export function topfNachName(toepfe: Topf[], name: string | null | undefined): Topf | undefined {
  if (!name) return undefined;
  const n = name.trim().toLowerCase();
  const aktiv = toepfe.filter((t) => t.aktiv);
  return aktiv.find((t) => t.name.toLowerCase() === n) ?? aktiv.find((t) => t.name.toLowerCase().includes(n));
}

/** Welche Toepfe kommen fuer diese Buchung in Frage (fuer die Rueckfrage)? Passende Sparte zuerst. */
export function kandidaten(toepfe: Topf[], art: string, kategorie: string | null, standardKonto: string | null): Topf[] {
  const aktiv = toepfe.filter((t) => t.aktiv && t.konto_id);
  const liste: Topf[] = [];
  const add = (ts: Topf[]) => ts.forEach((t) => { if (!liste.some((x) => x.id === t.id)) liste.push(t); });
  if (art === "einnahme") {
    add(aktiv.filter((t) => t.sparte === "holding").sort((a, b) => (a.notfall_rang ?? 99) - (b.notfall_rang ?? 99)));
    add(aktiv.filter((t) => t.sparte === "daily"));
  } else {
    const sp = kategorie ? KATEGORIE_SPARTE[kategorie] : null;
    if (sp) add(aktiv.filter((t) => t.sparte === sp && (t.konto_id === standardKonto || sp !== "fixkosten")));
    add(aktiv.filter((t) => t.sparte === "daily" && t.konto_id === standardKonto));
    add(aktiv.filter((t) => t.sparte === "holding" && t.notfall_rang === 1));
  }
  return liste.slice(0, 8);
}

/** Was fehlt noch, bevor gebucht werden kann? */
export function fehlt(e: Eintrag): "kategorie" | "topf" | "verbindlichkeit" | null {
  if (e.art === "tankung" || e.art === "schuld") return null;
  if (e.art === "tilgung") return !e.verbindlichkeit_id ? "verbindlichkeit" : !e.topf_id ? "topf" : null;
  if (!e.kategorie) return "kategorie";
  if (!e.topf_id) return "topf";
  return null;
}

/** Kategorie und Topf aus Nachricht oder gelernten Regeln ergaenzen. */
export function aufloesen(e: Eintrag, toepfe: Topf[], regeln: Regel[]): Eintrag {
  if (e.art === "tankung" || e.art === "schuld") return e;
  if (e.art === "tilgung") {
    // Topf nur, wenn ausdruecklich genannt – sonst fragt der Bot jedes Mal nach
    const t = e.topf_id ?? (e.topf ? topfNachName(toepfe, e.topf)?.id ?? null : null);
    return { ...e, kategorie: "Verbindlichkeiten", topf_id: t };
  }
  // Einzelner Bon-Artikel: nur Artikel-Regeln zaehlen, nie die Regel des Geschaefts
  const r = e.artikel ? regelFuer(regeln, e.artikel, "artikel") : regelFuer(regeln, e.haendler, e.art);
  const kat = e.kategorie && (e.art === "einnahme" ? EINNAHME_KATEGORIEN : AUSGABE_KATEGORIEN).includes(e.kategorie)
    ? e.kategorie : (r?.kategorie ?? null);
  let topf_id = e.topf_id ?? null;
  if (!topf_id && e.topf) topf_id = topfNachName(toepfe, e.topf)?.id ?? null;
  // Gelernter Topf gilt nur, wenn die Kategorie dazu passt (sonst neu fragen)
  if (!topf_id && r?.topf_id && (!kat || kat === r.kategorie) && toepfe.some((t) => t.id === r.topf_id && t.aktiv)) {
    topf_id = r.topf_id;
  }
  // Gibt es einen Topf, der genau wie die Kategorie heisst (Essen, Freizeit, Kleidung …), nimm ihn direkt
  if (!topf_id && kat) topf_id = gleichnamigerTopf(toepfe, kat)?.id ?? null;
  return { ...e, kategorie: kat, topf_id };
}

export function gleichnamigerTopf(toepfe: Topf[], kategorie: string): Topf | undefined {
  return toepfe.find((t) => t.aktiv && t.konto_id && t.name.toLowerCase() === kategorie.toLowerCase());
}

export function eur(x: number): string {
  return x.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " €";
}

export function datumDe(iso: string): string {
  const [y, m, d] = iso.split("-");
  return `${d}.${m}.${y}`;
}

/** Datum aus der KI plausibilisieren: nicht in der Zukunft, nicht aelter als 120 Tage. */
export function datumPruefen(iso: string | null | undefined, heute: string): string {
  if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return heute;
  if (iso > heute) return heute;
  const alt = new Date(heute); alt.setDate(alt.getDate() - 120);
  return iso < alt.toISOString().slice(0, 10) ? heute : iso;
}

export const BELEG_REGELN = `Für Kassenbons zusätzlich:
- Gelernte Artikel-Regeln des Nutzers haben Vorrang.
- Alkohol (Wein, Bier, Spirituosen) und alles, wo du unsicher bist: kategorie "unklar" (der Nutzer entscheidet per Knopf).`;

export type Position = { text: string; betrag: number; kategorie: string };
export type Aufteilung = {
  gruppen: { kategorie: string; betrag: number; artikel: string[] }[];
  unklar: { text: string; betrag: number; anzahl: number }[];
};

/** Beleg aufteilen: gelernte Artikel-Regeln anwenden, Bekanntes je Kategorie buendeln,
 *  Unklares je Artikel einzeln (gleiche Artikel zusammengefasst) zur Rueckfrage. */
export function belegAufteilen(positionen: Position[], regeln: Regel[]): Aufteilung {
  const gruppen = new Map<string, { kategorie: string; betrag: number; artikel: string[] }>();
  const unklar = new Map<string, { text: string; betrag: number; anzahl: number }>();
  for (const p of positionen) {
    const r = regelFuer(regeln, p.text, "artikel");
    const kat = r?.kategorie ?? p.kategorie;
    const betrag = Number(p.betrag || 0);
    if (!AUSGABE_KATEGORIEN.includes(kat)) {
      const s = schluessel(p.text);
      const u = unklar.get(s) ?? { text: p.text, betrag: 0, anzahl: 0 };
      u.betrag += betrag; u.anzahl += 1; unklar.set(s, u);
      continue;
    }
    const g = gruppen.get(kat) ?? { kategorie: kat, betrag: 0, artikel: [] };
    g.betrag += betrag; g.artikel.push(p.text); gruppen.set(kat, g);
  }
  const rund = (x: number) => Math.round(x * 100) / 100;
  return {
    gruppen: [...gruppen.values()].map((g) => ({ ...g, betrag: rund(g.betrag) })).filter((g) => Math.abs(g.betrag) >= 0.005),
    unklar: [...unklar.values()].map((u) => ({ ...u, betrag: rund(u.betrag) })).filter((u) => Math.abs(u.betrag) >= 0.005),
  };
}

/** Kurze Uebersicht fuer die Antwort, z. B. "Essen 7,84 € (6) · Freizeit 7,00 € (2× L&M Blue)". */
export function aufteilungText(a: Aufteilung): string {
  const kurz = (artikel: string[]) => {
    const n = new Map<string, number>();
    artikel.forEach((x) => n.set(x, (n.get(x) ?? 0) + 1));
    return n.size <= 2 ? [...n.entries()].map(([x, k]) => (k > 1 ? `${k}× ${x}` : x)).join(", ") : `${artikel.length} Pos.`;
  };
  const teile = a.gruppen.map((g) => `${g.kategorie} ${eur(g.betrag)} (${kurz(g.artikel)})`);
  a.unklar.forEach((u) => teile.push(`❓ ${u.anzahl > 1 ? `${u.anzahl}× ` : ""}${u.text} ${eur(u.betrag)}`));
  return teile.join("\n");
}

/** Positionen eines Belegs je Kategorie zusammenfassen (eine Buchung je Kategorie). */
export function belegGruppen(positionen: { betrag: number; kategorie: string }[]): { kategorie: string; betrag: number }[] {
  const m = new Map<string, number>();
  for (const p of positionen) m.set(p.kategorie, (m.get(p.kategorie) ?? 0) + Number(p.betrag || 0));
  return [...m.entries()].map(([kategorie, b]) => ({ kategorie, betrag: Math.round(b * 100) / 100 }))
    .filter((g) => Math.abs(g.betrag) >= 0.005);
}

export function knoepfeInZeilen(knoepfe: Knopf[], proZeile = 2): Knopf[][] {
  const zeilen: Knopf[][] = [];
  for (let i = 0; i < knoepfe.length; i += proZeile) zeilen.push(knoepfe.slice(i, i + proZeile));
  return zeilen;
}

// ---------------------------------------------------------------------------------- Verbindlichkeiten

export const rund2 = (x: number) => Math.round(x * 100) / 100;

export function offen(v: Verbindlichkeit): number {
  return v.erledigt ? 0 : Math.max(rund2(Number(v.betrag_gesamt) - Number(v.getilgt)), 0);
}

/** Passende offene Verbindlichkeiten zum genannten Namen ("PayPal" -> "PayPal Später Zahlen"). */
export function verbindlichkeitFinden(liste: Verbindlichkeit[], name: string | null | undefined): Verbindlichkeit[] {
  const aktiv = liste.filter((v) => offen(v) > 0.005);
  if (!name) return aktiv;
  const n = schluessel(name);
  const genau = aktiv.filter((v) => schluessel(v.name) === n);
  if (genau.length) return genau;
  const teil = aktiv.filter((v) => schluessel(v.name).includes(n) || n.includes(schluessel(v.name)));
  if (teil.length) return teil;
  const worte = n.split(/[^a-zäöüß0-9]+/).filter((w) => w.length >= 3);
  const wort = aktiv.filter((v) => worte.some((w) => schluessel(v.name).includes(w)));
  return wort.length ? wort : aktiv;
}

/** Toepfe fuer eine Tilgung: jeder aktive Topf, Holding zuerst (Notfall-Rang), dann der Rest. */
export function tilgungsToepfe(toepfe: Topf[], ausgeschlosseneKonten: Set<string> = new Set()): Topf[] {
  const aktiv = toepfe.filter((t) => t.aktiv && t.konto_id && !ausgeschlosseneKonten.has(t.konto_id));
  const holding = aktiv.filter((t) => t.sparte === "holding").sort((a, b) => (a.notfall_rang ?? 99) - (b.notfall_rang ?? 99));
  return [...holding, ...aktiv.filter((t) => t.sparte !== "holding")];
}

// ---------------------------------------------------------------------------------- PIN

export const PIN_LAENGE = 4;
export const PIN_MAX_FEHLER = 3;
export const PIN_SPERRE_MIN = 15;

export function istPin(text: string | null | undefined): boolean {
  return new RegExp(`^\\s*\\d{${PIN_LAENGE}}\\s*$`).test(text ?? "");
}

/** Nach einem Fehlversuch: neuer Zaehler und ggf. Sperre bis. */
export function pinFehlversuch(fehler: number, jetzt: Date): { fehler: number; gesperrt_bis: string | null } {
  const n = fehler + 1;
  if (n >= PIN_MAX_FEHLER) return { fehler: 0, gesperrt_bis: new Date(jetzt.getTime() + PIN_SPERRE_MIN * 60000).toISOString() };
  return { fehler: n, gesperrt_bis: null };
}

/** Rutscht der Topf durch die Abbuchung ins Minus? (Betrag wird bewusst nicht genannt.) */
export function minusWarnung(saldo: number, abbuchung: number, topfName: string): string | null {
  return rund2(saldo - abbuchung) < -0.005 ? `⚠️ Topf ${topfName} rutscht damit ins Minus.` : null;
}


// ---------------------------------------------------------------------------------- Claude-Assistent

export const ASSISTENT_MINUTEN = 15;      // Freischaltung per PIN
export const GESPRAECH_MINUTEN = 30;      // so lange merkt sich der Assistent das Gespraech
export const VERLAUF_MAX = 12;            // Nachrichten (Nutzer + Assistent)

/** "Claude: Wie teile ich 150 € auf?" -> "Wie teile ich 150 € auf?"; sonst null. */
export function claudeAnsprache(text: string | null | undefined): string | null {
  const m = /^\s*claude\s*[:,\-]\s*([\s\S]*)$/i.exec(text ?? "");
  return m ? m[1].trim() : null;
}

export type VerlaufEintrag = { rolle: "user" | "assistant"; text: string };

export function verlaufFortsetzen(alt: VerlaufEintrag[], altAm: string | null, jetzt: Date, neu: VerlaufEintrag[]): VerlaufEintrag[] {
  const frisch = altAm && jetzt.getTime() - new Date(altAm).getTime() < GESPRAECH_MINUTEN * 60000;
  return [...(frisch ? alt : []), ...neu].slice(-VERLAUF_MAX);
}

export function freigeschaltet(bis: string | null | undefined, jetzt: Date): boolean {
  return !!bis && new Date(bis) > jetzt;
}

export type Aktion =
  | { art: "umbuchung"; von_topf_id: string; nach_topf_id: string; betrag: number; datum?: string; text?: string }
  | { art: "ausgabe" | "einnahme"; topf_id: string; kategorie: string; betrag: number; datum?: string; text?: string }
  | { art: "abgleich"; konto_id: string; ist: number; datum?: string }
  | { art: "tilgung"; verbindlichkeit_id: string; topf_id: string; betrag: number; datum?: string; text?: string };

/** Eine Zeile je Aktion fuer die Bestaetigung (Labels kommen vom Aufrufer). */
export function aktionText(a: Aktion, topf: (id: string) => string, konto: (id: string) => string,
  verb: (id: string) => string): string {
  const d = a.datum ? ` · ${datumDe(a.datum)}` : "";
  switch (a.art) {
    case "umbuchung": return `🔁 ${eur(a.betrag)}: ${topf(a.von_topf_id)} → ${topf(a.nach_topf_id)}${d}`;
    case "ausgabe": return `➖ ${eur(a.betrag)} ${a.kategorie} aus ${topf(a.topf_id)}${a.text ? ` (${a.text})` : ""}${d}`;
    case "einnahme": return `➕ ${eur(a.betrag)} ${a.kategorie} auf ${topf(a.topf_id)}${a.text ? ` (${a.text})` : ""}${d}`;
    case "abgleich": return `🎯 ${konto(a.konto_id)} auf ${eur(a.ist)} abgleichen${d}`;
    case "tilgung": return `💸 Tilgung ${verb(a.verbindlichkeit_id)} ${eur(a.betrag)} aus ${topf(a.topf_id)}${d}`;
  }
}

/** Abgleich eines Saldo-Kontos: Differenz und Buchungstyp (Zinskonto + Plus = Zins). */
export function abgleichBuchung(ist: number, gebucht: number, ertragsart: string | null): { betrag: number; typ: "zins" | "abgleich" } | null {
  const d = rund2(ist - gebucht);
  if (Math.abs(d) < 0.005) return null;
  return { betrag: d, typ: ertragsart === "zins" && d > 0 ? "zins" : "abgleich" };
}

/** Telegram erlaubt 4096 Zeichen je Nachricht. */
export function kuerzen(text: string, max = 3900): string {
  return text.length <= max ? text : text.slice(0, max - 1) + "…";
}
