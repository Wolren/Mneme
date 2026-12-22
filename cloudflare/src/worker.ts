interface Env {
  DB: D1Database;
  ASSETS: Fetcher;
}

interface StatsRow {
  n: number;
}

function json(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
    },
  });
}

function limitOf(url: URL, fallback = 100, max = 500): number {
  const raw = Number(url.searchParams.get("limit"));
  return Number.isFinite(raw) ? Math.max(1, Math.min(max, Math.trunc(raw))) : fallback;
}

function offsetOf(url: URL): number {
  const raw = Number(url.searchParams.get("offset"));
  return Number.isFinite(raw) ? Math.max(0, Math.trunc(raw)) : 0;
}

function textOf(url: URL, name: string): string {
  return (url.searchParams.get(name) || "").trim();
}

async function stats(env: Env) {
  const [total, pooled, canonical, substances, tiers, sources, targets, updated] = await Promise.all([
    env.DB.prepare("SELECT count(*) AS n FROM measurements").first<StatsRow>(),
    env.DB.prepare("SELECT count(*) AS n FROM measurements WHERE evidence_tier = 'pooled'").first<StatsRow>(),
    env.DB.prepare("SELECT count(*) AS n FROM canonical").first<StatsRow>(),
    env.DB.prepare("SELECT count(*) AS n FROM substances").first<StatsRow>(),
    env.DB.prepare(
      "SELECT evidence_tier, count(*) AS count FROM measurements GROUP BY evidence_tier ORDER BY evidence_tier",
    ).all(),
    env.DB.prepare(
      "SELECT source, evidence_tier, count(*) AS count FROM measurements GROUP BY source, evidence_tier ORDER BY evidence_tier, source",
    ).all(),
    env.DB.prepare(
      `SELECT m.target_id, t.gene, t.name AS target_name, count(*) AS count
       FROM measurements m LEFT JOIN targets t ON t.uniprot_id = m.target_id
       GROUP BY m.target_id, t.gene, t.name ORDER BY count DESC, m.target_id LIMIT 8`,
    ).all(),
    env.DB.prepare("SELECT max(updated_at) AS updated_at FROM measurements").first(),
  ]);
  const totalCount = total?.n ?? 0;
  const pooledCount = pooled?.n ?? 0;
  return {
    service: "MNEME",
    measurements: totalCount,
    primary_measurements: totalCount - pooledCount,
    pooled_measurements: pooledCount,
    substances: substances?.n ?? 0,
    canonical_clusters: canonical?.n ?? 0,
    tiers: tiers.results,
    sources: sources.results,
    top_targets: targets.results,
    updated_at: updated?.updated_at,
  };
}

async function substances(env: Env, url: URL) {
  const query = textOf(url, "q");
  const sort = textOf(url, "sort") === "name" ? "name" : "measurements";
  const limit = limitOf(url, 50, 200);
  const offset = offsetOf(url);
  const where = query
    ? `WHERE s.name LIKE ? OR s.id LIKE ? OR COALESCE(s.display_name, '') LIKE ?
       OR EXISTS (SELECT 1 FROM catalog_aliases a WHERE a.substance_id = s.id AND a.alias LIKE ?)`
    : "";
  const order = sort === "name" ? "s.name ASC" : "measurement_count DESC, s.name ASC";
  const sql = `SELECT s.id, COALESCE(s.display_name, s.name) AS name, s.cid, s.inchikey,
      (SELECT count(*) FROM canonical c WHERE c.substance_id = s.id) AS canonical_count,
      (SELECT count(*) FROM measurements m WHERE m.substance_id = s.id) AS measurement_count
    FROM substances s ${where} ORDER BY ${order} LIMIT ? OFFSET ?`;
  const countSql = `SELECT count(*) AS n FROM substances s ${where}`;
  const binds = query ? [`%${query}%`, `%${query}%`, `%${query}%`, `%${query}%`] : [];
  const [rows, total] = await Promise.all([
    (query ? env.DB.prepare(sql).bind(...binds, limit, offset) : env.DB.prepare(sql).bind(limit, offset)).all(),
    (query ? env.DB.prepare(countSql).bind(...binds) : env.DB.prepare(countSql)).first<StatsRow>(),
  ]);
  return {
    query,
    sort,
    total: total?.n ?? 0,
    count: rows.results.length,
    substances: rows.results,
  };
}

async function canonical(env: Env, url: URL) {
  const substance = textOf(url, "substance_id");
  if (!substance) return json({ error: "substance_id is required" }, 400);
  const metric = textOf(url, "metric");
  const target = textOf(url, "target");
  const limit = limitOf(url, 100, 500);
  const offset = offsetOf(url);
  const conditions = ["c.substance_id = ?"];
  const binds: unknown[] = [substance];
  if (metric) {
    conditions.push("c.metric_type = ?");
    binds.push(metric);
  }
  if (target) {
    conditions.push("(t.name LIKE ? OR t.gene LIKE ? OR c.target_id LIKE ?)");
    const pattern = `%${target}%`;
    binds.push(pattern, pattern, pattern);
  }
  const where = conditions.join(" AND ");
  const [rows, total] = await Promise.all([
    env.DB.prepare(
      `SELECT c.substance_id, COALESCE(s.display_name, s.name) AS substance_name, c.target_id, t.name AS target_name, t.gene,
        c.metric_type, c.action_type, c.signaling_pathway, c.species, c.value_nm, c.pki_value,
        c.relation, c.emax, c.tissue, c.effective_source, c.representative_source,
        c.representative_upstream, c.row_count, c.source_count, c.study_count, c.min_pki,
        c.max_pki, c.mean_pki, c.doi, c.pmid, c.representative_source_url
       FROM canonical c JOIN substances s ON s.id = c.substance_id
       LEFT JOIN targets t ON t.uniprot_id = c.target_id
       WHERE ${where} ORDER BY c.metric_type, c.target_id, c.representative_source LIMIT ? OFFSET ?`,
    ).bind(...binds, limit, offset).all(),
    env.DB.prepare(
      `SELECT count(*) AS n FROM canonical c LEFT JOIN targets t ON t.uniprot_id = c.target_id WHERE ${where}`,
    ).bind(...binds).first<StatsRow>(),
  ]);
  return json({
    substance_id: substance,
    total: total?.n ?? 0,
    count: rows.results.length,
    canonical: rows.results,
  });
}

async function measurements(env: Env, url: URL) {
  const substance = textOf(url, "substance_id");
  if (!substance) return json({ error: "substance_id is required" }, 400);
  const tier = textOf(url, "tier");
  if (tier && tier !== "primary" && tier !== "pooled") return json({ error: "tier must be primary or pooled" }, 400);
  const metric = textOf(url, "metric");
  const source = textOf(url, "source");
  const target = textOf(url, "target");
  const limit = limitOf(url, 100, 500);
  const offset = offsetOf(url);
  const conditions = ["m.substance_id = ?"];
  const binds: unknown[] = [substance];
  if (tier) {
    conditions.push("m.evidence_tier = ?");
    binds.push(tier);
  }
  if (metric) {
    conditions.push("m.metric_type = ?");
    binds.push(metric);
  }
  if (source) {
    conditions.push("m.source = ?");
    binds.push(source);
  }
  if (target) {
    conditions.push("(t.name LIKE ? OR t.gene LIKE ? OR m.target_id LIKE ?)");
    const pattern = `%${target}%`;
    binds.push(pattern, pattern, pattern);
  }
  const where = conditions.join(" AND ");
  const [rows, total] = await Promise.all([
    env.DB.prepare(
      `SELECT m.substance_id, COALESCE(s.display_name, s.name) AS substance_name, m.target_id, t.name AS target_name,
        t.gene, m.metric_type, m.relation, m.value_nm, m.pki_value, m.emax, m.action_type,
        m.signaling_pathway, m.species, m.tissue, m.source, m.upstream_source, m.evidence_tier,
        m.pmid, m.doi, m.source_url
       FROM measurements m JOIN substances s ON s.id = m.substance_id
       LEFT JOIN targets t ON t.uniprot_id = m.target_id
       WHERE ${where} ORDER BY m.metric_type, m.target_id, m.source LIMIT ? OFFSET ?`,
    ).bind(...binds, limit, offset).all(),
    env.DB.prepare(
      `SELECT count(*) AS n FROM measurements m LEFT JOIN targets t ON t.uniprot_id = m.target_id WHERE ${where}`,
    ).bind(...binds).first<StatsRow>(),
  ]);
  return json({
    substance_id: substance,
    total: total?.n ?? 0,
    count: rows.results.length,
    measurements: rows.results,
  });
}

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    const url = new URL(request.url);
    if (url.pathname === "/login" || url.pathname === "/logout") {
      return Response.redirect(`${url.origin}/`, 302);
    }
    try {
      if (url.pathname === "/api/stats") return json(await stats(env));
      if (url.pathname === "/api/substances") return json(await substances(env, url));
      if (url.pathname === "/api/canonical") return await canonical(env, url);
      if (url.pathname === "/api/measurements") return await measurements(env, url);
      if (url.pathname.startsWith("/api/")) return json({ error: "unknown action" }, 404);
      return env.ASSETS.fetch(request);
    } catch (error) {
      console.error("MNEME request failed", error);
      return json({ error: "request failed" }, 500);
    }
  },
};
