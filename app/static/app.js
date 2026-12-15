/**
 * FilterMyJob — İstemci Uygulaması (XSS Korumalı DOM, 4 Ekran Durumu, Debounce Koruması)
 */

const SCOPE_LABELS = {
  local_office: "Hedef Şehir Ofis",
  local_hybrid: "Hedef Şehir Hybrid",
  tr_remote: "TR Remote",
  global_remote: "Global Remote",
  tr_hybrid: "TR Hybrid",
  global_hybrid: "Yurt Dışı Hybrid",
  needs_review: "İnceleme Gerekli",
  rejected_location: "Kapsam Dışı",
};

const SOURCE_LABELS = {
  linkedin: "LinkedIn",
  indeed: "Indeed",
  himalayas: "Himalayas",
  remotive: "Remotive",
  arbeitnow: "Arbeitnow",
  manual: "Manuel",
};

const STATUS_LABELS = {
  new: "Yeni",
  saved: "Kaydedildi",
  applied: "Başvuruldu",
  reviewed: "İncelendi",
  hidden: "Gizlendi",
};

const state = {
  jobs: [],
  counts: {},
  selectedJobId: null,
  activeProfile: null,
  loadingJobs: true,
  errorJobs: "",
  scanPollTimer: null,
  lastActionLock: {},
  filters: {
    scope: "sana_uygun_new",
    status: "all_active",
    source: "all",
    fetched_within: "all",
    min_score: 0,
    hide_visa_restricted: false,
    q: "",
    sort: "score_desc",
  },
};

function formatFetchedTime(isoStr) {
  if (!isoStr) return "";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return String(isoStr).slice(0, 16);
  const dd = String(d.getDate()).padStart(2, "0");
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const min = String(d.getMinutes()).padStart(2, "0");
  return `${dd}.${mm} ${hh}:${min}`;
}

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null && text !== "") {
    node.textContent = String(text);
  }
  return node;
}

function scoreTierClass(score) {
  if (score === null || score === undefined) return "tier-mid";
  if (score >= 75) return "tier-high";
  if (score >= 50) return "tier-mid";
  return "tier-low";
}

function debounceGuard(key, ms = 350) {
  const now = Date.now();
  const prev = state.lastActionLock[key] || 0;
  if (now - prev < ms) return false;
  state.lastActionLock[key] = now;
  return true;
}

async function apiFetch(url, options = {}) {
  const response = await fetch(url, options);
  const contentType = response.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await response.json() : null;
  if (!response.ok) {
    const msg = (data && data.detail) || `Sunucu hatası (${response.status})`;
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return data;
}

function showBanner(text, variant = "info", retryFn = null) {
  const banner = document.getElementById("status-banner");
  const textEl = document.getElementById("status-banner-text");
  const retryBtn = document.getElementById("btn-banner-retry");

  banner.className = `status-banner ${variant === "error" ? "is-error" : variant === "warning" ? "is-warning" : variant === "success" ? "is-success" : ""}`;
  textEl.textContent = text;
  if (retryFn) {
    retryBtn.classList.remove("hidden");
    retryBtn.onclick = retryFn;
  } else {
    retryBtn.classList.add("hidden");
    retryBtn.onclick = null;
  }
}

function hideBanner() {
  document.getElementById("status-banner").classList.add("hidden");
}

let resetConfirmTimer = null;

function resetResetButtonState() {
  if (resetConfirmTimer) {
    clearTimeout(resetConfirmTimer);
    resetConfirmTimer = null;
  }
  const btn = document.getElementById("btn-reset-profile");
  if (!btn) return;
  btn.dataset.confirm = "";
  btn.className = "btn btn-danger-outline";
  btn.textContent = "Profili ve Verileri Sıfırla";
}

function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}

function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
  if (id === "modal-profile") resetResetButtonState();
}

function updateMetrics() {
  const c = state.counts || {};
  document.getElementById("stat-sana-uygun-new").textContent = String(c.sana_uygun_new ?? 0);
  document.getElementById("stat-sana-uygun").textContent = String(c.sana_uygun ?? 0);
  document.getElementById("stat-all-fetched").textContent = String(c.all_fetched ?? 0);
  document.getElementById("stat-pending-ai").textContent = String(c.pending_ai ?? 0);
  document.getElementById("stat-local-cities").textContent = String(c.local_cities ?? 0);
  document.getElementById("stat-tracked").textContent = `${c.saved ?? 0} / ${c.applied ?? 0}`;
  document.getElementById("stat-rejected").textContent = String(c.rejected ?? 0);
}

function safeExternalUrl(raw) {
  if (!raw || typeof raw !== "string") return "";
  const trimmed = raw.trim();
  return /^https?:\/\//i.test(trimmed) ? trimmed : "";
}

function renderLoadingSkeletons() {
  const container = document.getElementById("jobs-list");
  container.replaceChildren();
  for (let i = 0; i < 6; i += 1) {
    const row = el("div", "skeleton-row");
    row.appendChild(el("div", "skeleton-line w-70"));
    row.appendChild(el("div", "skeleton-line w-45"));
    row.appendChild(el("div", "skeleton-line w-30"));
    container.appendChild(row);
  }

  const dossier = document.getElementById("dossier-content");
  dossier.replaceChildren();
  for (let i = 0; i < 3; i += 1) {
    const block = el("div", "skeleton-row");
    block.appendChild(el("div", "skeleton-line w-45"));
    block.appendChild(el("div", "skeleton-line w-70"));
    dossier.appendChild(block);
  }
}

function renderJobsList() {
  const container = document.getElementById("jobs-list");
  const countLabel = document.getElementById("list-count-label");

  if (state.loadingJobs) {
    renderLoadingSkeletons();
    countLabel.textContent = "Yükleniyor...";
    return;
  }

  if (state.errorJobs) {
    container.replaceChildren();
    const box = el("div", "state-panel");
    box.setAttribute("role", "alert");
    box.appendChild(el("h2", "", "İlanlar yüklenemedi"));
    box.appendChild(el("p", "", state.errorJobs));
    const retry = el("button", "btn btn-primary", "Tekrar Dene");
    retry.type = "button";
    retry.addEventListener("click", () => loadJobs());
    box.appendChild(retry);
    container.appendChild(box);
    countLabel.textContent = "Hata";
    const dossier = document.getElementById("dossier-content");
    dossier.replaceChildren();
    const info = el("div", "state-panel");
    info.appendChild(el("h2", "", "Bağlantı bekleniyor"));
    info.appendChild(el("p", "", "İlan listesi yeniden yüklendiğinde detay dosyası burada açılacaktır."));
    dossier.appendChild(info);
    return;
  }

  countLabel.textContent = `${state.jobs.length} ilan`;

  if (state.jobs.length === 0) {
    container.replaceChildren();
    const box = el("div", "state-panel");
    if (!state.activeProfile) {
      box.appendChild(el("h2", "", "Başlamak için Aday Profilini oluştur"));
      box.appendChild(
        el(
          "p",
          "",
          "Antigravity (/kurulum) veya buradaki formla beceri ve deneyim profilini kaydettiğinde ilanlar buna göre değerlendirilir."
        )
      );
      const cta = el("button", "btn btn-primary", "Aday Profilini Aç");
      cta.type = "button";
      cta.addEventListener("click", () => openModal("modal-profile"));
      box.appendChild(cta);
    } else {
      box.appendChild(el("h2", "", "Bu filtreyle eşleşen ilan yok"));
      box.appendChild(
        el(
          "p",
          "",
          "Yeni ilanları çekmek için 'İlanları Tara' butonunu kullanabilir veya seçili filtreleri sıfırlayabilirsin."
        )
      );
      const row = el("div", "dossier-actions");
      const resetBtn = el("button", "btn btn-secondary", "Filtreleri Sıfırla");
      resetBtn.type = "button";
      resetBtn.addEventListener("click", resetFilters);
      const scanBtn = el("button", "btn btn-primary", "İlanları Tara");
      scanBtn.type = "button";
      scanBtn.addEventListener("click", () => triggerScan());
      row.append(resetBtn, scanBtn);
      box.appendChild(row);
    }
    container.appendChild(box);
    renderDossier();
    return;
  }

  if (!state.selectedJobId || !state.jobs.some((j) => j.id === state.selectedJobId)) {
    state.selectedJobId = state.jobs[0].id;
  }

  const fragment = document.createDocumentFragment();
  for (const job of state.jobs) {
    const isSelected = job.id === state.selectedJobId;
    const btn = el("button", `job-row${isSelected ? " active" : ""}`);
    btn.type = "button";
    btn.dataset.jobId = String(job.id);

    const score = job.fit_score;
    const tier = scoreTierClass(score);

    // İmza Görsel Detay: Dikey Uyum Cetveli
    const rail = el("span", "fit-rail");
    const railFill = el("span", `fit-rail-fill ${tier}`);
    railFill.style.height = `${score !== null && score !== undefined ? Math.max(12, score) : 18}%`;
    rail.appendChild(railFill);
    btn.appendChild(rail);

    const main = el("div", "job-row-main");
    const top = el("div", "job-row-top");
    const titleWrap = el("div");
    titleWrap.appendChild(el("div", "job-row-title", job.title));
    titleWrap.appendChild(
      el(
        "div",
        "job-row-company",
        `${job.company}${job.location_raw ? ` · ${job.location_raw}` : ""}`
      )
    );
    top.appendChild(titleWrap);

    const scoreText = score !== null && score !== undefined ? `${score}/100` : "Bekliyor";
    top.appendChild(el("span", `score-pill ${tier}`, scoreText));
    main.appendChild(top);

    const badges = el("div", "job-row-badges");
    badges.appendChild(
      el("span", "badge badge-accent", SCOPE_LABELS[job.scope_category] || job.scope_category)
    );
    badges.appendChild(el("span", "badge badge-neutral", SOURCE_LABELS[job.source] || job.source));
    if (job.is_rejected) {
      badges.appendChild(el("span", "badge badge-danger", "Elendi"));
    } else if (job.is_recommended && job.fit_score !== null && job.fit_score !== undefined) {
      badges.appendChild(el("span", "badge badge-success", "Sana Uygun"));
    }
    if (job.user_status !== "new") {
      const statusBadgeCls = job.user_status === "reviewed" ? "badge-neutral" : "badge-success";
      badges.appendChild(
        el("span", `badge ${statusBadgeCls}`, STATUS_LABELS[job.user_status] || job.user_status)
      );
    }
    if (job.visa_or_relocation_flag) {
      badges.appendChild(el("span", "badge badge-warning", "Kısıt Uyarısı"));
    }
    main.appendChild(badges);

    btn.appendChild(main);
    btn.addEventListener("click", () => {
      state.selectedJobId = job.id;
      document.getElementById("workbench").classList.add("mobile-detail-open");
      document.body.classList.add("mobile-detail-open");
      window.scrollTo({ top: 0, behavior: "instant" });
      renderJobsList();
      renderDossier();
    });
    fragment.appendChild(btn);
  }
  container.replaceChildren(fragment);
  renderDossier();
}

function renderDossier() {
  const container = document.getElementById("dossier-content");
  container.replaceChildren();

  const job = state.jobs.find((j) => j.id === state.selectedJobId);
  if (!job) {
    const empty = el("div", "state-panel");
    empty.appendChild(el("h2", "", "İncelemek için soldan bir ilan seç"));
    empty.appendChild(
      el(
        "p",
        "",
        "Seçilen ilanın profil uyum analizi, eşleşen veya eksik becerileri, çalışma şekli doğrulaması ve başvuru takibi burada görünür."
      )
    );
    container.appendChild(empty);
    return;
  }

  // Başlık bölümü
  const header = el("div", "dossier-header");
  const titleRow = el("div", "dossier-title-row");
  const titleBlock = el("div");
  titleBlock.appendChild(el("h2", "dossier-title", job.title));

  const metaParts = [job.company];
  if (job.location_raw) metaParts.push(job.location_raw);
  if (job.salary_raw) metaParts.push(job.salary_raw);
  titleBlock.appendChild(el("div", "dossier-meta", metaParts.join(" · ")));
  titleRow.appendChild(titleBlock);

  const tier = scoreTierClass(job.fit_score);
  const scoreLabel =
    job.fit_score !== null && job.fit_score !== undefined
      ? `${job.fit_score}/100 · ${job.hire_probability_label}`
      : "Puan Bekleniyor";
  titleRow.appendChild(el("span", `score-pill ${tier}`, scoreLabel));
  header.appendChild(titleRow);

  const badgeRow = el("div", "job-row-badges");
  badgeRow.appendChild(
    el("span", "badge badge-accent", SCOPE_LABELS[job.scope_category] || job.scope_category)
  );
  badgeRow.appendChild(el("span", "badge", SOURCE_LABELS[job.source] || job.source));
  if (job.scoring_engine) {
    const isAi = job.scoring_engine === "antigravity";
    badgeRow.appendChild(
      el(
        "span",
        `badge ${isAi ? "badge-accent" : "badge-neutral"}`,
        isAi ? "Antigravity Onaylı" : "Profil Ön Eşleşmesi"
      )
    );
  }
  if (job.posted_at) {
    badgeRow.appendChild(el("span", "badge badge-neutral mono", `İlan: ${job.posted_at.slice(0, 10)}`));
  }
  if (job.fetched_at) {
    badgeRow.appendChild(el("span", "badge badge-neutral mono", `Çekildi: ${formatFetchedTime(job.fetched_at)}`));
  }
  header.appendChild(badgeRow);

  // Aksiyon butonları
  const actions = el("div", "dossier-actions");
  const safeUrl = safeExternalUrl(job.apply_url) || safeExternalUrl(job.url);
  if (safeUrl) {
    const link = el("a", "btn btn-primary", "İlana Git");
    link.href = safeUrl;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    actions.appendChild(link);
  }

  for (const [statusKey, label, tip] of [
    [
      "saved",
      job.user_status === "saved" ? "Kaydedildi" : "Kaydet",
      "Kaydedilenlere ekler ve İşlemsiz kuyruğundan düşürür (tekrar tıklayınca geri alınır).",
    ],
    [
      "applied",
      job.user_status === "applied" ? "Başvuruldu" : "Başvurdum",
      "Başvurulanlara ekler ve İşlemsiz kuyruğundan düşürür (tekrar tıklayınca geri alınır).",
    ],
    [
      "reviewed",
      job.user_status === "reviewed" ? "İncelendi" : "Geç",
      "Yalnız İşlemsiz listesinden düşürür; normal Sana Uygun sekmesinde kalır (tekrar tıklayınca geri alınır).",
    ],
    [
      "hidden",
      job.user_status === "hidden" ? "Gizlendi" : "Gizle",
      "İlanı hem İşlemsiz'den hem normal Sana Uygun listesinden kalıcı olarak gizler.",
    ],
  ]) {
    const isActive = job.user_status === statusKey;
    const nextStatus = isActive ? "new" : statusKey;
    const btn = el("button", `btn ${isActive ? "btn-primary" : "btn-secondary"}`, label);
    btn.type = "button";
    btn.title = tip;
    btn.addEventListener("click", () => updateJobStatus(job.id, nextStatus));
    actions.appendChild(btn);
  }
  header.appendChild(actions);
  container.appendChild(header);

  // Elenme nedeni veya kısıt / vize / hibrit uyarısı
  if (job.is_rejected && job.rejection_reason) {
    container.appendChild(el("div", "callout-danger", `Elenme Nedeni: ${job.rejection_reason}`));
  }
  if (job.visa_or_relocation_flag && job.visa_note) {
    container.appendChild(el("div", "callout-warning", job.visa_note));
  }

  // Profil Uyum Özeti ve İhtimal Ölçeri
  const fitSection = el("section", "dossier-section");
  fitSection.appendChild(el("h2", "", "Profil Uyumu ve İşe Alınma İhtimali"));
  const meter = el("div", "fit-meter-bar");
  const fill = el("div", `fit-meter-fill ${tier}`);
  fill.style.width = `${job.fit_score ?? 0}%`;
  meter.appendChild(fill);
  fitSection.appendChild(meter);
  fitSection.appendChild(
    el(
      "p",
      "",
      job.fit_summary ||
        "Bu ilan henüz puanlanmadı. Aday Profili kaydederek veya Antigravity üzerinden '/ilan-degerlendir' diyerek puanlayabilirsin."
    )
  );
  if (job.risk_note) {
    fitSection.appendChild(el("p", "job-row-company", `Dikkat edilecek nokta: ${job.risk_note}`));
  }

  const skillCols = el("div", "skills-columns");
  const matchedGroup = el("div", "skills-group");
  matchedGroup.appendChild(el("h3", "", "Profil ile Eşleşen Beceriler"));
  const matchedWrap = el("div", "chip-list");
  if (job.matched_skills && job.matched_skills.length > 0) {
    for (const s of job.matched_skills) {
      matchedWrap.appendChild(el("span", "skill-chip matched", s));
    }
  } else {
    matchedWrap.appendChild(el("span", "badge badge-neutral", "Doğrudan beceri etiketi yok"));
  }
  matchedGroup.appendChild(matchedWrap);

  const missingGroup = el("div", "skills-group");
  missingGroup.appendChild(el("h3", "", "İlanda Öne Çıkan Eksikler"));
  const missingWrap = el("div", "chip-list");
  if (job.missing_skills && job.missing_skills.length > 0) {
    for (const s of job.missing_skills) {
      missingWrap.appendChild(el("span", "skill-chip missing", s));
    }
  } else {
    missingWrap.appendChild(el("span", "badge badge-success", "Belirgin eksik tespit edilmedi"));
  }
  missingGroup.appendChild(missingWrap);
  skillCols.append(matchedGroup, missingGroup);
  fitSection.appendChild(skillCols);
  container.appendChild(fitSection);

  // Kişisel Başvuru Notu
  const notesSection = el("section", "dossier-section");
  notesSection.appendChild(el("h2", "", "Başvuru Notların"));
  const notesRow = el("div", "notes-row");
  const notesArea = el("textarea");
  notesArea.maxLength = 5000;
  notesArea.placeholder = "Görüşme tarihi, maaş beklentisi veya gönderilen CV sürümü...";
  notesArea.value = job.user_notes || "";
  const saveNoteBtn = el("button", "btn btn-secondary", "Notu Kaydet");
  saveNoteBtn.type = "button";
  saveNoteBtn.addEventListener("click", () =>
    updateJobStatus(job.id, job.user_status, notesArea.value)
  );
  notesRow.append(notesArea, saveNoteBtn);
  notesSection.appendChild(notesRow);
  container.appendChild(notesSection);

  // İlan Açıklaması (XSS Güvenli textContent)
  const descSection = el("section", "dossier-section");
  descSection.appendChild(el("h2", "", "İlan Detayı"));
  descSection.appendChild(
    el("div", "description-text", job.description || "Kaynak özet açıklaması sağlamadı.")
  );
  container.appendChild(descSection);
}

async function loadProfile() {
  const data = await apiFetch("/api/profile");
  state.activeProfile = data.active ? data.profile : null;
  const label = document.getElementById("profile-button-label");
  const box = document.getElementById("active-profile-summary");

  if (state.activeProfile) {
    const p = state.activeProfile;
    label.textContent = `Profil: ${p.full_name}`;
    box.classList.remove("hidden");
    box.replaceChildren();
    box.appendChild(el("strong", "", `${p.full_name} · ${p.headline}`));
    box.appendChild(
      el(
        "span",
        "",
        `${p.seniority_level}${p.experience_years !== null ? ` (${p.experience_years} yıl deneyim)` : ""} — ${p.summary || ""}`
      )
    );
    const skillsLine = el("div", "chip-list");
    for (const sk of (p.primary_skills || []).slice(0, 8)) {
      skillsLine.appendChild(el("span", "skill-chip matched", sk));
    }
    box.appendChild(skillsLine);

    document.getElementById("prof-full-name").value = p.full_name || "";
    document.getElementById("prof-headline").value = p.headline || "";
    document.getElementById("prof-exp-years").value = String(p.experience_years ?? 1);
    document.getElementById("prof-seniority").value = p.seniority_level || "Junior";
    document.getElementById("prof-education").value = p.education || "";
    document.getElementById("prof-target-titles").value = (p.target_titles || []).join(", ");
    document.getElementById("prof-primary-skills").value = (p.primary_skills || []).join(", ");
    document.getElementById("prof-secondary-skills").value = (p.secondary_skills || []).join(", ");
    document.getElementById("prof-exclude-signals").value = (p.exclude_signals || []).join(", ");
    document.getElementById("prof-summary").value = p.summary || "";
  } else {
    label.textContent = "Aday Profili";
    box.classList.add("hidden");
    document.getElementById("form-profile").reset();
  }
  resetResetButtonState();
}

async function loadSettings() {
  const data = await apiFetch("/api/settings");
  const cities = data.office_cities || [];
  document.getElementById("set-keywords").value = (data.keywords || []).join(", ");
  document.getElementById("set-office-cities").value = cities.join(", ");
  document.getElementById("set-local-days").value = String(data.local_days || 30);
  document.getElementById("set-tr-days").value = String(data.tr_days || 30);
  document.getElementById("set-global-days").value = String(data.global_days || 30);
  document.getElementById("set-max-results").value = String(data.max_results_per_query || 25);
  document.getElementById("set-only-target-cities").checked = Boolean(
    data.only_target_cities_in_office
  );
  document.getElementById("set-include-hybrid").checked = Boolean(data.include_hybrid);
  document.getElementById("set-include-global-remote").checked = Boolean(data.include_global_remote);

  const subEl = document.getElementById("topbar-subtitle");
  if (subEl) {
    subEl.textContent = cities.length
      ? `${cities.join(", ")} Ofis · TR & Global Remote / Hybrid`
      : "TR & Global Remote / Hybrid (Hedef şehir seçilmedi)";
  }

  for (const cb of document.querySelectorAll('input[name="sources"]')) {
    cb.checked = (data.sources || []).includes(cb.value);
  }
  updateMetrics();
}

async function loadJobs() {
  state.loadingJobs = true;
  state.errorJobs = "";
  renderJobsList();

  const params = new URLSearchParams({
    scope: state.filters.scope,
    status: state.filters.status,
    source: state.filters.source,
    fetched_within: state.filters.fetched_within,
    min_score: String(state.filters.min_score),
    hide_visa_restricted: String(state.filters.hide_visa_restricted),
    q: state.filters.q,
    sort: state.filters.sort,
    limit: "100",
  });

  try {
    const data = await apiFetch(`/api/jobs?${params.toString()}`);
    state.jobs = data.items || [];
    state.counts = data.counts || {};
    state.loadingJobs = false;
    updateMetrics();
    renderJobsList();
  } catch (err) {
    state.loadingJobs = false;
    state.errorJobs = err.message;
    renderJobsList();
  }
}

async function updateJobStatus(jobId, newStatus, notes = null) {
  if (!debounceGuard(`status-${jobId}`, 300)) return;
  try {
    const body = { user_status: newStatus };
    if (notes !== null) body.user_notes = notes;
    const updated = await apiFetch(`/api/jobs/${jobId}/status`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const idx = state.jobs.findIndex((j) => j.id === jobId);
    if (idx !== -1) {
      const removedFromNewQueue = state.filters.scope === "sana_uygun_new" && newStatus !== "new";
      const removedByHidden = newStatus === "hidden" && state.filters.status !== "hidden";
      if (removedFromNewQueue || removedByHidden) {
        state.jobs.splice(idx, 1);
        state.selectedJobId = state.jobs[idx]?.id || state.jobs[idx - 1]?.id || state.jobs[0]?.id || null;
      } else {
        state.jobs[idx] = updated;
      }
    }
    await loadJobs();
    if (notes !== null) showBanner("Başvuru notu kaydedildi.", "success");
  } catch (err) {
    showBanner(`Durum güncellenemedi: ${err.message}`, "error");
  }
}

function resetFilters() {
  state.filters.scope = "sana_uygun_new";
  state.filters.status = "all_active";
  state.filters.source = "all";
  state.filters.fetched_within = "all";
  state.filters.min_score = 0;
  state.filters.hide_visa_restricted = false;
  state.filters.q = "";

  document.getElementById("filter-search").value = "";
  document.getElementById("filter-source").value = "all";
  document.getElementById("filter-fetched-within").value = "all";
  document.getElementById("filter-min-score").value = "0";
  document.getElementById("min-score-val").textContent = "0";
  document.getElementById("filter-hide-visa").checked = false;

  for (const tab of document.querySelectorAll(".filter-tab")) {
    tab.classList.toggle("active", tab.dataset.scope === "sana_uygun_new");
  }
  loadJobs();
}

async function triggerScan() {
  if (!debounceGuard("scan", 450)) return;
  const btn = document.getElementById("btn-scan-now");
  const label = document.getElementById("scan-btn-label");
  btn.disabled = true;
  label.textContent = "Taranıyor...";

  try {
    const res = await apiFetch("/api/scans/run", { method: "POST" });
    showBanner("İlan taraması başlatıldı; kaynaklardan sonuçlar toplanıyor...", "info");
    pollScanStatus(res.scan?.id);
  } catch (err) {
    btn.disabled = false;
    label.textContent = "İlanları Tara";
    showBanner(`Tarama başlatılamadı: ${err.message}`, "error", () => triggerScan());
  }
}

function pollScanStatus() {
  if (state.scanPollTimer) clearInterval(state.scanPollTimer);
  const btn = document.getElementById("btn-scan-now");
  const label = document.getElementById("scan-btn-label");

  const check = async () => {
    try {
      const res = await apiFetch("/api/scans/latest");
      if (!res.has_scan || !res.scan) return;
      const s = res.scan;
      if (s.status === "running") {
        btn.disabled = true;
        label.textContent = "Taranıyor...";
        return;
      }
      clearInterval(state.scanPollTimer);
      state.scanPollTimer = null;
      btn.disabled = false;
      label.textContent = "İlanları Tara";

      const rejectedCnt = Math.max(0, (s.fetched_count || 0) - (s.rule_passed_count || 0));
      const msg = `Tarama tamamlandı: ${s.fetched_count} ilan çekildi (${s.rule_passed_count} kurala uygun, ${rejectedCnt} konum kuralı dışı Elenenler'e alındı).`;
      showBanner(
        s.error_message ? `${msg} (${s.error_message})` : msg,
        s.status === "failed" ? "error" : s.status === "partial" ? "warning" : "success"
      );
      await loadJobs();
    } catch {
      clearInterval(state.scanPollTimer);
      state.scanPollTimer = null;
      btn.disabled = false;
      label.textContent = "İlanları Tara";
    }
  };
  state.scanPollTimer = setInterval(check, 2000);
}

function bindEvents() {
  // Tema değiştirici
  const savedTheme = localStorage.getItem("filtermyjob-theme") || "light";
  document.documentElement.setAttribute("data-theme", savedTheme);
  document.getElementById("btn-theme-toggle").addEventListener("click", () => {
    const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("filtermyjob-theme", next);
  });

  // Modal açma/kapatma
  document.getElementById("btn-open-profile").addEventListener("click", async () => {
    await loadProfile();
    openModal("modal-profile");
  });
  document.getElementById("btn-open-settings").addEventListener("click", async () => {
    await loadSettings();
    openModal("modal-settings");
  });
  document.getElementById("btn-open-import").addEventListener("click", () => openModal("modal-import"));
  document.getElementById("btn-banner-close").addEventListener("click", hideBanner);
  document.getElementById("btn-mobile-back").addEventListener("click", () => {
    document.getElementById("workbench").classList.remove("mobile-detail-open");
    document.body.classList.remove("mobile-detail-open");
  });

  for (const closeBtn of document.querySelectorAll(".modal-close")) {
    closeBtn.addEventListener("click", () => closeModal(closeBtn.dataset.close));
  }
  for (const backdrop of document.querySelectorAll(".modal-backdrop")) {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) closeModal(backdrop.id);
    });
  }

  // Tarama ve Profille Eşleme
  document.getElementById("btn-scan-now").addEventListener("click", triggerScan);
  document.getElementById("btn-rescore").addEventListener("click", async () => {
    if (!debounceGuard("rescore", 450)) return;
    const btn = document.getElementById("btn-rescore");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/jobs/rescore", { method: "POST" });
      showBanner(`${res.rescored} ilan güncel aday profilinle ön eşleştirildi.`, "success");
      await loadJobs();
    } catch (err) {
      showBanner(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  // Aday Profili kaydet
  const splitCsv = (val) =>
    (val || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

  document.getElementById("form-profile").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!debounceGuard("save-profile", 450)) return;
    const btn = document.getElementById("btn-save-profile");
    btn.disabled = true;
    try {
      const targetTitles = splitCsv(document.getElementById("prof-target-titles").value);
      const payload = {
        full_name: document.getElementById("prof-full-name").value.trim(),
        headline: document.getElementById("prof-headline").value.trim(),
        experience_years: Number(document.getElementById("prof-exp-years").value),
        seniority_level: document.getElementById("prof-seniority").value,
        education: document.getElementById("prof-education").value.trim(),
        target_titles: targetTitles,
        primary_skills: splitCsv(document.getElementById("prof-primary-skills").value),
        secondary_skills: splitCsv(document.getElementById("prof-secondary-skills").value),
        exclude_signals: splitCsv(document.getElementById("prof-exclude-signals").value),
        languages: state.activeProfile?.languages || ["Türkçe (Ana dil)", "İngilizce"],
        summary: document.getElementById("prof-summary").value.trim(),
        suggested_queries: targetTitles,
        sync_keywords: document.getElementById("prof-sync-keywords").checked,
      };
      await apiFetch("/api/profile", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      await loadProfile();
      await loadSettings();
      if ((state.counts?.all_fetched || 0) > 0 || state.jobs.length > 0) {
        await apiFetch("/api/jobs/rescore", { method: "POST" });
      }
      closeModal("modal-profile");
      showBanner("Aday profili güncellendi ve ön eşleşmeler yenilendi.", "success");
      await loadJobs();
    } catch (err) {
      showBanner(`Profil kaydedilemedi: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  });

  // Aday Profili ve Verileri Sıfırla (2 aşamalı güvenli onay)
  document.getElementById("btn-reset-profile").addEventListener("click", async () => {
    const btn = document.getElementById("btn-reset-profile");
    if (btn.dataset.confirm !== "1") {
      btn.dataset.confirm = "1";
      btn.className = "btn btn-danger";
      btn.textContent = "Emin misin? Tekrar Tıkla";
      resetConfirmTimer = setTimeout(resetResetButtonState, 5000);
      return;
    }
    if (!debounceGuard("reset-profile", 450)) return;
    const saveBtn = document.getElementById("btn-save-profile");
    btn.disabled = true;
    saveBtn.disabled = true;
    try {
      await apiFetch("/api/profile?clear_jobs=true", { method: "DELETE" });
      state.activeProfile = null;
      state.selectedJobId = null;
      resetResetButtonState();
      await Promise.all([loadProfile(), loadSettings()]);
      closeModal("modal-profile");
      resetFilters();
      showBanner("Profil ve tüm çekilen veriler sıfırlandı. Sıfırdan başlayabilirsin.", "success");
    } catch (err) {
      resetResetButtonState();
      showBanner(`Sıfırlama başarısız: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
      saveBtn.disabled = false;
    }
  });

  // Ayarlar kaydet
  document.getElementById("form-settings").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!debounceGuard("save-settings", 450)) return;
    const btn = document.getElementById("btn-save-settings");
    btn.disabled = true;
    try {
      const keywords = splitCsv(document.getElementById("set-keywords").value);
      const officeCities = splitCsv(document.getElementById("set-office-cities").value);
      const sources = Array.from(document.querySelectorAll('input[name="sources"]:checked')).map(
        (c) => c.value
      );
      const localDays = Number(document.getElementById("set-local-days").value) || 30;
      const trDays = Number(document.getElementById("set-tr-days").value) || 30;
      const globalDays = Number(document.getElementById("set-global-days").value) || 30;
      await apiFetch("/api/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          keywords: keywords.length ? keywords : ["Software Developer"],
          sources: sources.length ? sources : ["linkedin"],
          office_cities: officeCities,
          hours_old: Math.max(localDays, trDays, globalDays) * 24,
          local_days: localDays,
          tr_days: trDays,
          global_days: globalDays,
          max_results_per_query: Number(document.getElementById("set-max-results").value) || 25,
          only_target_cities_in_office: document.getElementById("set-only-target-cities").checked,
          include_hybrid: document.getElementById("set-include-hybrid").checked,
          include_global_remote: document.getElementById("set-include-global-remote").checked,
        }),
      });
      await loadSettings();
      await loadJobs();
      closeModal("modal-settings");
      showBanner("Tarama ve kapsam ayarları kaydedildi.", "success");
    } catch (err) {
      showBanner(`Ayarlar kaydedilemedi: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  });

  // Manuel İlan Ekle
  document.getElementById("form-import-job").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!debounceGuard("import-job", 450)) return;
    const btn = document.getElementById("btn-submit-import");
    btn.disabled = true;
    try {
      const created = await apiFetch("/api/jobs/import", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: document.getElementById("imp-title").value.trim(),
          company: document.getElementById("imp-company").value.trim(),
          location: document.getElementById("imp-location").value.trim(),
          work_mode_hint: document.getElementById("imp-work-mode").value,
          url: document.getElementById("imp-url").value.trim(),
          description: document.getElementById("imp-description").value.trim(),
        }),
      });
      closeModal("modal-import");
      document.getElementById("form-import-job").reset();
      if (!created.is_rejected && created.is_recommended) {
        state.selectedJobId = created.id;
        showBanner("İlan kriterlere ve profiline uygun bulundu (Sana Uygun listesine eklendi).", "success");
      } else if (!created.is_rejected) {
        state.selectedJobId = created.id;
        showBanner("İlan kuraldan geçti ve Uygun Kurallar listesine eklendi.", "info");
      } else {
        showBanner(`İlan kaydedildi ancak Elenenler bölümüne ayrıldı: ${created.rejection_reason}`, "warning");
      }
      await loadJobs();
    } catch (err) {
      showBanner(`İlan eklenemedi: ${err.message}`, "error");
    } finally {
      btn.disabled = false;
    }
  });

  // Filtre sekmeleri ve kontrolleri
  for (const tab of document.querySelectorAll(".filter-tab")) {
    tab.addEventListener("click", () => {
      for (const t of document.querySelectorAll(".filter-tab")) t.classList.remove("active");
      tab.classList.add("active");
      if (tab.dataset.status) {
        state.filters.scope = "all_fetched";
        state.filters.status = tab.dataset.status;
      } else {
        state.filters.status = "all_active";
        state.filters.scope = tab.dataset.scope || "sana_uygun_new";
      }
      loadJobs();
    });
  }

  let searchTimer = null;
  document.getElementById("filter-search").addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      state.filters.q = e.target.value;
      loadJobs();
    }, 250);
  });

  document.getElementById("filter-source").addEventListener("change", (e) => {
    state.filters.source = e.target.value;
    loadJobs();
  });

  document.getElementById("filter-fetched-within").addEventListener("change", (e) => {
    state.filters.fetched_within = e.target.value;
    loadJobs();
  });

  document.getElementById("filter-min-score").addEventListener("input", (e) => {
    const val = Number(e.target.value);
    document.getElementById("min-score-val").textContent = String(val);
    state.filters.min_score = val;
    loadJobs();
  });

  document.getElementById("filter-hide-visa").addEventListener("change", (e) => {
    state.filters.hide_visa_restricted = e.target.checked;
    loadJobs();
  });

  document.getElementById("filter-sort").addEventListener("change", (e) => {
    state.filters.sort = e.target.value;
    loadJobs();
  });
}

async function init() {
  bindEvents();
  await Promise.all([loadProfile(), loadSettings()]);
  await loadJobs();
  const latest = await apiFetch("/api/scans/latest");
  if (latest.has_scan && latest.scan?.status === "running") {
    pollScanStatus();
  }
}

init().catch((err) => {
  showBanner(`Başlatma hatası: ${err.message}`, "error", () => window.location.reload());
});
