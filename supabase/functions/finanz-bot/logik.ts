// Reine Logik des Finanz-Bots (ohne Netzwerk) – testbar mit Node (--experimental-strip-types).

export const AUSGABE_KATEGORIEN = [
  "Essen", "Freizeit", "Auto", "Wohnen", "Abos & Verträge", "Mitgliedschaften", "Versicherungen",
  "Gesundheit & Pflege", "Kleidung", "Bildung", "Geschenke", "Verbindlichkeiten", "Investment",
];
export const EINNAHME_KATEGORIEN = ["Gehalt", "Geschenk", "Zinsen & Dividenden", "Erstattung", "Verkauf", "Sonstiges"];

// Kategorie -> Sparte (wie finanzen/sparten.py)
export const KATEGORIE_SPARTE: Record<string, string> = {
  "Verbindlichkeiten": "holding", "Auto": "fuel", "Essen": "daily", "Freizeit": "daily",
  "Wohnen": "fixkosten", "Abos & Verträge": "fixkosten", "Mitgliedschaften": "fixkosten",
  "Versicherungen": "fixkosten", "Gesundheit & Pflege": "fixkosten", "Investment": "vermoegen",
  "Kleidung": "kleidung", "Bildung": "bildung", "Geschenke": "geschenke",
};
// Sparten ohne eigenes Budget werden beim Buchen aus dem Sparbuch finanziert
export const SPARBUCH_SPARTEN = new Set(["kleidung", "bildung", "geschenke"]);

export const KATEGORIE_REGELN = `Kategorien für Ausgaben:
- Essen: Lebensmittel-Einkauf (Supermarkt, Discounter, Bäcker), Mensa, Kantine, Snack-Automat
- Freizeit: Restaurant, Café, Fast Food (McDonald's, Subway, Burger King IMMER Freizeit), Bar, Kino, Ausflüge, Urlaub, Abende mit Freunden
- Gesundheit & Pflege: Drogerie, Hygiene, Medikamente, Friseur, Haushalts- und Putzmittel
- Kleidung, Bildung (Bücher, Schreibwaren, Zeitung), Geschenke
- Auto: Werkstatt, Teile, Öl, Autopflege (Tanken ist art "tankung")
- Abos & Verträge, Mitgliedschaften, Versicherungen, Wohnen: nur wenn eindeutig
Wenn du unsicher bist und keine gelernte Regel passt: kategorie = null (der Bot fragt dann nach).`;

export type Topf = { id: string; name: string; sparte: string | null; konto_id: string; aktiv: boolean; notfall_rang: number | null };
export type Regel = { haendler: string; kategorie: string; topf_id: string | null; art: string };
export type Eintrag = {
  art: "ausgabe" | "einnahme" | "tankung";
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
};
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
export function fehlt(e: Eintrag): "kategorie" | "topf" | null {
  if (e.art === "tankung") return null;
  if (!e.kategorie) return "kategorie";
  if (!e.topf_id) return "topf";
  return null;
}

/** Kategorie und Topf aus Nachricht oder gelernten Regeln ergaenzen. */
export function aufloesen(e: Eintrag, toepfe: Topf[], regeln: Regel[]): Eintrag {
  if (e.art === "tankung") return e;
  const r = regelFuer(regeln, e.haendler, e.art);
  const kat = e.kategorie && (e.art === "einnahme" ? EINNAHME_KATEGORIEN : AUSGABE_KATEGORIEN).includes(e.kategorie)
    ? e.kategorie : (r?.kategorie ?? null);
  let topf_id = e.topf_id ?? null;
  if (!topf_id && e.topf) topf_id = topfNachName(toepfe, e.topf)?.id ?? null;
  // Gelernter Topf gilt nur, wenn die Kategorie dazu passt (sonst neu fragen)
  if (!topf_id && r?.topf_id && (!kat || kat === r.kategorie) && toepfe.some((t) => t.id === r.topf_id && t.aktiv)) {
    topf_id = r.topf_id;
  }
  return { ...e, kategorie: kat, topf_id };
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
