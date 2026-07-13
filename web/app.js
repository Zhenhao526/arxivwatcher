const state = {
  configs: [],
  busy: false,
  lastData: null,
  schedulePrompt: "",
};

const $ = (id) => document.getElementById(id);

function refreshIcons() {
  if (window.lucide) window.lucide.createIcons({ attrs: { "stroke-width": 1.8 } });
}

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

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function compactNumber(value) {
  return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(Number(value || 0));
}

function formatWindow(hours) {
  if (Number(hours) === 24) return "24h";
  if (Number(hours) === 168) return "7d";
  if (Number(hours) === 720) return "30d";
  return `${hours}h`;
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await response.json();
  if (!response.ok || data.error) throw new Error(data.error || `HTTP ${response.status}`);
  return data;
}

async function copyText(value, successMessage) {
  await navigator.clipboard.writeText(value);
  setStatus(successMessage);
}

function populateConfigSelects(configs) {
  for (const id of ["dailyConfig", "searchConfig"]) {
    $(id).innerHTML = configs
      .map((config) => `<option value="${escapeHtml(config.name)}">${escapeHtml(config.label)}</option>`)
      .join("");
  }
  const preferred = configs.find((config) => config.name === "config.dft.toml") || configs[0];
  if (preferred) {
    $("dailyConfig").value = preferred.name;
    $("searchConfig").value = preferred.name;
  }
  renderTopicProfile();
}

function renderTopicProfile() {
  const config = state.configs.find((item) => item.name === $("dailyConfig").value) || state.configs[0];
  const target = $("topicProfile");
  if (!config) {
    target.innerHTML = "<p class='muted'>没有可用配置。</p>";
    return;
  }
  const topics = config.topics || [];
  const categories = [...new Set(topics.flatMap((topic) => topic.categories || []))];
  const keywords = [...new Set(topics.flatMap((topic) => topic.include_keywords || []))].slice(0, 12);
  target.innerHTML = `
    <div class="profile-heading">
      <strong>${escapeHtml(config.label)}</strong>
      <span>${topics.length} 个主题</span>
    </div>
    <div class="topic-chip-row">
      ${categories.map((category) => `<span class="chip category">${escapeHtml(category)}</span>`).join("")}
    </div>
    <div class="topic-chip-row">
      ${keywords.map((keyword) => `<span class="chip">${escapeHtml(keyword)}</span>`).join("")}
    </div>
  `;
}

const dimensionLabels = {
  relevance: "相关性",
  evidence: "证据",
  novelty: "创新",
  impact: "影响",
  reproducibility: "复现",
};

const verdictLabels = {
  "must-read": "优先阅读",
  read: "值得阅读",
  monitor: "持续关注",
  skip: "暂不优先",
};

const confidenceLabels = { high: "高置信", medium: "中置信", low: "低置信" };

function renderScoreBars(review) {
  return Object.entries(dimensionLabels)
    .map(([key, label]) => {
      const value = Number(review.scores[key] || 0);
      return `
        <div class="score-line">
          <span>${label}</span>
          <div class="score-track"><span style="width:${Math.max(0, Math.min(100, value))}%"></span></div>
          <strong>${Math.round(value)}</strong>
        </div>
      `;
    })
    .join("");
}

function renderReview(review) {
  const reasons = (review.recommendation_reasons || []).map((item) => `<li>${escapeHtml(item)}</li>`).join("");
  const concerns = (review.concerns || []).map((item) => `<li>${escapeHtml(item)}</li>`).join("");
  return `
    <div class="review-summary">
      <p class="contribution">${escapeHtml(review.contribution)}</p>
      <div class="score-grid">${renderScoreBars(review)}</div>
      <div class="evidence-columns">
        <div>
          <h4><i data-lucide="circle-check" aria-hidden="true"></i>推荐理由</h4>
          <ul>${reasons}</ul>
        </div>
        <div>
          <h4><i data-lucide="triangle-alert" aria-hidden="true"></i>主要疑点</h4>
          <ul>${concerns}</ul>
        </div>
      </div>
      <details class="review-details">
        <summary>查看 Agent 技术摘要</summary>
        <p><strong>证据：</strong>${escapeHtml(review.evidence_summary)}</p>
        <p><strong>创新比较：</strong>${escapeHtml(review.novelty_comparison)}</p>
        <p><strong>摘要：</strong>${escapeHtml(review.summary)}</p>
      </details>
    </div>
  `;
}

function feedbackButton(paper, value, icon, title) {
  const active = paper.feedback === value ? " active" : "";
  return `
    <button class="icon-btn compact${active}" type="button" data-feedback="${value}" data-arxiv-id="${escapeHtml(paper.arxiv_id)}" title="${title}" aria-label="${title}">
      <i data-lucide="${icon}" aria-hidden="true"></i>
    </button>
  `;
}

function renderPaper(paper, index) {
  const review = paper.review;
  const overall = review ? Number(review.scores?.overall || 0) : Number(paper.metadata_priority_score || 0);
  const scoreClass = review ? "agent" : "candidate";
  const scoreLabel = review ? "阅读优先级" : "候选分";
  const status = review
    ? `<span class="verdict ${escapeHtml(review.verdict)}">${escapeHtml(verdictLabels[review.verdict] || review.verdict)}</span>
       <span class="confidence">${escapeHtml(confidenceLabels[review.confidence] || review.confidence)}</span>`
    : `<span class="verdict pending">等待 Agent 评审</span>`;
  const authors = paper.authors.slice(0, 7).join(", ") + (paper.authors.length > 7 ? " et al." : "");
  const abstract = paper.abstract.length > 420 ? `${paper.abstract.slice(0, 420)}...` : paper.abstract;
  const keywords = (paper.keyword_matches || []).slice(0, 8);
  const prompt = `Use $arxiv-paper-radar to read and review arXiv:${paper.arxiv_id} in full text.`;

  return `
    <article class="paper-row" data-paper-id="${escapeHtml(paper.arxiv_id)}">
      <div class="paper-rank">${index + 1}</div>
      <div class="paper-content">
        <div class="paper-topline">
          <div class="paper-status">${status}</div>
          <span class="paper-date">${escapeHtml(paper.published.slice(0, 10))} · ${escapeHtml(paper.primary_category || "")}</span>
        </div>
        <h3>${escapeHtml(paper.title)}</h3>
        <p class="paper-authors">${escapeHtml(authors)}</p>
        <div class="topic-chip-row">
          ${keywords.map((keyword) => `<span class="chip">${escapeHtml(keyword)}</span>`).join("")}
        </div>
        ${review ? renderReview(review) : `<p class="paper-abstract">${escapeHtml(abstract)}</p>`}
        <div class="paper-footer">
          <div class="paper-links">
            <a href="${escapeHtml(paper.abs_url)}" target="_blank" rel="noreferrer"><i data-lucide="external-link" aria-hidden="true"></i>arXiv</a>
            <a href="${escapeHtml(paper.pdf_url)}" target="_blank" rel="noreferrer"><i data-lucide="file-text" aria-hidden="true"></i>PDF</a>
            <button class="text-btn" type="button" data-copy-prompt="${escapeHtml(prompt)}"><i data-lucide="bot" aria-hidden="true"></i>交给 Codex</button>
          </div>
          <div class="feedback-actions" aria-label="阅读反馈">
            ${feedbackButton(paper, "saved", "bookmark", "收藏")}
            ${feedbackButton(paper, "read", "check", "标记已读")}
            ${feedbackButton(paper, "hidden", "eye-off", "隐藏")}
          </div>
        </div>
      </div>
      <div class="paper-score ${scoreClass}">
        <strong>${Math.round(overall)}</strong>
        <span>${scoreLabel}</span>
        ${review ? `<small>${escapeHtml(review.review_mode === "full_text" ? "全文" : "摘要")}</small>` : `<small>作者先验 ${Math.round(Number(paper.author_prior_score || 0))}</small>`}
      </div>
    </article>
  `;
}

function renderResults(data) {
  state.lastData = data;
  $("candidateMetric").textContent = data.candidates_count;
  $("reviewedMetric").textContent = data.reviewed_count;
  $("shownMetric").textContent = data.reported_count;
  $("reportMetric").innerHTML = data.report_path
    ? `<a href="/report-viewer?path=${encodeURIComponent(data.report_path)}" target="_blank" rel="noreferrer" title="新标签打开报告"><i data-lucide="arrow-up-right" aria-hidden="true"></i>打开</a>`
    : "-";

  const papers = data.papers.filter((paper) => paper.feedback !== "hidden");
  $("results").innerHTML = papers.length
    ? papers.map(renderPaper).join("")
    : `<section class="empty-state"><i data-lucide="search-x" aria-hidden="true"></i><strong>没有命中论文</strong><span>调整领域、关键词或时间窗口后重试。</span></section>`;
  refreshIcons();
}

async function loadConfigs() {
  const data = await requestJson("/api/configs");
  state.configs = data.configs;
  populateConfigSelects(state.configs);
}

async function loadReports() {
  const data = await requestJson("/api/reports");
  $("reportsCount").textContent = data.reports.length;
  $("reportsList").innerHTML = data.reports.length
    ? data.reports.map((report) => `
        <a class="report-link" href="/report-viewer?path=${encodeURIComponent(report.relative_path)}" target="_blank" rel="noreferrer">
          <i data-lucide="file-chart-column" aria-hidden="true"></i>
          <span><strong>${escapeHtml(report.name)}</strong><small>${escapeHtml(report.modified)}</small></span>
          <i data-lucide="arrow-up-right" aria-hidden="true"></i>
        </a>
      `).join("")
    : `<section class="empty-state compact"><span>还没有报告。</span></section>`;
  refreshIcons();
}

async function runSearch() {
  if (state.busy) return;
  state.busy = true;
  $("searchBtn").disabled = true;
  setStatus("正在抓取 arXiv、生成候选分并加载已有 Agent 评审...");
  try {
    const payload = {
      config: $("searchConfig").value,
      query: $("queryInput").value,
      since_hours: Number($("searchSince").value),
      top_n: Number($("searchTopN").value),
      sort_by: $("searchSort").value,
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
    const data = await requestJson("/api/search", { method: "POST", body: JSON.stringify(payload) });
    renderResults(data);
    const reportUrl = `/report-viewer?path=${encodeURIComponent(data.report_path)}`;
    setStatusHtml(`完成：${data.candidates_count} 篇候选，${data.reviewed_count} 篇已有 Agent 评审。<a href="${reportUrl}" target="_blank" rel="noreferrer">新标签打开报告</a>`);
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
  $("scheduleBtn").disabled = true;
  $("scheduleResult").textContent = "正在生成...";
  try {
    const [hour, minute] = $("dailyTime").value.split(":").map(Number);
    const data = await requestJson("/api/schedule", {
      method: "POST",
      body: JSON.stringify({
        config: $("dailyConfig").value,
        hour,
        minute,
        since_hours: Number($("dailySince").value),
        top_n: Number($("dailyTopN").value),
      }),
    });
    state.schedulePrompt = data.codex_prompt;
    $("scheduleResult").innerHTML = `<strong>${escapeHtml(data.time)}</strong><span>${escapeHtml(data.label)}</span><small>Codex 全文评审 · launchd 元数据备用</small>`;
    $("copyScheduleBtn").classList.remove("hidden");
    refreshIcons();
  } catch (error) {
    $("scheduleResult").textContent = `生成失败：${error.message}`;
  } finally {
    $("scheduleBtn").disabled = false;
  }
}

async function updateFeedback(arxivId, feedback) {
  const current = state.lastData?.papers.find((paper) => paper.arxiv_id === arxivId);
  const next = current?.feedback === feedback ? "unread" : feedback;
  const data = await requestJson("/api/feedback", {
    method: "POST",
    body: JSON.stringify({ arxiv_id: arxivId, feedback: next }),
  });
  if (current) current.feedback = data.feedback;
  if (state.lastData) renderResults(state.lastData);
  setStatus(data.feedback === "unread" ? "已清除阅读标记。" : "阅读反馈已保存。 ");
}

function bindEvents() {
  $("searchBtn").addEventListener("click", runSearch);
  $("scheduleBtn").addEventListener("click", createSchedule);
  $("copyScheduleBtn").addEventListener("click", () => copyText(state.schedulePrompt, "Codex 定时任务提示已复制。"));
  $("refreshReportsBtn").addEventListener("click", loadReports);
  $("dailyConfig").addEventListener("change", renderTopicProfile);
  $("customEnabled").addEventListener("change", () => {
    const enabled = $("customEnabled").checked;
    $("searchConfig").disabled = enabled;
    if (enabled && !$("customName").value) $("customName").value = "custom-field";
  });
  $("queryInput").addEventListener("keydown", (event) => {
    if (event.key === "Enter") runSearch();
  });
  $("results").addEventListener("click", async (event) => {
    const feedbackButton = event.target.closest("[data-feedback]");
    if (feedbackButton) {
      try {
        await updateFeedback(feedbackButton.dataset.arxivId, feedbackButton.dataset.feedback);
      } catch (error) {
        setStatus(`保存反馈失败：${error.message}`, true);
      }
      return;
    }
    const promptButton = event.target.closest("[data-copy-prompt]");
    if (promptButton) await copyText(promptButton.dataset.copyPrompt, "论文评审提示已复制。");
  });
}

async function init() {
  bindEvents();
  refreshIcons();
  try {
    await Promise.all([loadConfigs(), loadReports()]);
    setStatus("准备就绪。未评审论文显示候选分，Agent 评审完成后自动显示内容评分。");
  } catch (error) {
    setStatus(`初始化失败：${error.message}`, true);
  }
}

init();
