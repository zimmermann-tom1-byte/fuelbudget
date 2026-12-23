// node --experimental-strip-types --test supabase/functions/finanz-bot/logik.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import * as L from "./logik.ts";

const T = (id: string, name: string, sparte: string, konto = "aus", rang: number | null = null): L.Topf =>
  ({ id, name, sparte, konto_id: konto, aktiv: true, notfall_rang: rang });
const toepfe = [T("essen", "Essen", "daily"), T("frei", "Freizeit", "daily"), T("kraft", "Kraftstoff", "fuel"),
  T("kleid", "Kleidung", "kleidung"), T("spar", "Sparbuch", "holding", "t212spar", 1),
  T("lohn", "Lohneingang", "holding", "giro", 1), T("friseur", "Friseur", "fixkosten", "bar")];

test("gelernte Regel liefert Kategorie und Topf", () => {
  const regeln = [{ haendler: "REWE", kategorie: "Essen", topf_id: "essen", art: "ausgabe" }];
  const e = L.aufloesen({ art: "ausgabe", haendler: "rewe", betrag: 10, datum: "2026-12-19" }, toepfe, regeln);
  assert.equal(e.kategorie, "Essen"); assert.equal(e.topf_id, "essen"); assert.equal(L.fehlt(e), null);
});

test("ohne Regel wird nach dem Topf gefragt, passende Sparte zuerst", () => {
  const e = L.aufloesen({ art: "ausgabe", haendler: "dm", betrag: 4, datum: "2026-12-19", kategorie: "Gesundheit & Pflege" }, toepfe, []);
  assert.equal(L.fehlt(e), "topf");
  const k = L.kandidaten(toepfe, "ausgabe", "Gesundheit & Pflege", "aus").map((t) => t.id);
  assert.deepEqual([...k.slice(0, 2)].sort(), ["essen", "frei"]);
  assert.ok(k.includes("spar") && k.includes("lohn"));
});

test("ohne Kategorie und ohne Regel: Rueckfrage Kategorie", () => {
  const e = L.aufloesen({ art: "ausgabe", haendler: "Am Haarstrang", betrag: 3.5, datum: "2026-12-19" }, toepfe, []);
  assert.equal(L.fehlt(e), "kategorie");
});

test("gelernter Topf gilt nicht, wenn die Kategorie abweicht", () => {
  const regeln = [{ haendler: "Rewe", kategorie: "Essen", topf_id: "essen", art: "ausgabe" }];
  const e = L.aufloesen({ art: "ausgabe", haendler: "Rewe", betrag: 5, datum: "2026-12-19", kategorie: "Geschenke" }, toepfe, regeln);
  assert.equal(e.topf_id, null);
});

test("Einnahmen: Holding-Toepfe zuerst, Regel nach Art getrennt", () => {
  const regeln = [{ haendler: "Oma", kategorie: "Geschenk", topf_id: "lohn", art: "einnahme" }];
  const e = L.aufloesen({ art: "einnahme", haendler: "Oma", betrag: 150, datum: "2026-12-19" }, toepfe, regeln);
  assert.equal(e.topf_id, "lohn");
  assert.equal(L.kandidaten(toepfe, "einnahme", "Geschenk", "aus")[0].sparte, "holding");
});

test("ausdruecklich genannter Topf", () => {
  const e = L.aufloesen({ art: "ausgabe", haendler: "Rewe", betrag: 5, datum: "2026-12-19", kategorie: "Essen", topf: "freizeit" }, toepfe, []);
  assert.equal(e.topf_id, "frei");
});

test("Datum: Zukunft und Uraltes -> heute", () => {
  assert.equal(L.datumPruefen("2027-01-01", "2026-12-19"), "2026-12-19");
  assert.equal(L.datumPruefen("2025-01-01", "2026-12-19"), "2026-12-19");
  assert.equal(L.datumPruefen("2026-12-18", "2026-12-19"), "2026-12-18");
});

test("Beleg: eine Buchung je Kategorie, Pfand verrechnet", () => {
  const g = L.belegGruppen([{ betrag: 1.29, kategorie: "Essen" }, { betrag: 8.95, kategorie: "Gesundheit & Pflege" },
    { betrag: -0.25, kategorie: "Essen" }]);
  assert.deepEqual(g, [{ kategorie: "Essen", betrag: 1.04 }, { kategorie: "Gesundheit & Pflege", betrag: 8.95 }]);
});

test("Fixkosten-Toepfe anderer Konten tauchen bei Ausgaben nicht auf", () => {
  const k = L.kandidaten(toepfe, "ausgabe", "Gesundheit & Pflege", "aus").map((t) => t.id);
  assert.ok(!k.includes("friseur"));
});

test("gleichnamiger Topf wird ohne Rueckfrage genommen", () => {
  const e = L.aufloesen({ art: "ausgabe", haendler: "Bäcker", betrag: 0.8, datum: "2026-12-19", kategorie: "Essen" }, toepfe, []);
  assert.equal(e.topf_id, "essen"); assert.equal(L.fehlt(e), null);
});

test("Beleg: Artikel-Regeln, Buendelung und Unklares je Artikel", () => {
  const regeln = [{ haendler: "L&M Blue", kategorie: "Freizeit", topf_id: null, art: "artikel" }];
  const a = L.belegAufteilen([
    { text: "Radieschen", betrag: 0.59, kategorie: "Essen" }, { text: "Clementinen", betrag: 2.49, kategorie: "Essen" },
    { text: "L&M Blue", betrag: 3.5, kategorie: "Essen" }, { text: "L&M Blue", betrag: 3.5, kategorie: "Essen" },
    { text: "Dornfelder", betrag: 0.99, kategorie: "unklar" },
  ], regeln);
  assert.deepEqual(a.gruppen.map((g) => [g.kategorie, g.betrag]), [["Essen", 3.08], ["Freizeit", 7]]);
  assert.deepEqual(a.unklar, [{ text: "Dornfelder", betrag: 0.99, anzahl: 1 }]);
  assert.equal(L.aufteilungText(a), "Essen 3,08 € (Radieschen, Clementinen)\nFreizeit 7,00 € (2× L&M Blue)\n❓ Dornfelder 0,99 €");
});

test("Bon-Artikel nutzt nie die Regel des Geschaefts", () => {
  const regeln = [{ haendler: "E-Center", kategorie: "Essen", topf_id: "essen", art: "ausgabe" }];
  const e = L.aufloesen({ art: "ausgabe", haendler: "E-Center", betrag: 0.99, datum: "2026-12-19", artikel: "Dornfelder" }, toepfe, regeln);
  assert.equal(L.fehlt(e), "kategorie");
  const gelernt = [...regeln, { haendler: "dornfelder", kategorie: "Freizeit", topf_id: null, art: "artikel" }];
  const e2 = L.aufloesen({ art: "ausgabe", haendler: "E-Center", betrag: 0.99, datum: "2026-12-19", artikel: "Dornfelder" }, toepfe, gelernt);
  assert.equal(e2.kategorie, "Freizeit"); assert.equal(e2.topf_id, "frei");
});

test("Verbindlichkeit finden: Teilname, Wortteil, erledigte ausgeblendet", () => {
  const v = [
    { id: "g", name: "Geldbuße", betrag_gesamt: 1200, getilgt: 400, erledigt: false },
    { id: "p", name: "PayPal Später Zahlen", betrag_gesamt: 162.65, getilgt: 0, erledigt: false },
    { id: "f", name: "Fixkosten monatlich", betrag_gesamt: 583, getilgt: 0, erledigt: true },
  ];
  assert.deepEqual(L.verbindlichkeitFinden(v, "PayPal später zahlen").map((x) => x.id), ["p"]);
  assert.deepEqual(L.verbindlichkeitFinden(v, "paypal").map((x) => x.id), ["p"]);
  assert.deepEqual(L.verbindlichkeitFinden(v, "Rate Geldbuße").map((x) => x.id), ["g"]);
  assert.deepEqual(L.verbindlichkeitFinden(v, "Kredit").map((x) => x.id), ["g", "p"]);
  assert.equal(L.offen(v[1]), 162.65);
});

test("Tilgung: fragt erst Verbindlichkeit, dann Topf; Topf nie aus Regeln", () => {
  const regeln = [{ haendler: "PayPal", kategorie: "Essen", topf_id: "essen", art: "ausgabe" }];
  const e = L.aufloesen({ art: "tilgung", haendler: "PayPal", betrag: 100, datum: "2026-12-21" }, toepfe, regeln);
  assert.equal(e.kategorie, "Verbindlichkeiten"); assert.equal(e.topf_id, null);
  assert.equal(L.fehlt(e), "verbindlichkeit");
  assert.equal(L.fehlt({ ...e, verbindlichkeit_id: "p" }), "topf");
  assert.equal(L.fehlt({ ...e, verbindlichkeit_id: "p", topf_id: "essen" }), null);
  const mitTopf = L.aufloesen({ art: "tilgung", haendler: "PayPal", betrag: 100, datum: "2026-12-21", topf: "Sparbuch" }, toepfe, []);
  assert.equal(mitTopf.topf_id, "spar");
});

test("PIN: Format, Sperre nach drei Fehlversuchen, Minus-Warnung ohne Betrag", () => {
  assert.ok(L.istPin("1234")); assert.ok(L.istPin(" 0007 "));
  assert.ok(!L.istPin("12345")); assert.ok(!L.istPin("Rewe 1234")); assert.ok(!L.istPin("12,40"));
  const jetzt = new Date("2026-12-21T12:00:00Z");
  assert.deepEqual(L.pinFehlversuch(0, jetzt), { fehler: 1, gesperrt_bis: null });
  const s = L.pinFehlversuch(2, jetzt);
  assert.equal(s.fehler, 0); assert.equal(s.gesperrt_bis, "2026-12-21T12:15:00.000Z");
  assert.equal(L.minusWarnung(16.97, 75.37, "Kraftstoff"), "⚠️ Topf Kraftstoff rutscht damit ins Minus.");
  assert.equal(L.minusWarnung(80, 75.37, "Kraftstoff"), null);
  assert.ok(!/\d/.test(L.minusWarnung(1, 2, "X")!));
});

test("Claude-Ansprache, Verlauf, Freischaltung", () => {
  assert.equal(L.claudeAnsprache("Claude: Wie teile ich 150 € auf?"), "Wie teile ich 150 € auf?");
  assert.equal(L.claudeAnsprache("claude, gleich alle Konten ab"), "gleich alle Konten ab");
  assert.equal(L.claudeAnsprache("Rewe 12,40"), null);
  assert.equal(L.claudeAnsprache("Claudes Geschenk 20 €"), null);
  const jetzt = new Date("2026-12-23T17:00:00Z");
  const alt = [{ rolle: "user" as const, text: "a" }, { rolle: "assistant" as const, text: "b" }];
  assert.equal(L.verlaufFortsetzen(alt, "2026-12-23T16:50:00Z", jetzt, [{ rolle: "user", text: "c" }]).length, 3);
  assert.equal(L.verlaufFortsetzen(alt, "2026-12-23T15:00:00Z", jetzt, [{ rolle: "user", text: "c" }]).length, 1);
  assert.ok(L.freigeschaltet("2026-12-23T17:10:00Z", jetzt));
  assert.ok(!L.freigeschaltet("2026-12-23T16:59:00Z", jetzt));
  assert.ok(!L.freigeschaltet(null, jetzt));
});

test("Abgleich-Buchung und Aktionstexte", () => {
  assert.deepEqual(L.abgleichBuchung(528.79, 507.67, "zins"), { betrag: 21.12, typ: "zins" });
  assert.deepEqual(L.abgleichBuchung(500, 507.67, "zins"), { betrag: -7.67, typ: "abgleich" });
  assert.equal(L.abgleichBuchung(10, 10.001, "keine"), null);
  const t = L.aktionText({ art: "umbuchung", von_topf_id: "a", nach_topf_id: "b", betrag: 50, datum: "2026-12-23" },
    (id) => id.toUpperCase(), (id) => id, (id) => id);
  assert.equal(t, "🔁 50,00 €: A → B · 23.12.2026");
  assert.equal(L.kuerzen("x".repeat(5000)).length, 3900);
});
