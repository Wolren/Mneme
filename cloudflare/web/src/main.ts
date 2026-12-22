import "./style.css";

interface TierCount { evidence_tier: string; count: number; }
interface SourceCount { source: string; evidence_tier: string; count: number; }
interface TopTarget { target_id: string; gene: string | null; target_name: string | null; count: number; }
interface Stats {
  service: string;
  measurements: number;
  primary_measurements: number;
  pooled_measurements: number;
  substances: number;
  tiers: TierCount[];
  sources: SourceCount[];
  top_targets: TopTarget[];
  updated_at: string | null;
}
interface Substance {
  id: string;
  name: string | null;
  cid: number | null;
  inchikey: string | null;
  canonical_count: number;
  measurement_count: number;
}
interface SubstanceResponse { query: string; sort: string; total: number; count: number; substances: Substance[]; }
interface MeasurementRow {
  substance_id: string;
  target_id: string;
  target_name: string | null;
  gene: string | null;
  metric_type: string;
  relation: string | null;
  value_nm: number | null;
  pki_value: number | null;
  emax: number | null;
  action_type: string | null;
  signaling_pathway: string | null;
  species: string | null;
  tissue: string | null;
  source: string;
  upstream_source: string | null;
  evidence_tier: string;
  pmid: string | null;
  doi: string | null;
  source_url: string | null;
}
interface MeasurementsResponse { total: number; count: number; measurements: MeasurementRow[]; }

const state = {
  stats: null as Stats | null,
  query: "",
  sort: "measurements",
  substances: [] as Substance[],
  substanceTotal: 0,
  selected: null as Substance | null,
  metric: "",
  tier: "",
  source: "",
  target: "",
  limit: 100,
  total: 0,
  detailLoading: false,
};

const $ = <T extends HTMLElement>(id: string): T => {
  const element = document.getElementById(id);
  if (!element) throw new Error(`Missing #${id}`);
  return element as T;
};

function number(value: number | null | undefined, digits?: number): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "";
  return Number(value).toLocaleString(undefined, digits === undefined ? undefined : { maximumFractionDigits: digits });
}

async function getJson<T>(path: string, params: Record<string, string | number> = {}): Promise<T> {
  const url = new URL(path, window.location.origin);
  for (const [key, value] of Object.entries(params)) {
    if (value !== "" && value !== undefined) url.searchParams.set(key, String(value));
  }
  const response = await fetch(url);
  if (!response.ok) throw new Error(`Request failed: ${response.status}`);
  return response.json() as Promise<T>;
}

function cell(content?: string | Node, className?: string): HTMLTableCellElement {
  const td = document.createElement("td");
  if (className) td.className = className;
  if (content instanceof Node) td.append(content);
  else td.textContent = content ?? "";
  return td;
}

function targetCell(row: { target_id: string; target_name: string | null; gene: string | null }): HTMLTableCellElement {
  const wrap = document.createElement("div");
  wrap.className = "target-cell";
  const strong = document.createElement("strong");
  strong.textContent = row.target_name || row.target_id;
  const span = document.createElement("span");
  span.textContent = [row.gene, row.target_id].filter(Boolean).join(" · ");
  wrap.append(strong, span);
  return cell(wrap);
}

function studyLink(row: {
  doi: string | null;
  pmid: string | null;
  source_url?: string | null;
}): HTMLTableCellElement {
  const link = document.createElement("a");
  link.className = "study-link";
  link.target = "_blank";
  link.rel = "noreferrer";
  if (row.doi) {
    link.href = `https://doi.org/${row.doi}`;
    link.textContent = "DOI";
  } else if (row.pmid) {
    link.href = `https://pubmed.ncbi.nlm.nih.gov/${row.pmid}/`;
    link.textContent = `PMID ${row.pmid}`;
  } else if (row.source_url) {
    link.href = row.source_url;
    link.textContent = "Source";
  }
  return cell(link.childNodes.length ? link : "");
}

function renderStats(stats: Stats): void {
  state.stats = stats;
  const statsEl = $("stats");
  statsEl.innerHTML = "";
  for (const [label, value] of [
    ["Measurements", stats.measurements],
    ["Primary", stats.primary_measurements],
    ["Pooled", stats.pooled_measurements],
    ["Substances", stats.substances],
  ] as const) {
    const card = document.createElement("div");
    card.className = "stat";
    const strong = document.createElement("strong");
    strong.textContent = number(value) ?? "";
    const span = document.createElement("span");
    span.textContent = label;
    card.append(strong, span);
    statsEl.append(card);
  }
  const targetEl = $("top-targets");
  targetEl.innerHTML = "";
  for (const target of stats.top_targets) {
    const button = document.createElement("button");
    button.className = "chip";
    button.type = "button";
    button.textContent = target.gene || target.target_name || target.target_id;
    const count = document.createElement("span");
    count.textContent = number(target.count) ?? "";
    button.append(count);
    button.addEventListener("click", () => {
      state.target = target.gene || target.target_id;
      $<HTMLInputElement>("filter-target").value = state.target;
      if (state.selected) void loadDetail(true);
    });
    targetEl.append(button);
  }
  const sourceSelect = $<HTMLSelectElement>("filter-source");
  sourceSelect.innerHTML = '<option value="">All sources</option>';
  for (const source of stats.sources) {
    const option = document.createElement("option");
    option.value = source.source;
    option.textContent = `${source.source} (${source.evidence_tier})`;
    sourceSelect.append(option);
  }
}

function renderSubstances(): void {
  const list = $("substance-list");
  list.innerHTML = "";
  $("substance-total").textContent = `${number(state.substanceTotal)} total`;
  for (const item of state.substances) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `substance-item${state.selected?.id === item.id ? " active" : ""}`;
    button.setAttribute("role", "listitem");
    const name = document.createElement("span");
    name.className = "substance-name";
    name.textContent = item.name || item.id;
    const count = document.createElement("span");
    count.className = "substance-count";
    count.textContent = `${number(item.measurement_count)} measurements`;
    const id = document.createElement("span");
    id.className = "substance-id";
    id.textContent = [item.id, item.cid ? `CID ${item.cid}` : ""].filter(Boolean).join(" · ");
    button.append(name, count, id);
    button.addEventListener("click", () => void selectSubstance(item));
    list.append(button);
  }
  $<HTMLButtonElement>("more-substances").hidden = state.substances.length >= state.substanceTotal;
}

async function loadSubstances(append = false): Promise<void> {
  const offset = append ? state.substances.length : 0;
  const data = await getJson<SubstanceResponse>("/api/substances", {
    q: state.query,
    sort: state.sort,
    limit: 80,
    offset,
  });
  state.substanceTotal = data.total;
  state.substances = append ? [...state.substances, ...data.substances] : data.substances;
  renderSubstances();
  if (!state.selected && state.substances.length) void selectSubstance(state.substances[0]);
}

async function selectSubstance(item: Substance): Promise<void> {
  state.selected = item;
  state.metric = "";
  state.tier = "";
  state.source = "";
  state.target = "";
  state.limit = 100;
  $<HTMLSelectElement>("filter-metric").value = "";
  $<HTMLSelectElement>("filter-tier").value = "";
  $<HTMLSelectElement>("filter-source").value = "";
  $<HTMLInputElement>("filter-target").value = "";
  $("empty-state").hidden = true;
  $("detail-body").hidden = false;
  $("detail-id").textContent = item.id;
  $("detail-name").textContent = item.name || item.id;
  $("detail-meta").textContent = [item.cid ? `PubChem CID ${item.cid}` : "", item.inchikey || ""].filter(Boolean).join(" · ");
  const counts = $("detail-counts");
  counts.innerHTML = "";
  const box = document.createElement("div");
  box.className = "mini-stat";
  const strong = document.createElement("strong");
  strong.textContent = number(item.measurement_count) ?? "";
  const span = document.createElement("span");
  span.textContent = "source measurements";
  box.append(strong, span);
  counts.append(box);
  renderSubstances();
  await loadDetail(true);
}

function renderMeasurements(rows: MeasurementRow[]): void {
  const head = $("detail-head-row");
  head.innerHTML = "<tr><th>Target</th><th>Metric</th><th class=\"num\">Value nM</th><th class=\"num\">Emax %</th><th>Source</th><th>Tier</th><th>Species</th><th>Action</th><th>Pathway</th><th>Study</th></tr>";
  const body = $("detail-rows");
  body.innerHTML = "";
  for (const row of rows) {
    const tr = document.createElement("tr");
    const tier = document.createElement("span");
    tier.className = `pill ${row.evidence_tier}`;
    tier.textContent = row.evidence_tier;
    tr.append(
      targetCell(row),
      cell(row.metric_type),
      cell(row.value_nm === null ? "" : number(row.value_nm), "num"),
      cell(row.emax === null ? "" : number(row.emax), "num"),
      cell(row.source),
      cell(tier),
      cell(row.species || ""),
      cell(row.action_type || ""),
      cell(row.signaling_pathway || ""),
      studyLink(row),
    );
    body.append(tr);
  }
}

async function loadDetail(reset = false): Promise<void> {
  if (!state.selected) return;
  if (reset) state.limit = 100;
  state.detailLoading = true;
  $("detail-loading").hidden = false;
  try {
    const data = await getJson<MeasurementsResponse>("/api/measurements", {
      substance_id: state.selected.id,
      metric: state.metric,
      target: state.target,
      tier: state.tier,
      source: state.source,
      limit: state.limit,
      offset: 0,
    });
    state.total = data.total;
    renderMeasurements(data.measurements);
    $("detail-count").textContent = `${number(data.count)} of ${number(data.total)} source measurements`;
    const hasFilters = Boolean(state.metric || state.target || state.tier || state.source);
    $("clear-filters").hidden = !hasFilters;
    $("more-detail").hidden = state.limit >= state.total;
  } finally {
    state.detailLoading = false;
    $("detail-loading").hidden = true;
  }
}

function bindEvents(): void {
  let queryTimer = 0;
  $<HTMLInputElement>("substance-query").addEventListener("input", (event) => {
    state.query = (event.target as HTMLInputElement).value.trim();
    window.clearTimeout(queryTimer);
    queryTimer = window.setTimeout(() => void loadSubstances(), 180);
  });
  $<HTMLSelectElement>("substance-sort").addEventListener("change", (event) => {
    state.sort = (event.target as HTMLSelectElement).value;
    void loadSubstances();
  });
  $("more-substances").addEventListener("click", () => void loadSubstances(true));
  const metric = $<HTMLSelectElement>("filter-metric");
  const tier = $<HTMLSelectElement>("filter-tier");
  const source = $<HTMLSelectElement>("filter-source");
  const target = $<HTMLInputElement>("filter-target");
  let targetTimer = 0;
  metric.addEventListener("change", () => { state.metric = metric.value; void loadDetail(true); });
  tier.addEventListener("change", () => { state.tier = tier.value; void loadDetail(true); });
  source.addEventListener("change", () => { state.source = source.value; void loadDetail(true); });
  target.addEventListener("input", () => {
    state.target = target.value.trim();
    window.clearTimeout(targetTimer);
    targetTimer = window.setTimeout(() => void loadDetail(true), 220);
  });
  $("clear-filters").addEventListener("click", () => {
    state.metric = "";
    state.tier = "";
    state.source = "";
    state.target = "";
    metric.value = "";
    tier.value = "";
    source.value = "";
    target.value = "";
    void loadDetail(true);
  });
  $("more-detail").addEventListener("click", () => {
    state.limit += 100;
    void loadDetail();
  });
}

async function start(): Promise<void> {
  bindEvents();
  try {
    const stats = await getJson<Stats>("/api/stats");
    renderStats(stats);
    await loadSubstances();
  } catch (error) {
    console.error(error);
    $("empty-state").hidden = false;
    $("detail-body").hidden = true;
  }
}

void start();
