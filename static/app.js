(() => {
  const state = {
    auth: { logged_in: false, use_login: false, user: null },
    parsed: null,
    mode: "video", // "video" | "audio"
    audioFormat: "mp3", // "mp3" | "m4a"
    selectedVideoQualityId: null,
    selectedAudioQualityId: null,
    selectedPages: new Set(),
    tasks: [],
    filter: "all",
    qrPollTimer: null,
    currentQrKey: null,
    eventSource: null,
  };

  const $ = (id) => document.getElementById(id);

  // ---- Utilities ----
  function formatBytes(bytes) {
    if (!bytes || bytes <= 0) return "";
    const units = ["B", "KB", "MB", "GB"];
    let val = bytes;
    let i = 0;
    while (val >= 1024 && i < units.length - 1) {
      val /= 1024;
      i++;
    }
    return `${val.toFixed(i >= 2 ? 1 : 0)} ${units[i]}`;
  }

  function proxyImg(url) {
    if (!url) return "";
    return `/api/image-proxy?url=${encodeURIComponent(url)}`;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showToast(msg) {
    const el = document.createElement("div");
    el.className = "toast";
    el.textContent = msg;
    $("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 3000);
  }

  async function api(path, options = {}) {
    const resp = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options,
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `请求失败 (${resp.status})`);
    }
    return data;
  }

  // ---- Theme ----
  function initTheme() {
    const saved = localStorage.getItem("bili_theme") || "light";
    applyTheme(saved);
    $("themeBtn").addEventListener("click", () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      applyTheme(next);
      localStorage.setItem("bili_theme", next);
    });
  }

  function applyTheme(theme) {
    document.documentElement.dataset.theme = theme;
    $("themeIcon").textContent = theme === "dark" ? "☀️" : "🌙";
  }

  // ---- Modals ----
  function openModal(id) {
    $(id).classList.remove("hidden");
  }

  function closeModal(id) {
    $(id).classList.add("hidden");
    if (id === "authModal") {
      stopQrPolling();
    }
  }

  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => closeModal(btn.dataset.close));
  });

  document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) closeModal(backdrop.id);
    });
  });

  // ---- Auth ----
  async function loadAuthStatus(refresh = false) {
    try {
      const data = await api(`/api/auth/status${refresh ? "?refresh=true" : ""}`);
      state.auth = data;
      renderAuthUI();
    } catch (e) {
      console.error(e);
    }
  }

  function renderAuthUI() {
    const btn = $("authBtn");
    const text = $("authBtnText");
    const hint = $("currentModeHint");

    btn.classList.remove("logged-in", "paused-login");
    if (state.auth.logged_in && state.auth.user) {
      if (state.auth.use_login) {
        btn.classList.add("logged-in");
        text.textContent = state.auth.user.uname;
        hint.textContent = `当前：已登录（${state.auth.user.is_vip ? "大会员高清可用" : "1080P 可用"}）`;
      } else {
        btn.classList.add("paused-login");
        text.textContent = `${state.auth.user.uname}（游客中）`;
        hint.textContent = "当前：临时游客模式（可在右上角切回登录态）";
      }
      $("authLoggedInView").classList.remove("hidden");
      $("authLoginView").classList.add("hidden");
      $("userAvatar").src = proxyImg(state.auth.user.face);
      $("userName").textContent = state.auth.user.uname;
      $("userMid").textContent = `UID: ${state.auth.user.mid}`;
      $("useLoginToggle").checked = Boolean(state.auth.use_login_when_available);
      if (state.auth.user.is_vip) {
        $("userVipBadge").textContent = state.auth.user.vip_label || "大会员";
        $("userVipBadge").classList.remove("hidden");
      } else {
        $("userVipBadge").classList.add("hidden");
      }
    } else {
      text.textContent = "游客模式 · 可选登录";
      hint.textContent = "当前：游客模式（免登录直接下载，登录后可解锁 1080P/4K）";
      $("authLoggedInView").classList.add("hidden");
      $("authLoginView").classList.remove("hidden");
    }
  }

  function stopQrPolling() {
    if (state.qrPollTimer) {
      clearInterval(state.qrPollTimer);
      state.qrPollTimer = null;
    }
    state.currentQrKey = null;
  }

  async function startQrLogin() {
    stopQrPolling();
    $("biliQrImg").classList.add("hidden");
    $("biliQrLoading").classList.remove("hidden");
    $("biliQrLoading").textContent = "正在获取二维码...";
    $("biliQrStatus").className = "qr-status";
    $("biliQrStatus").textContent = "请打开哔哩哔哩手机 App 扫一扫";

    try {
      const data = await api("/api/auth/qr/generate", { method: "POST" });
      state.currentQrKey = data.qrcode_key;
      $("biliQrImg").src = data.qr_svg;
      $("biliQrImg").classList.remove("hidden");
      $("biliQrLoading").classList.add("hidden");

      state.qrPollTimer = setInterval(async () => {
        if (!state.currentQrKey) return;
        try {
          const res = await api(`/api/auth/qr/poll?qrcode_key=${encodeURIComponent(state.currentQrKey)}`);
          const statusEl = $("biliQrStatus");
          statusEl.textContent = res.message || "";
          if (res.status === "scanned") {
            statusEl.className = "qr-status ok";
          } else if (res.status === "expired") {
            statusEl.className = "qr-status warn";
            stopQrPolling();
          } else if (res.status === "confirmed") {
            statusEl.className = "qr-status ok";
            stopQrPolling();
            await loadAuthStatus(true);
            showToast("B 站账号登录成功！重新解析链接即可解锁更高清晰度");
            closeModal("authModal");
            if (state.parsed && $("urlInput").value.trim()) {
              handleParse();
            }
          }
        } catch (err) {
          console.error(err);
        }
      }, 2000);
    } catch (e) {
      $("biliQrLoading").textContent = "二维码获取失败";
      $("biliQrStatus").textContent = e.message;
      $("biliQrStatus").className = "qr-status warn";
    }
  }

  function openAuthModal() {
    openModal("authModal");
    if (!state.auth.logged_in) {
      switchAuthTab("qr");
      startQrLogin();
    }
  }

  function switchAuthTab(tab) {
    document.querySelectorAll(".modal-tab").forEach((b) => {
      b.classList.toggle("active", b.dataset.authTab === tab);
    });
    $("qrTabPane").classList.toggle("hidden", tab !== "qr");
    $("cookieTabPane").classList.toggle("hidden", tab !== "cookie");
    if (tab === "qr") {
      if (!state.currentQrKey) startQrLogin();
    } else {
      stopQrPolling();
    }
  }

  $("authBtn").addEventListener("click", openAuthModal);
  $("inlineLoginBtn").addEventListener("click", openAuthModal);
  $("refreshQrBtn").addEventListener("click", startQrLogin);

  document.querySelectorAll(".modal-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchAuthTab(btn.dataset.authTab));
  });

  $("importCookieBtn").addEventListener("click", async () => {
    const val = $("cookieTextarea").value.trim();
    const errEl = $("cookieError");
    errEl.classList.add("hidden");
    if (!val) {
      errEl.textContent = "请先粘贴 Cookie 或 SESSDATA";
      errEl.classList.remove("hidden");
      return;
    }
    $("importCookieBtn").disabled = true;
    try {
      await api("/api/auth/cookie", {
        method: "POST",
        body: JSON.stringify({ cookie: val }),
      });
      $("cookieTextarea").value = "";
      await loadAuthStatus(true);
      showToast("Cookie 验证成功！");
      closeModal("authModal");
      if (state.parsed && $("urlInput").value.trim()) {
        handleParse();
      }
    } catch (e) {
      errEl.textContent = e.message;
      errEl.classList.remove("hidden");
    } finally {
      $("importCookieBtn").disabled = false;
    }
  });

  $("useLoginToggle").addEventListener("change", async (e) => {
    try {
      const data = await api("/api/auth/mode", {
        method: "POST",
        body: JSON.stringify({ enabled: e.target.checked }),
      });
      state.auth = data;
      renderAuthUI();
      showToast(e.target.checked ? "已切换为登录态下载" : "已临时切换为游客模式");
      if (state.parsed && $("urlInput").value.trim()) {
        handleParse();
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  $("logoutBtn").addEventListener("click", async () => {
    try {
      const data = await api("/api/auth/logout", { method: "POST" });
      state.auth = data;
      renderAuthUI();
      showToast("已退出登录并清除本地 Cookie");
      closeModal("authModal");
      if (state.parsed && $("urlInput").value.trim()) {
        handleParse();
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  // ---- LAN & Settings Modals ----
  $("lanBtn").addEventListener("click", async () => {
    openModal("lanModal");
    try {
      const info = await api("/api/network-info");
      $("lanQrImg").src = info.qr_svg;
      $("lanUrlInput").value = info.lan_url;
    } catch (e) {
      showToast("获取局域网信息失败");
    }
  });

  $("copyLanUrlBtn").addEventListener("click", async () => {
    const val = $("lanUrlInput").value;
    try {
      await navigator.clipboard.writeText(val);
      showToast("局域网地址已复制");
    } catch {
      $("lanUrlInput").select();
      document.execCommand("copy");
      showToast("局域网地址已复制");
    }
  });

  $("settingsBtn").addEventListener("click", async () => {
    $("settingsError").classList.add("hidden");
    openModal("settingsModal");
    try {
      const cfg = await api("/api/settings");
      $("downloadDirInput").value = cfg.download_dir;
      $("maxConcurrentInput").value = String(cfg.max_concurrent);
    } catch (e) {
      showToast("加载设置失败");
    }
  });

  $("saveSettingsBtn").addEventListener("click", async () => {
    const errEl = $("settingsError");
    errEl.classList.add("hidden");
    try {
      await api("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          download_dir: $("downloadDirInput").value.trim(),
          max_concurrent: Number($("maxConcurrentInput").value),
        }),
      });
      showToast("设置已保存");
      closeModal("settingsModal");
    } catch (e) {
      errEl.textContent = e.message;
      errEl.classList.remove("hidden");
    }
  });

  // ---- Input & Parse ----
  function syncClearBtn() {
    $("clearInputBtn").classList.toggle("hidden", !$("urlInput").value);
  }

  $("urlInput").addEventListener("input", syncClearBtn);
  $("urlInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") handleParse();
  });

  $("clearInputBtn").addEventListener("click", () => {
    $("urlInput").value = "";
    syncClearBtn();
    $("urlInput").focus();
  });

  $("pasteBtn").addEventListener("click", async () => {
    try {
      const text = await navigator.clipboard.readText();
      if (text) {
        $("urlInput").value = text.trim();
        syncClearBtn();
        handleParse();
      } else {
        showToast("剪贴板为空");
      }
    } catch {
      showToast("浏览器限制读取剪贴板，请直接按 Ctrl+V 粘贴");
      $("urlInput").focus();
    }
  });

  $("parseBtn").addEventListener("click", handleParse);

  async function handleParse() {
    const raw = $("urlInput").value.trim();
    const errEl = $("parseError");
    errEl.classList.add("hidden");
    if (!raw) {
      errEl.textContent = "请先粘贴 B 站视频链接或 BV 号";
      errEl.classList.remove("hidden");
      return;
    }

    const btn = $("parseBtn");
    btn.disabled = true;
    btn.querySelector(".btn-text").textContent = "解析中...";
    btn.querySelector(".spinner").classList.remove("hidden");

    try {
      const data = await api("/api/parse", {
        method: "POST",
        body: JSON.stringify({ input: raw }),
      });
      state.parsed = data;
      state.selectedVideoQualityId = data.video_qualities[0]?.id || null;
      state.selectedAudioQualityId = data.audio_qualities[0]?.id || null;
      state.selectedPages = new Set([data.current_page || 1]);
      renderParsedResult();
      $("resultCard").classList.remove("hidden");
      $("resultCard").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) {
      errEl.textContent = e.message;
      errEl.classList.remove("hidden");
    } finally {
      btn.disabled = false;
      btn.querySelector(".btn-text").textContent = "解析视频";
      btn.querySelector(".spinner").classList.add("hidden");
    }
  }

  function renderParsedResult() {
    const p = state.parsed;
    if (!p) return;

    $("videoCover").src = proxyImg(p.cover);
    $("videoDuration").textContent = p.duration_text || "--:--";
    $("videoTitle").textContent = p.title;
    $("videoUploader").textContent = `UP：${p.uploader}`;
    $("videoBvid").textContent = p.bvid || "Bilibili";

    const badge = $("videoAuthBadge");
    badge.className = "meta-chip " + (p.using_login ? "login-ok" : "guest-tag");
    badge.textContent = p.using_login ? "登录态解析" : "游客模式解析";

    const maxH = p.video_qualities[0]?.height || 0;
    $("guestUpgradeHint").classList.toggle("hidden", p.using_login || maxH >= 1080);

    renderQualityGrids();
    renderParts();
    updateDownloadSummary();
  }

  function renderQualityGrids() {
    const p = state.parsed;
    if (!p) return;

    // Video qualities
    const vGrid = $("videoQualityGrid");
    vGrid.innerHTML = "";
    if (!p.video_qualities.length) {
      vGrid.innerHTML = `<div class="muted-count">未找到可用视频清晰度</div>`;
    } else {
      for (const q of p.video_qualities) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "quality-item" + (q.id === state.selectedVideoQualityId ? " active" : "");
        const sizeStr = q.estimated_size ? `约 ${formatBytes(q.estimated_size)}` : "大小未知";
        const fpsStr = q.fps ? `${q.fps}fps` : "";
        btn.innerHTML = `
          <div class="q-top">
            <span class="q-label">${escapeHtml(q.label)}</span>
            ${q.codec ? `<span class="q-badge">${escapeHtml(q.codec)}</span>` : ""}
          </div>
          <div class="q-sub">${[fpsStr, sizeStr].filter(Boolean).join(" · ")}</div>
        `;
        btn.addEventListener("click", () => {
          state.selectedVideoQualityId = q.id;
          renderQualityGrids();
          updateDownloadSummary();
        });
        vGrid.appendChild(btn);
      }
    }

    // Audio qualities
    const aGrid = $("audioQualityGrid");
    aGrid.innerHTML = "";
    for (const q of p.audio_qualities) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "quality-item" + (q.id === state.selectedAudioQualityId ? " active" : "");
      const sizeStr = q.estimated_size ? `约 ${formatBytes(q.estimated_size)}` : "";
      btn.innerHTML = `
        <div class="q-top">
          <span class="q-label">${escapeHtml(q.label)}</span>
        </div>
        <div class="q-sub">${sizeStr || "原始音轨提取"}</div>
      `;
      btn.addEventListener("click", () => {
        state.selectedAudioQualityId = q.id;
        renderQualityGrids();
        updateDownloadSummary();
      });
      aGrid.appendChild(btn);
    }
  }

  function renderParts() {
    const p = state.parsed;
    const section = $("partsSection");
    if (!p || !p.is_multi_part) {
      section.classList.add("hidden");
      return;
    }
    section.classList.remove("hidden");
    $("partsFilter").classList.toggle("hidden", p.pages.length <= 8);
    const keyword = $("partsFilter").value.trim().toLowerCase();

    $("partsSummary").textContent = `共 ${p.pages.length} 集，已选 ${state.selectedPages.size} 集`;
    const list = $("partsList");
    list.innerHTML = "";

    for (const part of p.pages) {
      if (keyword && !part.title.toLowerCase().includes(keyword) && !`p${part.page}`.includes(keyword)) {
        continue;
      }
      const checked = state.selectedPages.has(part.page);
      const label = document.createElement("label");
      label.className = "part-item" + (checked ? " checked" : "");
      label.innerHTML = `
        <input type="checkbox" ${checked ? "checked" : ""} />
        <span class="part-num">P${part.page}</span>
        <span class="part-name" title="${escapeHtml(part.title)}">${escapeHtml(part.title)}</span>
        <span class="part-dur">${escapeHtml(part.duration_text)}</span>
      `;
      label.querySelector("input").addEventListener("change", (e) => {
        if (e.target.checked) state.selectedPages.add(part.page);
        else state.selectedPages.delete(part.page);
        renderParts();
        updateDownloadSummary();
      });
      list.appendChild(label);
    }
  }

  $("partsFilter").addEventListener("input", renderParts);
  $("selectCurrentPartBtn").addEventListener("click", () => {
    if (!state.parsed) return;
    state.selectedPages = new Set([state.parsed.current_page || 1]);
    renderParts();
    updateDownloadSummary();
  });
  $("selectAllPartsBtn").addEventListener("click", () => {
    if (!state.parsed) return;
    state.selectedPages = new Set(state.parsed.pages.map((x) => x.page));
    renderParts();
    updateDownloadSummary();
  });
  $("clearAllPartsBtn").addEventListener("click", () => {
    state.selectedPages.clear();
    renderParts();
    updateDownloadSummary();
  });

  // Mode & audio format toggles
  document.querySelectorAll(".seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.mode = btn.dataset.mode;
      document.querySelectorAll(".seg-btn").forEach((b) => b.classList.toggle("active", b === btn));
      $("videoOptions").classList.toggle("hidden", state.mode !== "video");
      $("audioOptions").classList.toggle("hidden", state.mode !== "audio");
      updateDownloadSummary();
    });
  });

  document.querySelectorAll(".format-pill").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.audioFormat = btn.dataset.audioFmt;
      document.querySelectorAll(".format-pill").forEach((b) => b.classList.toggle("active", b === btn));
      updateDownloadSummary();
    });
  });

  function updateDownloadSummary() {
    const p = state.parsed;
    if (!p) return;
    const count = p.is_multi_part ? state.selectedPages.size : 1;
    const btn = $("startDownloadBtn");
    btn.disabled = count === 0;

    if (state.mode === "video") {
      const q = p.video_qualities.find((x) => x.id === state.selectedVideoQualityId);
      const qName = q ? q.label : "默认清晰度";
      $("downloadSummary").textContent =
        count > 1
          ? `将批量下载 ${count} 个分 P · MP4 视频（${qName}）`
          : `将下载 MP4 视频（${qName}，自动音画合并）`;
      btn.textContent = count > 1 ? `批量加入队列（${count} 集）` : `开始下载 MP4`;
    } else {
      const q = p.audio_qualities.find((x) => x.id === state.selectedAudioQualityId);
      const qName = q ? q.label : "最高音质";
      const fmt = state.audioFormat.toUpperCase();
      $("downloadSummary").textContent =
        count > 1
          ? `将批量提取 ${count} 个分 P · ${fmt} 音频（${qName}）`
          : `将提取 ${fmt} 纯音频（${qName}）`;
      btn.textContent = count > 1 ? `批量提取 ${fmt}（${count} 集）` : `开始下载 ${fmt}`;
    }
  }

  $("startDownloadBtn").addEventListener("click", async () => {
    const p = state.parsed;
    if (!p) return;
    const pagesToDownload = p.is_multi_part
      ? p.pages.filter((x) => state.selectedPages.has(x.page))
      : [p.pages[0]];

    if (!pagesToDownload.length) {
      showToast("请至少选择一个分 P");
      return;
    }

    const isBatch = pagesToDownload.length > 1 || (p.is_multi_part && pagesToDownload[0].page !== p.current_page);
    let qualityLabel = "";
    let formatSelector = "best";
    let audioQuality = "192";

    if (state.mode === "video") {
      const q = p.video_qualities.find((x) => x.id === state.selectedVideoQualityId);
      qualityLabel = q ? q.label : "最高清晰度";
      formatSelector = q ? (isBatch ? q.batch_selector : q.format_selector) : "bestvideo+bestaudio/best";
    } else {
      const q = p.audio_qualities.find((x) => x.id === state.selectedAudioQualityId);
      qualityLabel = `${state.audioFormat.toUpperCase()} · ${q ? q.label : "最高音质"}`;
      formatSelector = q ? (isBatch ? q.batch_selector : q.format_selector) : "bestaudio/best";
      audioQuality = q ? q.preferred_quality : "192";
    }

    const items = pagesToDownload.map((part) => ({
      url: part.url,
      bvid: p.bvid,
      title: p.title,
      part_title: p.is_multi_part ? part.title : "",
      page: part.page,
      is_multi_part: p.is_multi_part,
      cover: p.cover,
      uploader: p.uploader,
      mode: state.mode,
      quality_label: qualityLabel,
      format_selector: formatSelector,
      audio_format: state.audioFormat,
      audio_quality: audioQuality,
    }));

    $("startDownloadBtn").disabled = true;
    try {
      await api("/api/tasks", {
        method: "POST",
        body: JSON.stringify({ items }),
      });
      showToast(items.length > 1 ? `已添加 ${items.length} 个任务到下载队列` : "已开始下载任务");
      await loadTasks();
    } catch (e) {
      showToast(e.message);
    } finally {
      updateDownloadSummary();
    }
  });

  // ---- Tasks & SSE ----
  async function loadTasks() {
    try {
      const data = await api("/api/tasks");
      state.tasks = data.tasks || [];
      renderTasks();
    } catch (e) {
      console.error(e);
    }
  }

  function upsertTask(task) {
    const idx = state.tasks.findIndex((t) => t.id === task.id);
    if (idx >= 0) {
      state.tasks[idx] = { ...state.tasks[idx], ...task };
    } else {
      state.tasks.unshift(task);
    }
    renderTasks();
  }

  function connectSSE() {
    if (state.eventSource) state.eventSource.close();
    const es = new EventSource("/api/events");
    state.eventSource = es;

    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === "task_update" && msg.data) {
          upsertTask(msg.data);
        } else if (msg.type === "task_deleted" && msg.data?.id) {
          state.tasks = state.tasks.filter((t) => t.id !== msg.data.id);
          renderTasks();
        } else if (msg.type === "tasks_cleared" && Array.isArray(msg.data?.ids)) {
          const rm = new Set(msg.data.ids);
          state.tasks = state.tasks.filter((t) => !rm.has(t.id));
          renderTasks();
        }
      } catch (e) {
        console.error(e);
      }
    };

    es.onerror = () => {
      es.close();
      setTimeout(connectSSE, 3000);
    };
  }

  const STATUS_TEXT = {
    queued: "排队中",
    downloading: "下载中",
    merging: "合并封装中...",
    completed: "已完成",
    failed: "失败",
    cancelled: "已取消",
  };

  function renderTasks() {
    const activeCount = state.tasks.filter((t) =>
      ["queued", "downloading", "merging"].includes(t.status)
    ).length;
    const doneCount = state.tasks.filter((t) => t.status === "completed").length;

    $("countAll").textContent = state.tasks.length;
    $("countActive").textContent = activeCount;
    $("countDone").textContent = doneCount;

    const filtered = state.tasks.filter((t) => {
      if (state.filter === "active") return ["queued", "downloading", "merging"].includes(t.status);
      if (state.filter === "completed") return t.status === "completed";
      return true;
    });

    const list = $("taskList");
    if (!filtered.length) {
      list.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">📺</div>
          <p>${state.tasks.length ? "当前筛选条件下暂无任务" : "还没有下载任务，在上方粘贴 B 站链接即可开始"}</p>
        </div>
      `;
      return;
    }

    list.innerHTML = filtered
      .map((t) => {
        const displayTitle =
          t.is_multi_part && t.part_title ? `${t.title} · P${t.page} ${t.part_title}` : t.title;
        const typeLabel = t.mode === "video" ? "MP4 视频" : `${(t.audio_format || "mp3").toUpperCase()} 音频`;
        const pct = Math.min(100, Math.max(0, Number(t.progress || 0)));
        const fillCls = t.status === "completed" ? "done" : t.status === "failed" || t.status === "cancelled" ? "err" : "";

        let statsText = "";
        if (t.status === "downloading") {
          const bytesStr = t.total_bytes
            ? `${formatBytes(t.downloaded_bytes)} / ${formatBytes(t.total_bytes)}`
            : formatBytes(t.downloaded_bytes);
          statsText = `${pct.toFixed(1)}%${bytesStr ? " · " + bytesStr : ""}`;
        } else if (t.status === "merging") {
          statsText = "正在使用 FFmpeg 合并处理...";
        } else if (t.status === "completed") {
          statsText = `${t.file_name || ""}${t.file_size ? " · " + formatBytes(t.file_size) : ""}`;
        } else if (t.status === "queued") {
          statsText = "等待队列空闲后自动开始";
        }

        const speedEta = [t.speed, t.eta ? `剩余 ${t.eta}` : ""].filter(Boolean).join(" · ");

        let actionsHtml = "";
        if (["queued", "downloading", "merging"].includes(t.status)) {
          actionsHtml = `<button class="mini-btn danger-mini" data-act="cancel" data-id="${t.id}">取消</button>`;
        } else if (t.status === "completed") {
          actionsHtml = `
            <a class="mini-btn primary-mini" href="/api/tasks/${t.id}/file" download>下载到本设备</a>
            <button class="mini-btn" data-act="folder" data-id="${t.id}">打开文件夹</button>
            <button class="mini-btn danger-mini" data-act="delete" data-id="${t.id}" title="仅移除记录">移除</button>
          `;
        } else {
          actionsHtml = `
            <button class="mini-btn" data-act="retry" data-id="${t.id}">重试</button>
            <button class="mini-btn danger-mini" data-act="delete" data-id="${t.id}">删除</button>
          `;
        }

        return `
          <div class="task-item">
            <div class="task-thumb">
              ${t.cover ? `<img src="${proxyImg(t.cover)}" alt="" referrerpolicy="no-referrer" />` : ""}
            </div>
            <div class="task-body">
              <div class="task-top">
                <div class="task-title" title="${escapeHtml(displayTitle)}">${escapeHtml(displayTitle)}</div>
              </div>
              <div class="task-badges">
                <span class="badge ${t.mode}">${typeLabel}</span>
                ${t.quality_label ? `<span class="meta-chip">${escapeHtml(t.quality_label)}</span>` : ""}
                <span class="badge status-${t.status}">${STATUS_TEXT[t.status] || t.status}</span>
              </div>
              <div class="progress-track">
                <div class="progress-fill ${fillCls}" style="width: ${pct}%"></div>
              </div>
              <div class="task-stats">
                <span>${escapeHtml(statsText)}</span>
                <span>${escapeHtml(speedEta)}</span>
              </div>
              ${t.error ? `<div class="task-error">${escapeHtml(t.error)}</div>` : ""}
            </div>
            <div class="task-actions">${actionsHtml}</div>
          </div>
        `;
      })
      .join("");
  }

  $("taskList").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-act]");
    if (!btn) return;
    const { act, id } = btn.dataset;
    try {
      if (act === "cancel") {
        await api(`/api/tasks/${id}/cancel`, { method: "POST" });
        showToast("已请求取消任务");
      } else if (act === "retry") {
        await api(`/api/tasks/${id}/retry`, { method: "POST" });
        showToast("已重新加入下载队列");
      } else if (act === "folder") {
        await api(`/api/tasks/${id}/open-folder`, { method: "POST" });
      } else if (act === "delete") {
        await api(`/api/tasks/${id}`, { method: "DELETE" });
      }
    } catch (err) {
      showToast(err.message);
    }
  });

  document.querySelectorAll(".filter-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      state.filter = tab.dataset.filter;
      document.querySelectorAll(".filter-tab").forEach((t) => t.classList.toggle("active", t === tab));
      renderTasks();
    });
  });

  $("openDownloadDirBtn").addEventListener("click", async () => {
    try {
      await api("/api/settings/open-download-dir", { method: "POST" });
    } catch (err) {
      showToast(err.message);
    }
  });

  $("clearFinishedBtn").addEventListener("click", async () => {
    try {
      const res = await api("/api/tasks/clear-finished", { method: "POST" });
      showToast(res.cleared ? `已清理 ${res.cleared} 条历史记录` : "没有可清理的已完成记录");
      await loadTasks();
    } catch (err) {
      showToast(err.message);
    }
  });

  // ---- Boot ----
  initTheme();
  loadAuthStatus();
  loadTasks();
  connectSSE();
})();
