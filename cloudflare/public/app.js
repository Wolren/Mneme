const fmt = (value) => value === null || value === undefined ? "" : Number(value).toLocaleString();
async function getJson(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}
async function loadStats() {
  const data = await getJson("/api/stats");
  const stats = document.getElementById("stats");
  stats.innerHTML = "";
  for (const [label, value] of [["Measurements", data.measurements], ["Primary", data.primary_measurements], ["Pooled", data.pooled_measurements], ["Canonical clusters", data.canonical_clusters]]) {
    const card = document.createElement("div");
    card.className = "stat";
    card.innerHTML = `<strong>${fmt(value)}</strong><span class="muted">${label}</span>`;
    stats.append(card);
  }
}
async function search(query) {
  const data = await getJson(`/api/substances?q=${encodeURIComponent(query)}&limit=50`);
  document.getElementById("result-count").textContent = `${data.count} substances`;
  const body = document.getElementById("substances");
  body.innerHTML = "";
  for (const item of data.substances) {
    const row = document.createElement("tr");
    row.className = "clickable";
    row.innerHTML = `<td>${item.name || item.id}</td><td>${item.cid || ""}</td><td>${fmt(item.canonical_count)}</td>`;
    row.addEventListener("click", () => showSubstance(item));
    body.append(row);
  }
}
async function showSubstance(item) {
  document.getElementById("detail").hidden = false;
  document.getElementById("detail-title").textContent = `${item.name || item.id} (${item.id})`;
  const [canonical, measurements] = await Promise.all([
    getJson(`/api/canonical?substance_id=${encodeURIComponent(item.id)}&limit=100`),
    getJson(`/api/measurements?substance_id=${encodeURIComponent(item.id)}&limit=100`),
  ]);
  const cbody = document.getElementById("canonical");
  cbody.innerHTML = "";
  for (const row of canonical.canonical) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${row.target_name || row.target_id} (${row.gene || ""})</td><td>${row.metric_type}</td><td>${row.pki_value === null ? "" : Number(row.pki_value).toFixed(2)}</td><td>${row.value_nm === null ? "" : fmt(row.value_nm)}</td><td>${row.study_count}</td>`;
    cbody.append(tr);
  }
  const mbody = document.getElementById("measurements");
  mbody.innerHTML = "";
  for (const row of measurements.measurements) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${row.target_name || row.target_id} (${row.gene || ""})</td><td>${row.metric_type}</td><td>${row.value_nm === null ? "" : fmt(row.value_nm)}</td><td>${row.source}</td><td><span class="pill">${row.evidence_tier}</span></td>`;
    mbody.append(tr);
  }
}
document.getElementById("search").addEventListener("submit", (event) => {
  event.preventDefault();
  search(document.getElementById("query").value.trim());
});
loadStats();
search("");
