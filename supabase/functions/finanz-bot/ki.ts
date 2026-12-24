// Aufruf von Claude Haiku mit erzwungenem Werkzeug (strukturierte Antwort).
const ANTHROPIC_KEY = Deno.env.get("ANTHROPIC_API_KEY");
const MODELL = "claude-haiku-5-5";

export async function claude(system: string, inhalt: unknown[], werkzeug: Record<string, unknown>) {
  if (!ANTHROPIC_KEY) throw new Error("ANTHROPIC_API_KEY fehlt in den Supabase-Secrets.");
  const r = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: { "x-api-key": ANTHROPIC_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json" },
    body: JSON.stringify({
      model: MODELL, max_tokens: 2000, system, tools: [werkzeug],
      tool_choice: { type: "tool", name: werkzeug.name }, messages: [{ role: "user", content: inhalt }],
    }),
  });
  const data = await r.json();
  if (!r.ok) {
    const m: string = data?.error?.message ?? r.statusText;
    throw new Error(m.toLowerCase().includes("credit") ? "Kein Guthaben mehr bei Anthropic – bitte aufladen." : m);
  }
  const block = (data.content ?? []).find((b: { type: string }) => b.type === "tool_use");
  if (!block) throw new Error("Die KI hat nichts zurückgegeben.");
  return block.input;
}

export const MODELL_ASSISTENT = "claude-sonnet-5-5";

/** Freier Aufruf mit Werkzeugen (fuer den Assistenten): liefert die komplette Antwort. */
export async function claudeDialog(system: string, messages: unknown[], tools: unknown[], ohneWerkzeuge = false) {
  if (!ANTHROPIC_KEY) throw new Error("ANTHROPIC_API_KEY fehlt in den Supabase-Secrets.");
  const r = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: { "x-api-key": ANTHROPIC_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json" },
    body: JSON.stringify({ model: MODELL_ASSISTENT, max_tokens: 2500, system, tools, messages,
      ...(ohneWerkzeuge ? { tool_choice: { type: "none" } } : {}) }),
  });
  const data = await r.json();
  if (!r.ok) {
    const m: string = data?.error?.message ?? r.statusText;
    throw new Error(m.toLowerCase().includes("credit") ? "Kein Guthaben mehr bei Anthropic – bitte aufladen." : m);
  }
  return data as { content: { type: string; text?: string; id?: string; name?: string; input?: any }[]; stop_reason: string };
}
