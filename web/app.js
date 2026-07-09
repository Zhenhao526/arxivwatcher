const state = {
  configs: [],
  selectedConfig: null,
  busy: false,
};

const $ = (id) => document.getElementById(id);

function setStatus(message, error = false) {
  const el = $("status");
  el.textContent = message;
  el.classList.toggle("error", error);
}

function setStatusHtml(message, error = false) {
  const el = $("status");
  el.innerHTML = message;
  el.classList.toggle("error", error);
}

function formatWindow(hours) {
  if (Number(hours) === 24) return "24h";
  if (Number(hours) === 168) return "7d";
  if (Number(hours) === 720) return "30d";
  return `${hours}h`;
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function compactNumber(value) {
  const number = Number(value || 0);
  return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(number);
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await response.json();
  if (!response.ok || data.error) {
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  return data;
}

function populateConfigSelects(configs) {
  for (const id of ["dailyConfig", "searchConfig"]) {
    const select = $(id);
    select.innerHTML = configs
      .map((config) => `<option value="${escapeHtml(config.name)}">${escapeHtml(config.label)}</option>`)
      .join("");
  }
  const preferred = configs.find((config) => config.name === "config.dft.toml") || configs[0];
  if (preferred) {
    $("dailyConfig").value = preferred.name;
    $("searchConfig").value = preferred.name;
    state.selectedConfig = preferred;
  }
  renderTopicProfile();
}

function currentSearchConfig() {
  return state.configs.find((config) => config.name === $("searchConfig").value) || state.configs[0];
}

function renderTopicProfile() {
  const config = state.configs.find((item) => item.name === $("dailyConfig").value) || currentSearchConfig();
  const target = $("topicProfile");
  if (!config) {
    target.innerHTML = "<p class='muted'>没有可用配置。</p>";
    return;
  }
  const topics = config.topics || [];
  const categories = [...new Set(topics.flatMap((topic) => topic.categories || []))];
  const keywords = [...new Set(topics.flatMap((topic) => topic.include_keywords || []))].slice(0, 14);
  target.innerHTML = `
    <div>
      <strong>${escapeHtml(config.label)}</strong>
      <p class="paper-meta">${topics.map((topic) => escapeHtml(topic.name)).join(", ")}</p>
    </div>
    <div class="topic-chip-row">
      ${categories.map((cat) => `<span class="chip">${escapeHtml(cat)}</span>`).join("")}
    </div>
    <div class="topic-chip-row">
      ${keywords.map((kw) => `<span class="chip">${escapeHtml(kw)}</span>`).join("")}
    </div>
  `;
}

function renderResults(data) {
  $("candidateMetric").textContent = data.candidates_count;
  $("shownMetric").textContent = data.reported_count;
  $("windowMetric").textContent = formatWindow(data.since_hours);
  $("reportMetric").innerHTML = data.report_path
    ? `<a href="/report-viewer?path=${encodeURIComponent(data.report_path)}" target="_blank" rel="noreferrer">打开报告</a>`
    : "-";

  const results = $("results");
  if (!data.papers.length) {
    results.innerHTML = `<section class="status-box">没有命中论文。可以放宽关键词，或把窗口切到 7d/30d。</section>`;
    return;
  }
  results.innerHTML = data.papers
    .map((paper, index) => {
      const authors = paper.authors.slice(0, 8).join(", ") + (paper.authors.length > 8 ? " et al." : "");
      const date = paper.published.slice(0, 10);
      const abstract = paper.abstract.length > 360 ? `${paper.abstract.slice(0, 360)}...` : paper.abstract;
      const keywords = paper.keyword_matches && paper.keyword_matches.length
        ? paper.keyword_matches.map((kw) => `<span class="chip">${escapeHtml(kw)}</span>`).join("")
        : `<span class="chip">no keyword preview</span>`;
      return `
        <article class="paper-row">
          <div class="rank-badge">${index + 1}</div>
          <div class="paper-main">
            <h3>${escapeHtml(paper.title)}</h3>
            <p class="paper-meta">${escapeHtml(paper.arxiv_id)} · ${escapeHtml(date)} · ${escapeHtml(paper.primary_category || "")}</p>
            <p class="paper-authors">${escapeHtml(authors)}</p>
            <p class="paper-abstract">${escapeHtml(abstract)}</p>
            <div class="topic-chip-row">${keywords}</div>
          </div>
          <div class="paper-actions">
            <div class="score-box" title="所有作者引用量之和">${compactNumber(paper.author_citation_sum)}</div>
            <a href="${paper.abs_url}" target="_blank" rel="noreferrer">arXiv</a>
            <a href="${paper.pdf_url}" target="_blank" rel="noreferrer">PDF</a>
          </div>
        </article>
      `;
    })
    .join("");
}

async function loadConfigs() {
  const data = await requestJson("/api/configs");
  state.configs = data.configs;
  populateConfigSelects(state.configs);
}

async function loadReports() {
  const data = await requestJson("/api/reports");
  $("reportsCount").textContent = data.reports.length;
  const list = $("reportsList");
  if (!data.reports.length) {
    list.innerHTML = "<section class='status-box'>还没有报告。</section>";
    return;
  }
  list.innerHTML = data.reports
    .map((report) => {
      const url = `/report-viewer?path=${encodeURIComponent(report.relative_path)}`;
      return `
        <a class="report-link" href="${url}" target="_blank" rel="noreferrer">
          <strong>${escapeHtml(report.name)}</strong>
          <span>${escapeHtml(report.relative_path)} · ${escapeHtml(report.modified)}</span>
        </a>
      `;
    })
    .join("");
}

async function runSearch() {
  if (state.busy) return;
  state.busy = true;
  $("searchBtn").disabled = true;
  setStatus("正在抓取 arXiv 并查询作者指标。宽领域或 30d 窗口可能需要几分钟。");
  try {
    const payload = {
      config: $("searchConfig").value,
      query: $("queryInput").value,
      since_hours: Number($("searchSince").value),
      top_n: Number($("searchTopN").value),
    };
    if ($("customEnabled").checked) {
      payload.custom_topic = {
        enabled: true,
        name: $("customName").value,
        categories: $("customCategories").value,
        include_keywords: $("customKeywords").value,
        exclude_keywords: $("customExclude").value,
        min_keyword_matches: Number($("customMinMatches").value),
      };
    }
    const data = await requestJson("/api/search", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    renderResults(data);
    const reportUrl = `/report-viewer?path=${encodeURIComponent(data.report_path)}`;
    setStatusHtml(
      `完成：候选 ${data.candidates_count} 篇，展示 ${data.reported_count} 篇。<a href="${reportUrl}" target="_blank" rel="noreferrer">新标签打开报告</a>`
    );
    if ($("customEnabled").checked) {
      await loadConfigs();
      $("searchConfig").value = data.config;
      $("dailyConfig").value = data.config;
      renderTopicProfile();
    }
    await loadReports();
  } catch (error) {
    setStatus(`搜索失败：${error.message}`, true);
  } finally {
    state.busy = false;
    $("searchBtn").disabled = false;
  }
}

async function createSchedule() {
  if (state.busy) return;
  $("scheduleResult").textContent = "正在生成模板...";
  try {
    const [hour, minute] = $("dailyTime").value.split(":").map(Number);
    const payload = {
      config: $("dailyConfig").value,
      hour,
      minute,
      since_hours: Number($("dailySince").value),
      top_n: Number($("dailyTopN").value),
    };
    const data = await requestJson("/api/schedule", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    $("scheduleResult").innerHTML = `
      <strong>${escapeHtml(data.time)} · ${escapeHtml(data.label)}</strong><br />
      模板：${escapeHtml(data.plist_path)}<br />
      安装位置：${escapeHtml(data.install_path)}
    `;
  } catch (error) {
    $("scheduleResult").textContent = `生成失败：${error.message}`;
  }
}

function bindEvents() {
  $("searchBtn").addEventListener("click", runSearch);
  $("scheduleBtn").addEventListener("click", createSchedule);
  $("refreshReportsBtn").addEventListener("click", loadReports);
  $("dailyConfig").addEventListener("change", renderTopicProfile);
  $("searchConfig").addEventListener("change", renderTopicProfile);
  $("customEnabled").addEventListener("change", () => {
    const enabled = $("customEnabled").checked;
    $("searchConfig").disabled = enabled;
    if (enabled && !$("customName").value) {
      $("customName").value = "custom-field";
    }
  });
  $("queryInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter") runSearch();
  });
}

async function init() {
  bindEvents();
  try {
    await loadConfigs();
    await loadReports();
    setStatus("准备就绪。建议先用 24h / 5 篇做一次快速搜索。");
  } catch (error) {
    setStatus(`初始化失败：${error.message}`, true);
  }
}

init();
