const encoder = new TextEncoder();

async function gateToken(env) {
  const key = await crypto.subtle.importKey(
    "raw",
    encoder.encode(env.MNEME_PASSWORD),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const signature = await crypto.subtle.sign("HMAC", key, encoder.encode("mneme-gate-v1"));
  return [...new Uint8Array(signature)].map((byte) => byte.toString(16).padStart(2, "0")).join("");
}

function cookieValue(request, name) {
  const cookie = request.headers.get("Cookie") || "";
  for (const part of cookie.split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return rest.join("=");
  }
  return "";
}

function json(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
  });
}

function loginPage(next, error = "") {
  const safeNext = next.startsWith("/") && !next.startsWith("//") ? next : "/";
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>MNEME login</title><link rel="stylesheet" href="/style.css"></head>
<body><main class="login"><h1>MNEME</h1>
<p class="muted">Enter the archive password to open the database.</p>
${error ? `<p class="error">${error}</p>` : ""}
<form method="post" action="/login"><input type="hidden" name="next" value="${safeNext}">
<label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password" required autofocus>
<button type="submit">Open</button></form></main></body></html>`;
}

async function handleLogin(request, env, url) {
  if (request.method === "GET") return new Response(loginPage(url.searchParams.get("next") || "/"), { headers: { "Content-Type": "text/html; charset=utf-8" } });
  if (request.method !== "POST") return new Response("Method not allowed", { status: 405 });
  const form = await request.formData();
  const next = String(form.get("next") || "/");
  if (String(form.get("password") || "") !== env.MNEME_PASSWORD) {
    return new Response(loginPage(next, "Incorrect password."), { status: 401, headers: { "Content-Type": "text/html; charset=utf-8" } });
  }
  const token = await gateToken(env);
  const secure = url.protocol === "https:" ? "; Secure" : "";
  const safeNext = next.startsWith("/") && !next.startsWith("//") ? next : "/";
  return new Response(null, {
    status: 303,
    headers: {
      Location: safeNext,
      "Set-Cookie": `mneme_gate=${token}; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000${secure}`,
    },
  });
}

async function authorized(request, env) {
  const expected = await gateToken(env);
  return cookieValue(request, "mneme_gate") === expected;
}

function limitOf(url, fallback, max) {
  const raw = Number(url.searchParams.get("limit"));
  if (!Number.isFinite(raw)) return fallback;
  return Math.max(1, Math.min(max, Math.trunc(raw)));
}

async function stats(env) {
  const [total, pooled, canonical, tiers, sources, updated] = await Promise.all([
    env.DB.prepare("SELECT count(*) AS n FROM measurements").first(),
    env.DB.prepare("SELECT count(*) AS n FROM measurements WHERE evidence_tier = 'pooled'").first(),
    env.DB.prepare("SELECT count(*) AS n FROM canonical").first(),
    env.DB.prepare("SELECT evidence_tier, count(*) AS count FROM measurements GROUP BY evidence_tier ORDER BY evidence_tier").all(),
    env.DB.prepare("SELECT source, evidence_tier, count(*) AS count FROM measurements GROUP BY source, evidence_tier ORDER BY evidence_tier, source").all(),
    env.DB.prepare("SELECT max(updated_at) AS updated_at FROM measurements").first(),
  ]);
  return {
    service: "MNEME",
    measurements: total.n,
    primary_measurements: total.n - pooled.n,
    pooled_measurements: pooled.n,
    canonical_clusters: canonical.n,
    tiers: tiers.results,
    sources: sources.results,
    updated_at: updated.updated_at,
  };
}

async function api(request, env, url) {
  const action = url.pathname.slice("/api/".length) || "stats";
  if (action === "stats") return json(await stats(env));

  if (action === "substances") {
    const query = (url.searchParams.get("q") || "").trim();
    const limit = limitOf(url, 50, 200);
    const sql = `SELECT s.id, s.name, s.cid, s.inchikey,
      (SELECT count(*) FROM canonical c WHERE c.substance_id = s.id) AS canonical_count
      FROM substances s
      ${query ? "WHERE s.name LIKE ? OR s.id LIKE ?" : ""}
      ORDER BY canonical_count DESC, s.name ASC LIMIT ?`;
    const statement = query
      ? env.DB.prepare(sql).bind(`%${query}%`, `%${query}%`, limit)
      : env.DB.prepare(sql).bind(limit);
    const rows = await statement.all();
    return json({ query, count: rows.results.length, substances: rows.results });
  }

  if (action === "canonical" || action === "measurements") {
    const substance = (url.searchParams.get("substance_id") || "").trim();
    if (!substance) return json({ error: "substance_id is required" }, 400);
    const limit = limitOf(url, 100, 500);
    if (action === "canonical") {
      const rows = await env.DB.prepare(
        `SELECT c.substance_id, s.name AS substance_name, c.target_id, t.name AS target_name, t.gene,
          c.metric_type, c.action_type, c.signaling_pathway, c.species, c.value_nm, c.pki_value,
          c.relation, c.emax, c.tissue, c.effective_source, c.representative_source,
          c.representative_upstream, c.row_count, c.source_count, c.study_count, c.min_pki,
          c.max_pki, c.mean_pki, c.doi, c.pmid, c.representative_source_url
         FROM canonical c JOIN substances s ON s.id = c.substance_id
         LEFT JOIN targets t ON t.uniprot_id = c.target_id
         WHERE c.substance_id = ? ORDER BY c.metric_type, c.target_id, c.representative_source LIMIT ?`,
      ).bind(substance, limit).all();
      return json({ substance_id: substance, count: rows.results.length, canonical: rows.results });
    }
    const tier = (url.searchParams.get("tier") || "").trim();
    if (tier && tier !== "primary" && tier !== "pooled") return json({ error: "tier must be primary or pooled" }, 400);
    const sql = `SELECT m.substance_id, s.name AS substance_name, m.target_id, t.name AS target_name,
        t.gene, m.metric_type, m.relation, m.value_nm, m.pki_value, m.emax, m.action_type,
        m.signaling_pathway, m.species, m.tissue, m.source, m.upstream_source, m.evidence_tier,
        m.pmid, m.doi, m.source_url
      FROM measurements m JOIN substances s ON s.id = m.substance_id
      LEFT JOIN targets t ON t.uniprot_id = m.target_id
      WHERE m.substance_id = ? ${tier ? "AND m.evidence_tier = ?" : ""}
      ORDER BY m.metric_type, m.target_id, m.source LIMIT ?`;
    const statement = tier
      ? env.DB.prepare(sql).bind(substance, tier, limit)
      : env.DB.prepare(sql).bind(substance, limit);
    const rows = await statement.all();
    return json({ substance_id: substance, count: rows.results.length, measurements: rows.results });
  }

  return json({ error: "unknown action", actions: ["stats", "substances", "canonical", "measurements"] }, 404);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/login") return handleLogin(request, env, url);
    if (url.pathname === "/logout") {
      return new Response(null, {
        status: 303,
        headers: { Location: "/login", "Set-Cookie": "mneme_gate=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0" },
      });
    }
    if (!(await authorized(request, env))) {
      if (url.pathname.startsWith("/api/")) return json({ error: "authentication required" }, 401);
      return Response.redirect(`${url.origin}/login?next=${encodeURIComponent(url.pathname + url.search)}`, 302);
    }
    if (url.pathname.startsWith("/api/")) return api(request, env, url);
    return env.ASSETS.fetch(request);
  },
};
