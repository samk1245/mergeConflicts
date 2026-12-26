/* VERITY Frontend Application
 * Safe DOM rendering (textContent only — never innerHTML on untrusted web content).
 * All data comes live from the FastAPI backend. Media slots load from /ui/media/manifest.json.
 */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);

  const state = {
    view: "home",
    health: null,
    stats: null,
    manifest: null,
    carouselIdx: 0,
    lastFindUrls: [],
    lastInspect: null,
    activeSliceFilter: "all",
    activeIndexFilter: "all",
    selectedSliceId: null,
    user: null,
  };

  const CAROUSEL_SLIDES = [
    {
      slot: "carousel_1",
      eyebrow: "STAGE 01 · /find",
      title: "Explainable discovery & spam demotion",
      body: "Combines Okapi BM25, query-term coverage, structural authority hints, freshness decay, SEO spam penalties, and duplicate collapse. Every result shows why it ranked where it did.",
      cta: "Open Search Engine →",
      target: "engine",
    },
    {
      slot: "carousel_2",
      eyebrow: "STAGE 02 · /inspect → /open",
      title: "Semantic slicing with exact provenance",
      body: "Preserves nested heading hierarchies, lists, and table headers repeated across large row chunks. Every slice ID is deterministic, persisted in SQLite, and openable verbatim.",
      cta: "Inspect a Page →",
      target: "inspect",
    },
    {
      slot: "carousel_3",
      eyebrow: "STAGE 03 · /claims & /research",
      title: "Unresolved conflicts & multi-hop trails",
      body: "Highlights verbatim evidence passages, puts conflicting numbers and dates side by side without silently picking a winner, and traces every hop back to its seed URL.",
      cta: "Open Claims & Contradictions →",
      target: "claims",
    },
  ];

  const API_PRESETS = [
    { label: "GET /health", method: "GET", path: "/health", body: "" },
    { label: "GET /stats", method: "GET", path: "/stats", body: "" },
    { label: "GET /find", method: "GET", path: "/find?q=python&limit=5", body: "" },
    { label: "POST /find", method: "POST", path: "/find", body: '{\n  "query": "Python 3.13 end of life",\n  "limit": 5\n}' },
    { label: "GET /inspect", method: "GET", path: "/inspect?url=https://example.com/", body: "" },
    { label: "POST /claims", method: "POST", path: "/claims", body: '{\n  "query": "Python 3.13 release date end of life",\n  "urls": ["https://devguide.python.org/versions/", "https://peps.python.org/pep-0719/"]\n}' },
    { label: "POST /research", method: "POST", path: "/research", body: '{\n  "query": "Python tutorial strings lists",\n  "seed_urls": ["https://docs.python.org/3/tutorial/index.html"],\n  "max_depth": 1,\n  "max_pages": 3,\n  "same_site_only": true\n}' },
  ];

  // ------------------------------------------------------------------ safe DOM helper
  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === "class") node.className = v;
        else if (k === "style") node.setAttribute("style", v);
        else if (k === "text") node.textContent = String(v);
        else if (k.startsWith("on") && typeof v === "function") node.addEventListener(k.slice(2), v);
        else node.setAttribute(k, String(v));
      }
    }
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function badge(text, variant) {
    return el("span", { class: "badge" + (variant ? " badge--" + variant : "") }, text);
  }

  function extLink(url, label) {
    return el("a", {
      class: "row-url",
      href: url,
      target: "_blank",
      rel: "noopener noreferrer nofollow",
    }, label || url);
  }

  function hostOf(url) {
    try { return new URL(url).hostname; } catch { return url || ""; }
  }

  function pathOf(url) {
    try { return new URL(url).pathname || "/"; } catch { return url || ""; }
  }

  function lines(str) {
    return (str || "").split("\n").map((s) => s.trim()).filter(Boolean);
  }

  function pct(n) {
    return Math.round((Number(n) || 0) * 100);
  }

  async function api(method, path, body) {
    const opts = { method, credentials: "same-origin", headers: { "Content-Type": "application/json" } };
    if (method !== "GET" && body !== undefined && body !== null) {
      opts.body = typeof body === "string" ? body : JSON.stringify(body);
    }
    const t0 = performance.now();
    const res = await fetch(path, opts);
    const ms = Math.round(performance.now() - t0);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const msg = (data.error && `${data.error.code}: ${data.error.message}`) ||
        (Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail) ||
        `HTTP ${res.status}`;
      const err = new Error(msg);
      err.status = res.status;
      err.data = data;
      err.ms = ms;
      throw err;
    }
    return { data, status: res.status, ms };
  }

  function setStatus(id, msg, isErr) {
    const node = $(id);
    if (!node) return;
    node.textContent = msg || "";
    node.className = "status-line" + (isErr ? " is-err" : "");
  }

  // ------------------------------------------------------------------ media slot renderer
  function renderMediaSlot(container, slotId, options) {
    if (!container) return;
    const opts = options || {};
    const slot = (state.manifest && state.manifest.slots && state.manifest.slots[slotId]) || {
      label: slotId.toUpperCase(),
      recommended: "16:9 photo or looping video",
      src: null,
      type: null,
      poster: null,
      alt: "VERITY visual",
    };

    container.replaceChildren();
    if (slot.src) {
      if (slot.type === "video" || /\.(mp4|webm|mov)$/i.test(slot.src)) {
        const video = el("video", {
          src: slot.src,
          poster: slot.poster || undefined,
          preload: "auto",
          autoplay: "autoplay",
          muted: "muted",
          loop: "loop",
          playsinline: "playsinline",
          "aria-label": slot.alt || slot.label,
        });
        video.muted = true;
        video.defaultMuted = true;
        video.playsInline = true;
        video.loop = true;
        container.append(video);
        video.play().catch(() => {});
      } else {
        container.append(el("img", { src: slot.src, alt: slot.alt || slot.label, loading: "lazy" }));
      }
      if (opts.hintEl) opts.hintEl.style.display = "none";
      return;
    }

    if (opts.backgroundOnly) {
      container.append(el("div", { class: "media-bg-grid" }));
      if (opts.hintEl) {
        opts.hintEl.style.display = "";
        opts.hintEl.textContent = `${slot.label} · ${slot.recommended}`;
      }
      return;
    }

    // Inline architectural wireframe placeholder (no fake stock images)
    const icon = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    icon.setAttribute("width", "34");
    icon.setAttribute("height", "34");
    icon.setAttribute("viewBox", "0 0 24 24");
    icon.setAttribute("fill", "none");
    icon.setAttribute("stroke", "currentColor");
    icon.setAttribute("stroke-width", "1.2");
    const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
    rect.setAttribute("x", "3"); rect.setAttribute("y", "5"); rect.setAttribute("width", "18"); rect.setAttribute("height", "14");
    const poly = document.createElementNS("http://www.w3.org/2000/svg", "polygon");
    poly.setAttribute("points", "10,9.5 15,12 10,14.5");
    icon.append(rect, poly);

    container.append(
      el("div", { class: "media-placeholder" },
        el("div", { class: "media-placeholder-top" }, el("span", { text: slot.label }), el("span", { text: "awaiting asset" })),
        el("div", { class: "media-placeholder-mid" },
          icon,
          el("div", { class: "media-placeholder-title", text: slot.alt || "Drop your photo or video here" }),
          el("div", { class: "media-placeholder-rec", text: slot.recommended })
        ),
        el("div", { class: "media-placeholder-bot" }, el("span", { text: `verity/static/media/manifest.json → slots.${slotId}` }), el("span", { text: "MP4 · WEBM · JPG · WEBP" }))
      )
    );
  }

  function applyAllMediaSlots() {
    renderMediaSlot($("slot-hero"), "hero", { backgroundOnly: true, hintEl: $("hint-hero") });
    renderMediaSlot($("slot-mission"), "mission", { backgroundOnly: true, hintEl: $("hint-mission") });
    renderMediaSlot($("slot-footer"), "footer", { backgroundOnly: true, hintEl: $("footerSlotNote") });
    renderMediaSlot($("slot-feature_wide"), "feature_wide");
    renderMediaSlot($("slot-research_banner"), "research_banner");
    renderCarousel();
    renderMediaTable();
  }

  function renderMediaTable() {
    const tbody = document.querySelector("#mediaSlotsTable tbody");
    if (!tbody || !state.manifest || !state.manifest.slots) return;
    tbody.replaceChildren();
    for (const [id, info] of Object.entries(state.manifest.slots)) {
      const loaded = Boolean(info.src);
      tbody.append(el("tr", null,
        el("td", null, el("code", { text: id })),
        el("td", { text: info.label || id }),
        el("td", { text: info.recommended || "—" }),
        el("td", null, loaded ? badge(`loaded (${info.type || "media"})`, "ok") : badge("placeholder", "warn"))
      ));
    }
  }

  // ------------------------------------------------------------------ carousel
  function renderCarousel() {
    const slide = CAROUSEL_SLIDES[state.carouselIdx];
    renderMediaSlot($("carouselMedia"), slide.slot);
    $("carouselEyebrow").textContent = slide.eyebrow;
    $("carouselTitle").textContent = slide.title;
    $("carouselBody").textContent = slide.body;
    const cta = $("carouselCta");
    cta.textContent = slide.cta;
    cta.onclick = () => navigate(slide.target);

    const dots = $("carouselDots");
    dots.replaceChildren();
    CAROUSEL_SLIDES.forEach((_, idx) => {
      dots.append(el("button", {
        type: "button",
        class: "c-dot" + (idx === state.carouselIdx ? " is-active" : ""),
        "aria-label": `Slide ${idx + 1}`,
        onclick: () => { state.carouselIdx = idx; renderCarousel(); },
      }));
    });
  }

  // ------------------------------------------------------------------ routing & rail theme
  function updateRailTheme() {
    const rail = $("rail");
    const isDark = state.view === "research";
    document.body.classList.toggle("theme-dark", isDark);
    rail.classList.remove("rail--hero", "rail--dark");
    if (isDark) rail.classList.add("rail--dark");
  }

  function navigate(view) {
    const valid = ["home", "engine", "inspect", "claims", "research", "index", "firewall", "about", "api"];
    if (!valid.includes(view)) view = "home";
    state.view = view;
    if (location.hash !== "#" + view) history.replaceState(null, "", "#" + view);
    document.querySelectorAll(".view").forEach((v) => v.classList.toggle("is-active", v.id === "view-" + view));
    document.querySelectorAll("[data-nav]").forEach((a) => {
      if (a.classList.contains("rail-link")) a.classList.toggle("is-active", a.dataset.nav === view);
    });
    $("rail").classList.remove("is-mobile-open");
    window.scrollTo({ top: 0, behavior: "instant" });
    updateRailTheme();
    if (view === "index" || view === "firewall" || view === "home") refreshStats();
  }

  // ------------------------------------------------------------------ auth guard & logout
  function renderAuthState() {
    const nameEl = $("railUserName");
    const emailEl = $("railUserEmail");
    if (!nameEl || !emailEl) return;
    if (state.user) {
      nameEl.textContent = state.user.name;
      emailEl.textContent = state.user.email;
    } else {
      nameEl.textContent = "—";
      emailEl.textContent = "—";
    }
  }

  async function refreshAuth() {
    try {
      const { data } = await api("GET", "/auth/me");
      if (!data.authenticated || !data.user) {
        window.location.replace("/login");
        return false;
      }
      state.user = data.user;
      renderAuthState();
      return true;
    } catch {
      return false;
    }
  }

  async function handleLogout() {
    const btn = $("btnLogout");
    btn.disabled = true;
    try {
      await api("POST", "/auth/logout");
    } finally {
      state.user = null;
      window.location.replace("/login");
    }
  }

  // ------------------------------------------------------------------ health & stats
  async function refreshHealth() {
    try {
      const { data } = await api("GET", "/health");
      state.health = data;
      $("healthDot").className = "health-dot ok";
      $("healthText").textContent = `v${data.version} · ${data.providers.join(", ")}`;
      $("kpiGuard").textContent = data.private_network_allowed ? "OPEN" : "Active";
      $("kpiRender").textContent = data.js_rendering ? "Playwright JS: on" : "JS fallback: JSON-LD";
      $("fwPrivate").textContent = data.private_network_allowed ? "Allowed" : "Blocked";
    } catch {
      $("healthDot").className = "health-dot err";
      $("healthText").textContent = "backend unreachable";
      $("kpiGuard").textContent = "—";
    }
  }

  async function refreshStats() {
    try {
      const { data } = await api("GET", "/stats");
      state.stats = data;
      $("kpiPages").textContent = String(data.pages_indexed);
      $("kpiSlices").textContent = String(data.slices_stored);
      $("kpiTables").textContent = `${data.tables_extracted} table(s) preserved`;
      $("kpiFlagged").textContent = String(data.flagged_pages);
      $("kpiStale").textContent = `${data.stale_pages} stale · ${data.dated_pages} dated`;
      const typesList = Object.entries(data.source_types || {}).map(([k, v]) => `${k}: ${v}`).join(" · ");
      $("kpiSources").textContent = typesList || "no pages yet";

      renderHomeRecent(data.pages || []);
      renderIndexQuickPick(data.pages || []);
      renderIndexFeed();
      renderFirewall(data.pages || []);
    } catch (e) {
      $("kpiSources").textContent = "stats unavailable";
    }
  }

  function renderHomeRecent(pages) {
    const box = $("homeRecent");
    box.replaceChildren();
    if (!pages.length) {
      box.append(el("div", { class: "empty-state" }, "No pages indexed yet. Go to Engine or Inspect to fetch your first page."));
      return;
    }
    pages.slice(0, 6).forEach((p) => {
      box.append(el("div", {
        class: "row-card row-card--click",
        onclick: () => openPageInInspector(p.url),
      },
        el("div", { class: "between" },
          el("div", { class: "row-title", text: p.title || p.url }),
          el("div", { class: "chip-row" },
            badge(p.source_type, "accent"),
            badge(`${p.slice_count} slices`),
            p.flagged && badge("flagged", "bad"),
            p.is_stale && badge("stale", "warn")
          )
        ),
        el("div", { class: "row-url mt-8", text: p.url }),
        el("div", { class: "row-snippet", text: p.preview || "" })
      ));
    });
  }

  function renderIndexQuickPick(pages) {
    const box = $("inspectQuickPick");
    box.replaceChildren();
    if (!pages.length) return;
    box.append(el("span", { class: "mono xs muted", text: "Recent:" }));
    pages.slice(0, 5).forEach((p) => {
      box.append(el("button", {
        type: "button",
        class: "filter-pill",
        onclick: () => { $("inspectUrl").value = p.url; runInspect(); },
      }, hostOf(p.url) + pathOf(p.url).slice(0, 18)));
    });
  }

  function renderFirewall(pages) {
    const flagged = pages.filter((p) => p.flagged);
    const hidden = pages.reduce((acc, p) => acc + (p.hidden_chars_removed || 0), 0);
    const sanitized = pages.filter((p) => p.sanitized).length;
    $("fwFlagged").textContent = String(flagged.length);
    $("fwHidden").textContent = String(hidden);
    $("fwSanitized").textContent = String(sanitized);

    const box = $("fwFlaggedList");
    box.replaceChildren();
    if (!flagged.length) {
      box.append(el("div", { class: "empty-state" }, "No flagged pages currently in your local SQLite store."));
      return;
    }
    flagged.forEach((p) => {
      box.append(el("div", { class: "row-card--box row-card--click", onclick: () => openPageInInspector(p.url) },
        el("div", { class: "between" },
          el("div", { class: "row-title", text: p.title || p.url }),
          el("div", { class: "chip-row" },
            badge(`risk ${p.risk}`, p.risk >= 0.5 ? "bad" : "warn"),
            badge(`${p.finding_count} finding(s)`),
            p.sanitized && badge("sanitized", "bad")
          )
        ),
        el("div", { class: "row-url mt-8", text: p.url }),
        el("div", { class: "mono xs muted mt-8", text: `hidden chars removed: ${p.hidden_chars_removed || 0} · click to inspect full findings` })
      ));
    });
  }

  // ------------------------------------------------------------------ INDEX feed (Inspo #6)
  function renderIndexFeed() {
    const pages = (state.stats && state.stats.pages) || [];
    const filterBox = $("indexFilters");
    const listBox = $("indexList");
    const q = ($("indexSearch").value || "").trim().toLowerCase();

    const types = ["all", ...Object.keys((state.stats && state.stats.source_types) || {})];
    filterBox.replaceChildren();
    types.forEach((t) => {
      filterBox.append(el("button", {
        type: "button",
        class: "filter-pill" + (state.activeIndexFilter === t ? " is-active" : ""),
        onclick: () => { state.activeIndexFilter = t; renderIndexFeed(); },
      }, t === "all" ? `All (${pages.length})` : `${t} (${state.stats.source_types[t]})`));
    });

    const filtered = pages.filter((p) => {
      if (state.activeIndexFilter !== "all" && p.source_type !== state.activeIndexFilter) return false;
      if (!q) return true;
      return `${p.title} ${p.url} ${p.preview}`.toLowerCase().includes(q);
    });

    listBox.replaceChildren();
    if (!filtered.length) {
      listBox.append(el("div", { class: "empty-state" }, "No indexed pages match this filter."));
      return;
    }

    filtered.forEach((p) => {
      const dateLabel = p.modified || p.published || p.header_last_modified || "undated";
      listBox.append(el("div", { class: "feed-row", onclick: () => openPageInInspector(p.url) },
        el("div", { class: `feed-thumb feed-thumb--${p.source_type || "web"}` },
          el("div", { class: "feed-thumb-type", text: p.source_type }),
          el("div", { class: "feed-thumb-host", text: hostOf(p.url) }),
          el("div", { class: "mono xs", style: "opacity:.72", text: `${p.slice_count} slices` + (p.table_count ? ` · ${p.table_count} tbl` : "") })
        ),
        el("div", null,
          el("div", { class: "feed-title", text: p.title || p.url }),
          el("div", { class: "feed-desc", text: p.preview || "" }),
          el("div", { class: "chip-row" },
            badge(p.source_type, "accent"),
            badge(dateLabel, dateLabel === "undated" ? "warn" : ""),
            p.is_stale && badge("stale", "warn"),
            p.flagged && badge(`flagged · risk ${p.risk}`, "bad"),
            p.suspected_js && badge("JS fallback", "warn"),
            el("span", { class: "mono xs muted", text: hostOf(p.url) + pathOf(p.url) })
          )
        )
      ));
    });
  }

  async function runIndexAdd() {
    const u = ($("indexAddUrl").value || "").trim();
    if (!u) return setStatus("indexStatus", "Enter a URL to index.", true);
    setStatus("indexStatus", "Indexing…");
    try {
      const { data } = await api("POST", "/index", { urls: [u], depth: 0, max_pages: 5 });
      if (data.errors && data.errors.length) {
        setStatus("indexStatus", `Error: ${data.errors[0].error.code}: ${data.errors[0].error.message}`, true);
      } else {
        setStatus("indexStatus", `Indexed ${data.indexed.length} page(s).`);
        $("indexAddUrl").value = "";
      }
      await refreshStats();
    } catch (e) {
      setStatus("indexStatus", e.message, true);
    }
  }

  // ------------------------------------------------------------------ /find ENGINE
  function signalBar(label, val, bad) {
    return el("div", { class: "sig-item" },
      el("div", { class: "sig-head" }, el("span", { text: label }), el("span", { text: pct(val) + "%" })),
      el("div", { class: "sig-track" }, el("div", { class: "sig-fill" + (bad ? " sig-fill--bad" : ""), style: `width:${pct(val)}%` }))
    );
  }

  async function runFind() {
    const query = ($("findQuery").value || "").trim();
    if (!query) return setStatus("findStatus", "Enter a search query.", true);
    const btn = $("btnFind");
    btn.disabled = true;
    setStatus("findStatus", "Searching and ranking…");
    try {
      const { data } = await api("POST", "/find", {
        query,
        limit: Number($("findLimit").value) || 10,
        seed_urls: lines($("findSeeds").value),
        fetch: $("findFetch").checked,
        render: $("findRender").value,
      });
      state.lastFindUrls = data.results.map((r) => r.url);
      renderFindResults(data);
      setStatus("findStatus", `${data.results.length} result(s) in ${data.elapsed_ms} ms`);
      refreshStats();
    } catch (e) {
      setStatus("findStatus", e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  function renderFindResults(d) {
    const meta = $("findMeta");
    meta.replaceChildren(el("div", { class: "chip-row" },
      badge(`tokens: ${(d.query_analysis.tokens || []).join(", ") || "—"}`),
      d.query_analysis.temporal_intent && badge("temporal intent: freshness boosted", "accent"),
      ...(d.providers || []).map((p) => badge(`provider ${p.name}: ${p.status} (${p.candidates})`, p.status === "ok" ? "ok" : "bad"))
    ));

    const box = $("findResults");
    box.replaceChildren();
    if (!d.results.length) {
      box.append(el("div", { class: "empty-state" }, "No results. Provide seed URLs or inspect pages first to populate the local index."));
    }
    d.results.forEach((r) => {
      const s = (r.ranking && r.ranking.signals) || {};
      const dt = r.dates || {};
      const card = el("div", { class: "row-card--box" },
        el("div", { class: "between" },
          el("div", null,
            el("div", { class: "row-title", text: `#${r.rank}  ${r.title || r.url}` }),
            extLink(r.url)
          ),
          el("div", { class: "btn-row" },
            badge(`score ${r.ranking.score}`, "solid"),
            el("button", {
              type: "button",
              class: "btn btn--ghost btn--sm",
              onclick: () => openPageInInspector(r.url, $("findQuery").value),
            }, "Inspect →")
          )
        ),
        el("div", { class: "chip-row mt-8" },
          badge(r.source_type, "accent"),
          s.primary_source_hint && badge("primary source hint", "ok"),
          r.staleness && r.staleness.is_stale && badge("stale", "warn"),
          r.ranking.superseded_by && badge("superseded", "warn"),
          r.security && r.security.flagged && badge(`injection risk ${r.security.risk}`, "bad"),
          s.spam > 0.25 && badge(`spam ${pct(s.spam)}%`, "bad"),
          r.duplicates && r.duplicates.length > 0 && badge(`${r.duplicates.length} duplicate(s) merged`),
          !(dt.published || dt.modified) && badge("undated", "warn")
        ),
        el("div", { class: "row-snippet", text: r.snippet || "" }),
        el("div", { class: "mono xs muted" },
          `published ${dt.published || "—"} · modified ${dt.modified || "—"} · header ${dt.header_last_modified || "—"} · retrieved ${(dt.retrieved || "").slice(0, 19)}`
        ),
        s.bm25_normalized !== undefined && el("div", { class: "signals-grid" },
          signalBar("relevance", s.bm25_normalized),
          signalBar("authority", s.authority),
          signalBar("quality", s.quality),
          signalBar("freshness", s.freshness),
          signalBar("spam", s.spam, true)
        ),
        el("details", null,
          el("summary", { text: "Why this rank?" }),
          el("ul", null, (r.ranking.explanation || []).map((ex) => el("li", { text: ex })))
        )
      );
      box.append(card);
    });

    const sup = $("findSuppressed");
    sup.replaceChildren();
    if (d.suppressed && d.suppressed.length) {
      sup.append(el("details", null,
        el("summary", { text: `${d.suppressed.length} suppressed / rejected candidate(s)` }),
        el("ul", null, d.suppressed.map((x) => el("li", { text: `${x.url} — ${x.reason}` })))
      ));
    }
  }

  // ------------------------------------------------------------------ /inspect -> /open
  function openPageInInspector(url, query) {
    $("inspectUrl").value = url;
    if (query) $("inspectQuery").value = query;
    navigate("inspect");
    runInspect();
  }

  async function runInspect() {
    const url = ($("inspectUrl").value || "").trim();
    if (!url) return setStatus("inspectStatus", "Enter a target URL.", true);
    const btn = $("btnInspect");
    btn.disabled = true;
    setStatus("inspectStatus", `Inspecting ${url}…`);
    try {
      const { data } = await api("POST", "/inspect", {
        url,
        render: $("inspectRender").value,
        query: ($("inspectQuery").value || "").trim() || null,
        include_links: $("inspectLinks").checked,
        force_refresh: $("inspectForce").checked,
      });
      state.lastInspect = data;
      state.activeSliceFilter = "all";
      state.selectedSliceId = null;
      renderInspectSummary(data);
      renderSliceList();
      resetOpenReader();
      setStatus("inspectStatus", `${data.slice_count} slice(s) ready${data.from_cache ? " (from cache)" : ""}.`);
      refreshStats();
    } catch (e) {
      setStatus("inspectStatus", e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  function renderInspectSummary(d) {
    const box = $("inspectSummary");
    const dt = d.dates || {};
    const sec = d.security || {};
    box.replaceChildren(el("div", { class: "control-panel" },
      el("div", { class: "between" },
        el("div", null,
          el("div", { class: "row-title", text: d.title || d.final_url }),
          extLink(d.final_url)
        ),
        el("div", { class: "chip-row" },
          badge(d.source_type, "accent"),
          badge(`HTTP ${d.status_code}`),
          badge(`${d.slice_count} slices`),
          d.from_cache && badge("cached"),
          d.render && d.render.suspected_js_page && badge("JS page · fallback", "warn"),
          d.staleness && d.staleness.is_stale && badge("stale", "warn"),
          sec.flagged && badge(`security risk ${sec.risk}`, sec.risk >= 0.5 ? "bad" : "warn")
        )
      ),
      el("div", { class: "mono xs muted mt-8" },
        `published ${dt.published || "—"} · modified ${dt.modified || "—"} · header Last-Modified ${dt.header_last_modified || "—"} · retrieved ${d.fetched_at}`
      ),
      d.staleness && d.staleness.is_stale && el("div", { class: "mono xs mt-8", style: "color:var(--warn)" }, "Staleness: " + d.staleness.reasons.join("; ")),
      sec.flagged && el("details", { class: "mt-8" },
        el("summary", { text: `Security findings (${sec.findings.length}) · hidden chars removed: ${sec.hidden_content_removed_chars || 0}` }),
        el("ul", null, sec.findings.map((f) => el("li", { text: `[${f.severity}] ${f.rule} (${f.location}): ${f.excerpt}` })))
      ),
      d.links && d.links.length > 0 && el("details", { class: "mt-8" },
        el("summary", { text: `Extracted links (${d.links.length})` }),
        el("ul", null, d.links.slice(0, 40).map((l) => el("li", null, extLink(l.url, (l.text || l.url).slice(0, 90)))))
      )
    ));
  }

  function renderSliceList() {
    const d = state.lastInspect;
    const filters = $("sliceFilters");
    const list = $("sliceList");
    filters.replaceChildren();
    list.replaceChildren();
    if (!d) {
      list.append(el("div", { class: "empty-state" }, "Inspect a URL to list its content slices."));
      return;
    }

    const counts = {};
    d.slices.forEach((s) => { counts[s.content_type] = (counts[s.content_type] || 0) + 1; });
    ["all", ...Object.keys(counts)].forEach((t) => {
      filters.append(el("button", {
        type: "button",
        class: "filter-pill" + (state.activeSliceFilter === t ? " is-active" : ""),
        onclick: () => { state.activeSliceFilter = t; renderSliceList(); },
      }, t === "all" ? `all (${d.slices.length})` : `${t} (${counts[t]})`));
    });

    const filtered = d.slices.filter((s) => state.activeSliceFilter === "all" || s.content_type === state.activeSliceFilter);
    filtered.forEach((s) => {
      const isTop = (d.top_slice_ids || []).includes(s.slice_id);
      list.append(el("div", {
        class: "slice-card" + (state.selectedSliceId === s.slice_id ? " is-selected" : ""),
        onclick: () => openSlice(s.slice_id, false),
      },
        el("div", { class: "chip-row" },
          badge(s.content_type, "accent"),
          isTop && badge("top match", "ok"),
          s.relevance !== null && s.relevance !== undefined && badge(`rel ${s.relevance}`),
          s.security && s.security.sanitized && badge("sanitized", "bad"),
          el("span", { class: "mono xs muted", text: `${s.char_count} chars` })
        ),
        el("div", { class: "small mt-8", style: "font-weight:500", text: (s.heading_path && s.heading_path.length ? s.heading_path.join(" › ") : s.heading) }),
        el("div", { class: "mono xs muted mt-8", text: s.preview }),
        el("div", { class: "mono xs muted mt-8", text: s.slice_id })
      ));
    });
  }

  function resetOpenReader() {
    $("openReader").replaceChildren(
      el("div", { class: "eyebrow" }, "/open — exact slice reader"),
      el("div", { class: "empty-state" }, "Select any slice on the left to retrieve its exact content and provenance.")
    );
  }

  function renderSlicePayload(o, container) {
    container.replaceChildren();
    container.append(
      el("div", { class: "between" },
        el("div", { class: "chip-row" }, badge("/open", "solid"), badge(o.content_type, "accent"), badge(o.slice_id)),
        el("button", {
          type: "button",
          class: "btn btn--ghost btn--sm",
          onclick: () => navigator.clipboard && navigator.clipboard.writeText(o.slice_id),
        }, "Copy ID")
      ),
      el("div", { class: "trust-bar" },
        el("span", { text: `content_trust: ${o.content_trust}` }),
        el("span", { text: o.security && o.security.flagged ? `risk ${o.security.risk}` : "no injection flags" })
      ),
      el("div", { class: "small", style: "font-weight:500", text: o.page_title || o.url }),
      extLink(o.url),
      el("div", { class: "mono xs muted mt-8" },
        `section: ${(o.heading_path && o.heading_path.length ? o.heading_path.join(" › ") : o.heading)}`
      ),
      el("div", { class: "mono xs muted" },
        `published ${o.dates.published || "—"} · modified ${o.dates.modified || "—"} · retrieved ${o.retrieved_at}` +
        (o.dates.applies_to && o.dates.applies_to.length ? ` · applies to ${o.dates.applies_to.join(", ")}` : "")
      )
    );

    if (o.content_type === "table" && o.data && Array.isArray(o.data.headers) && Array.isArray(o.data.rows)) {
      const thead = el("thead", null, el("tr", null, o.data.headers.map((h) => el("th", { text: h }))));
      const tbody = el("tbody", null, o.data.rows.map((r) => el("tr", null, r.map((c) => el("td", { text: c })))));
      container.append(
        el("div", { class: "mono xs muted mt-8", text: `Structured table rows ${o.data.row_range ? o.data.row_range.join("-") : ""} of ${o.data.total_rows || o.data.rows.length}` }),
        el("div", { class: "table-wrap" }, el("table", { class: "data-table" }, thead, tbody)),
        el("details", null, el("summary", { text: "Raw slice text" }), el("pre", { class: "passage passage--raw", text: o.content }))
      );
    } else {
      container.append(el("pre", { class: "passage", text: o.content }));
    }

    if (o.security && o.security.findings && o.security.findings.length) {
      container.append(el("details", null,
        el("summary", { text: `Slice security findings (${o.security.findings.length})` }),
        el("ul", null, o.security.findings.map((f) => el("li", { text: `[${f.severity}] ${f.rule}: ${f.excerpt}` })))
      ));
    }

    container.append(el("details", null,
      el("summary", { text: "Provenance JSON" }),
      el("pre", { class: "passage passage--raw", text: JSON.stringify(o.provenance, null, 2) })
    ));
  }

  async function openSlice(sliceId, inModal) {
    try {
      const { data } = await api("GET", "/open?slice_id=" + encodeURIComponent(sliceId));
      if (inModal) {
        renderSlicePayload(data, $("modalBody"));
        $("sliceModal").classList.add("is-open");
      } else {
        state.selectedSliceId = sliceId;
        renderSliceList();
        renderSlicePayload(data, $("openReader"));
      }
    } catch (e) {
      if (inModal) {
        $("modalBody").replaceChildren(el("div", { class: "status-line is-err", text: e.message }));
        $("sliceModal").classList.add("is-open");
      } else {
        setStatus("inspectStatus", e.message, true);
      }
    }
  }

  // ------------------------------------------------------------------ /claims & shared evidence renderers
  function highlightPassage(text, range) {
    if (!range || !Array.isArray(range) || range[0] < 0 || range[1] <= range[0]) return [text];
    return [text.slice(0, range[0]), el("mark", { text: text.slice(range[0], range[1]) }), text.slice(range[1])];
  }

  function renderClaimsInto(claims, container) {
    container.replaceChildren();
    if (!claims || !claims.length) {
      container.append(el("div", { class: "empty-state" }, "No factual claims matched the query across the analyzed pages."));
      return;
    }
    claims.forEach((c) => {
      const stVar = c.status === "verified" ? "ok" : c.status === "unverified" ? "bad" : "warn";
      container.append(el("div", { class: "row-card--box" },
        el("div", { class: "chip-row" },
          badge(c.status, stVar),
          badge(c.source_type, "accent"),
          badge(`cov ${pct(c.query_coverage)}%`),
          c.applies_to && c.applies_to.length > 0 && badge(`applies: ${c.applies_to.join(", ")}`)
        ),
        el("div", { class: "row-title mt-8", text: c.text }),
        el("div", { class: "mono xs muted mt-8", text: (c.verification && c.verification.basis) || "" }),
        el("pre", { class: "passage" }, highlightPassage(c.passage || "", c.highlight)),
        el("div", { class: "between mt-8" },
          el("div", { class: "mono xs muted" },
            extLink(c.source_url, c.page_title || c.source_url),
            ` · § ${c.heading} · retrieved ${c.retrieved_at}` +
            (c.provenance_path && c.provenance_path.length > 1 ? ` · path: ${c.provenance_path.map(pathOf).join(" → ")}` : "")
          ),
          el("button", { type: "button", class: "btn btn--ghost btn--sm", onclick: () => openSlice(c.slice_id, true) }, `Open ${c.slice_id}`)
        )
      ));
    });
  }

  function renderTimelineInto(timeline, container) {
    container.replaceChildren();
    if (!timeline || !timeline.length) {
      container.append(el("div", { class: "empty-state" }, "No timeline entries."));
      return;
    }
    const wrap = el("div", { class: "timeline" });
    timeline.forEach((t) => {
      wrap.append(el("div", { class: "tl-item" + (t.is_stale ? " is-stale" : (!t.effective_date ? " is-undated" : "")) },
        el("div", { class: "chip-row" },
          el("strong", { text: t.effective_date || "date unknown" }),
          badge(t.effective_date_field || "no date found", t.effective_date ? "" : "warn"),
          t.is_stale && badge("stale", "warn")
        ),
        el("div", { class: "mt-8" }, extLink(t.url, t.title || t.url)),
        el("div", { class: "mono xs muted" },
          `published ${t.published || "—"} · modified ${t.modified || "—"} · header ${t.header_last_modified || "—"} · retrieved ${(t.retrieved || "").slice(0, 10)}` +
          (t.stale_reasons && t.stale_reasons.length ? ` · ${t.stale_reasons.join("; ")}` : "")
        )
      ));
    });
    container.append(wrap);
  }

  function renderContradictionsInto(items, container) {
    container.replaceChildren();
    if (!items || !items.length) {
      container.append(el("div", { class: "empty-state" }, "No contradictions detected among the analyzed sources."));
      return;
    }
    items.forEach((x) => {
      const side = (c) => el("div", { class: "contra-side" },
        extLink(c.source_url, c.page_title || c.source_url),
        el("pre", { class: "passage", text: c.passage }),
        el("div", { class: "between" },
          el("span", { class: "mono xs muted", text: `pub ${c.published || "—"} · mod ${c.modified || "—"}` }),
          el("button", { type: "button", class: "btn btn--ghost btn--sm", onclick: () => openSlice(c.slice_id, true) }, "Open slice")
        )
      );
      const hints = Object.entries(x.hints || {}).map(([k, v]) => `${k}: ${v}`).join(" · ");
      container.append(el("div", { class: "contra-block" },
        el("div", { class: "chip-row" },
          badge(x.type, x.type === "contextual_difference" ? "warn" : "bad"),
          badge(x.resolution || "unresolved"),
          el("span", { class: "small", text: x.explanation })
        ),
        el("div", { class: "contra-cols" }, side(x.claim_a), side(x.claim_b)),
        el("div", { class: "mono xs muted", text: "Neutral hints (not a verdict): " + (hints || "none") })
      ));
    });
  }

  async function runClaims() {
    const query = ($("claimsQuery").value || "").trim();
    if (!query) return setStatus("claimsStatus", "Enter a verification query.", true);
    const urls = lines($("claimsUrls").value).length ? lines($("claimsUrls").value) : state.lastFindUrls;
    const btn = $("btnClaims");
    btn.disabled = true;
    setStatus("claimsStatus", "Extracting claims and checking for conflicts…");
    try {
      const { data } = await api("POST", "/claims", { query, urls, max_pages: Number($("claimsMax").value) || 8 });
      const s = data.summary || {};
      $("claimsSummaryGrid").style.display = "";
      $("csClaims").textContent = String(s.claims || 0);
      $("csVerified").textContent = String(s.verified || 0);
      $("csPartial").textContent = String(s.partially_supported || 0);
      $("csContra").textContent = String(s.contradictions || 0);
      renderClaimsInto(data.claims, $("claimsList"));
      renderContradictionsInto(data.contradictions, $("claimsContra"));
      renderTimelineInto(data.timeline, $("claimsTimeline"));
      setStatus("claimsStatus", `Analyzed ${data.timeline.length} source(s) · ${s.claims || 0} claim(s) · ${s.contradictions || 0} conflict(s).`);
    } catch (e) {
      setStatus("claimsStatus", e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  // ------------------------------------------------------------------ /research (dark band)
  async function runResearch() {
    const query = ($("resQuery").value || "").trim();
    if (!query) return setStatus("resStatus", "Enter a research query.", true);
    const btn = $("btnResearch");
    btn.disabled = true;
    setStatus("resStatus", "Running multi-hop traversal…");
    try {
      const { data } = await api("POST", "/research", {
        query,
        seed_urls: lines($("resSeeds").value),
        max_depth: Number($("resDepth").value),
        max_pages: Number($("resPages").value),
        same_site_only: $("resSameSite").checked,
      });
      const sk = data.stats.skipped || {};
      $("resStats").replaceChildren(el("div", { class: "chip-row" },
        badge(`${data.stats.pages_fetched} pages fetched`, "ok"),
        data.stats.page_limit_reached && badge("page limit reached", "warn"),
        ...Object.entries(sk).map(([k, v]) => badge(`${k}: ${v}`))
      ));
      const trail = $("resTrail");
      trail.replaceChildren();
      (data.trail || []).forEach((t) => {
        trail.append(el("div", {
          class: "trail-item" + (t.error ? " has-err" : ""),
          style: `--depth:${t.depth}`,
        },
          el("div", { class: "between" },
            el("div", { class: "chip-row" },
              badge(`depth ${t.depth}`, "accent"),
              t.error ? badge(t.error.code, "bad") : badge(`rel ${t.relevance}`, "ok"),
              t.security_flagged && badge("security flagged", "bad"),
              el("span", { class: "small", text: t.title || t.url })
            ),
            !t.error && el("button", { type: "button", class: "btn btn--light-outline btn--sm", onclick: () => openPageInInspector(t.url, query) }, "Inspect")
          ),
          el("div", { class: "mt-8" }, extLink(t.url)),
          el("div", { class: "mono xs muted mt-8" },
            t.error ? t.error.message : (t.via && t.via.parent ? `via “${t.via.anchor}” from ${pathOf(t.via.parent)} · ${t.slices} slices` : `seed · ${t.slices} slices`)
          )
        ));
      });
      renderClaimsInto(data.claims, $("resClaims"));
      renderTimelineInto(data.timeline, $("resTimeline"));
      setStatus("resStatus", `Visited ${data.stats.pages_fetched} page(s) · extracted ${data.summary.claims} claim(s).`);
      refreshStats();
    } catch (e) {
      setStatus("resStatus", e.message, true);
    } finally {
      btn.disabled = false;
    }
  }

  // ------------------------------------------------------------------ API Lab
  function renderApiPresets() {
    const box = $("apiPresets");
    box.replaceChildren();
    API_PRESETS.forEach((p) => {
      box.append(el("button", {
        type: "button",
        class: "filter-pill",
        onclick: () => {
          $("apiMethod").value = p.method;
          $("apiPath").value = p.path;
          if (p.body) $("apiBody").value = p.body;
        },
      }, p.label));
    });
  }

  async function runApiLab() {
    const method = $("apiMethod").value;
    const path = ($("apiPath").value || "/health").trim();
    const body = method === "POST" ? $("apiBody").value : undefined;
    setStatus("apiMeta", "Sending…");
    try {
      const { data, status, ms } = await api(method, path, body);
      setStatus("apiMeta", `HTTP ${status} · ${ms} ms`);
      $("apiOut").textContent = JSON.stringify(data, null, 2);
    } catch (e) {
      setStatus("apiMeta", `HTTP ${e.status || "ERR"} · ${e.ms || 0} ms · ${e.message}`, true);
      $("apiOut").textContent = JSON.stringify(e.data || { error: e.message }, null, 2);
    }
  }

  // ------------------------------------------------------------------ boot
  async function loadManifest() {
    try {
      const res = await fetch("/ui/media/manifest.json", { cache: "no-store" });
      if (res.ok) state.manifest = await res.json();
    } catch {
      state.manifest = null;
    }
    applyAllMediaSlots();
  }

  function wire() {
    document.querySelectorAll("[data-nav]").forEach((node) => {
      node.addEventListener("click", (e) => {
        e.preventDefault();
        navigate(node.dataset.nav);
      });
    });

    $("mobileMenuBtn").addEventListener("click", () => $("rail").classList.toggle("is-mobile-open"));
    window.addEventListener("scroll", updateRailTheme, { passive: true });
    window.addEventListener("hashchange", () => navigate((location.hash || "#home").slice(1)));

    $("carouselPrev").addEventListener("click", () => {
      state.carouselIdx = (state.carouselIdx - 1 + CAROUSEL_SLIDES.length) % CAROUSEL_SLIDES.length;
      renderCarousel();
    });
    $("carouselNext").addEventListener("click", () => {
      state.carouselIdx = (state.carouselIdx + 1) % CAROUSEL_SLIDES.length;
      renderCarousel();
    });

    $("btnFind").addEventListener("click", runFind);
    $("findQuery").addEventListener("keydown", (e) => { if (e.key === "Enter") runFind(); });
    $("btnFindToClaims").addEventListener("click", () => {
      $("claimsQuery").value = $("findQuery").value;
      if (state.lastFindUrls.length) $("claimsUrls").value = state.lastFindUrls.join("\n");
      navigate("claims");
      if ($("claimsQuery").value.trim()) runClaims();
    });

    $("btnInspect").addEventListener("click", runInspect);
    $("inspectUrl").addEventListener("keydown", (e) => { if (e.key === "Enter") runInspect(); });

    $("btnClaims").addEventListener("click", runClaims);
    $("btnClaimsFill").addEventListener("click", () => {
      const urls = ((state.stats && state.stats.pages) || []).slice(0, 6).map((p) => p.url);
      $("claimsUrls").value = urls.join("\n");
    });

    $("btnResearch").addEventListener("click", runResearch);
    $("indexSearch").addEventListener("input", renderIndexFeed);
    $("btnIndexAdd").addEventListener("click", runIndexAdd);
    $("btnApiSend").addEventListener("click", runApiLab);
    $("btnLogout").addEventListener("click", handleLogout);

    $("modalClose").addEventListener("click", () => $("sliceModal").classList.remove("is-open"));
    $("sliceModal").addEventListener("click", (e) => { if (e.target === $("sliceModal")) $("sliceModal").classList.remove("is-open"); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("sliceModal").classList.remove("is-open"); });

    renderApiPresets();
    const initial = (location.hash || "#home").slice(1);
    navigate(initial);
    refreshAuth();
    loadManifest();
    refreshHealth();
    refreshStats();
  }

  wire();
})();
