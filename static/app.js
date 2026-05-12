const fileInput = document.querySelector("[data-file-input]");
const fileLabel = document.querySelector("[data-file-label]");
const templateSelect = document.querySelector("[data-template-select]");
const keywordsInput = document.querySelector("[data-keywords-input]");
const templateHint = document.querySelector("[data-template-hint]");
const sourceCheckboxes = Array.from(document.querySelectorAll("[data-source-checkbox]"));
const selectedSitesLabel = document.querySelector("[data-selected-sites]");
const siteActionButtons = Array.from(document.querySelectorAll("[data-select-sites]"));
const sourceLinks = Array.from(document.querySelectorAll("[data-source-link]"));
const sourceCards = Array.from(document.querySelectorAll("[data-source-card]"));
const paramBlocks = Array.from(document.querySelectorAll("[data-source-param]"));
const amapMapEl = document.querySelector("[data-amap-map]");
const amapPolygonEl = document.querySelector("[data-amap-polygon]");
const amapStatusEl = document.querySelector("[data-amap-status]");
const amapDrawBtn = document.querySelector("[data-amap-draw]");
const amapClearBtn = document.querySelector("[data-amap-clear]");
const amapTemplateSelect = document.querySelector("[data-amap-template-select]");
const amapKeywordsInput = document.querySelector("[data-amap-keywords-input]");
const amapTemplateHint = document.querySelector("[data-amap-template-hint]");
const csWidget = document.querySelector("[data-cs-widget]");
const csOpenBtn = document.querySelector("[data-cs-open]");
const csCloseBtn = document.querySelector("[data-cs-close]");
const csBody = document.querySelector("[data-cs-body]");
const csForm = document.querySelector("[data-cs-form]");
const csInput = document.querySelector("[data-cs-input]");
const csHandoffBtn = document.querySelector("[data-cs-handoff]");
const csUserLabel = document.querySelector("[data-cs-user-label]");
const dashboardViewLinks = Array.from(document.querySelectorAll("[data-view-link]"));
const workspaceSection = document.querySelector("[data-workspace-section]");
const workspaceViewPanels = Array.from(document.querySelectorAll("[data-workspace-view]"));
const pageViewSections = Array.from(document.querySelectorAll("[data-view]"));
const localWorkspacePanel = document.querySelector('[data-workspace-view="local"]');
const csAdminTokenMeta = document.querySelector('meta[name="cs-admin-token"]');

function csAdminToken() {
    return (csAdminTokenMeta?.content || "").trim();
}

function authorizedCsHeaders(extraHeaders = {}) {
    const headers = new Headers(extraHeaders);
    const token = csAdminToken();
    if (token) {
        headers.set("X-Admin-Token", token);
    }
    return headers;
}

async function authorizedCsFetch(url, options = {}) {
    return fetch(url, {
        ...options,
        headers: authorizedCsHeaders(options.headers || {}),
    });
}

function forceLocalWorkspaceVisible() {
    if (workspaceSection) {
        workspaceSection.style.display = "";
        workspaceSection.classList.add("is-single-view");
    }
    workspaceViewPanels.forEach((panel) => {
        panel.style.display = panel.dataset.workspaceView === "local" ? "" : "none";
    });
    pageViewSections.forEach((section) => {
        section.style.display = "none";
    });
    if (localWorkspacePanel) {
        localWorkspacePanel.style.display = "";
    }
}

function setupDashboardViews() {
    if (!dashboardViewLinks.length) return;

    /* cs_lab：仅知识库 / 客服记录 / AI 客服，无工作台多视图 */
    const workspaceViews = new Set([]);

    function setActiveLink(view) {
        dashboardViewLinks.forEach((link) => {
            link.classList.toggle("is-active", link.dataset.viewLink === view);
        });
    }

    function setView(view) {
        if (csWidget) {
            if (view === "cs") {
                csWidget.classList.add("is-page", "is-open");
                csWidget.setAttribute("aria-hidden", "false");
            } else if (csWidget.classList.contains("is-page")) {
                csWidget.classList.remove("is-page", "is-open");
                csWidget.setAttribute("aria-hidden", "true");
            }
        }

        if (workspaceViews.has(view)) {
            if (workspaceSection) {
                workspaceSection.style.display = "";
                workspaceSection.classList.add("is-single-view");
            }
            workspaceViewPanels.forEach((panel) => {
                panel.style.display = panel.dataset.workspaceView === view ? "" : "none";
            });
            pageViewSections.forEach((section) => {
                section.style.display = section.dataset.view === view ? "" : "none";
            });
        } else {
            if (workspaceSection) {
                workspaceSection.style.display = "none";
                workspaceSection.classList.remove("is-single-view");
            }
            pageViewSections.forEach((section) => {
                section.style.display = section.dataset.view === view ? "" : "none";
            });
        }
        setActiveLink(view);
        if (window.location.hash !== `#${view}`) {
            history.replaceState(null, "", `#${view}`);
        }
    }

    function ensureNotBlank() {
        const visibleWorkspacePanel = workspaceViewPanels.some((panel) => panel.style.display !== "none");
        const visiblePageSection = pageViewSections.some((section) => section.style.display !== "none");
        const workspaceVisible = !workspaceSection || workspaceSection.style.display !== "none";
        if (!visiblePageSection && (!workspaceVisible || !visibleWorkspacePanel)) {
            setView("kb");
        }
    }

    dashboardViewLinks.forEach((link) => {
        link.addEventListener("click", (event) => {
            event.preventDefault();
            const view = link.dataset.viewLink || "kb";
            setView(view);
        });
    });
    if (csOpenBtn) {
        csOpenBtn.addEventListener("click", (event) => {
            event.preventDefault();
            setView("cs");
        });
    }

    const initial = (window.location.hash || "").replace("#", "");
    const valid = new Set(["cs", "kb", "cslog"]);
    if (initial && valid.has(initial)) {
        setView(initial);
    } else {
        setView("kb");
    }
    ensureNotBlank();
    window.addEventListener("hashchange", () => {
        const next = (window.location.hash || "").replace("#", "");
        if (next && valid.has(next)) {
            setView(next);
            return;
        }
        ensureNotBlank();
    });
}

if (fileInput && fileLabel) {
    fileInput.addEventListener("change", () => {
        const file = fileInput.files && fileInput.files[0];
        fileLabel.textContent = file ? file.name : "閫夋嫨 CSV / JSON 鏂囦欢";
    });

    const uploadBox = fileInput.closest(".upload-box");
    if (uploadBox) {
        const setDragging = (active) => {
            uploadBox.classList.toggle("is-dragging", active);
        };

        ["dragenter", "dragover"].forEach((evt) => {
            uploadBox.addEventListener(evt, (event) => {
                event.preventDefault();
                event.stopPropagation();
                setDragging(true);
            });
        });

        ["dragleave", "drop"].forEach((evt) => {
            uploadBox.addEventListener(evt, (event) => {
                event.preventDefault();
                event.stopPropagation();
                setDragging(false);
            });
        });

        uploadBox.addEventListener("drop", (event) => {
            const dropped = event.dataTransfer?.files?.[0];
            if (!dropped) {
                return;
            }
            const name = (dropped.name || "").toLowerCase();
            if (!name.endsWith(".csv") && !name.endsWith(".json")) {
                return;
            }
            const bucket = new DataTransfer();
            bucket.items.add(dropped);
            fileInput.files = bucket.files;
            fileLabel.textContent = dropped.name;
        });
    }
}

function syncCollectorParams() {
    if (!paramBlocks.length || !sourceCheckboxes.length) {
        return;
    }

    const selected = new Set(
        sourceCheckboxes.filter((checkbox) => checkbox.checked).map((checkbox) => (checkbox.value || "").trim()),
    );

    paramBlocks.forEach((block) => {
        const key = (block.dataset.sourceParam || "").trim();
        if (!key) return;

        const enabled = selected.has(key);
        block.classList.toggle("is-disabled", !enabled);

        const fields = Array.from(block.querySelectorAll("input, select, textarea"));
        fields.forEach((field) => {
            field.disabled = !enabled;
        });

        // 鏈惎鐢ㄦ椂闅愯棌锛堜繚鐣欏崰浣嶄細璁╀汉璇В鈥滄€庝箞杩樻湁杩欎簺鈥濓級
        block.style.display = enabled ? "" : "none";
    });
}

function setupResultFilters() {
    const table = document.querySelector("[data-results-table]");
    const tools = document.querySelector("[data-table-tools]");
    const pagination = document.querySelector("[data-result-pagination]");
    if (!table || !tools) {
        return;
    }

    const visibleCountEl = tools.querySelector("[data-visible-count]");
    const inputs = Array.from(tools.querySelectorAll("[data-filter]"));
    const headerCells = Array.from(table.querySelectorAll("thead th")).map((th) => (th.textContent || "").trim());
    const bodyRows = Array.from(table.querySelectorAll("tbody tr[data-result-row]"));

    function colIndex(name) {
        return headerCells.indexOf(name);
    }

    const idxPriority = colIndex("跟进优先级");
    const idxProbability = colIndex("硅藻板潜力等级");
    const idxMode = colIndex("璇嗗埆妯″紡");
    const pageSize = 10;
    let currentPage = 1;

    function cellText(row, idx) {
        if (idx < 0) {
            return "";
        }
        const cell = row.querySelectorAll("td")[idx];
        return (cell?.textContent || "").trim();
    }

    function rowText(row) {
        return (row.textContent || "").replace(/\s+/g, " ").trim();
    }

    function currentFilters() {
        const state = { priority: "", probability: "", mode: "", query: "" };
        inputs.forEach((el) => {
            const key = el.dataset.filter;
            if (!key) return;
            state[key] = (el.value || "").trim();
        });
        state.query = (state.query || "").toLowerCase();
        return state;
    }

    function renderPagination(totalRows, totalPages) {
        if (!pagination) return;
        pagination.innerHTML = "";
        if (totalRows <= pageSize) return;

        const prevBtn = document.createElement("button");
        prevBtn.type = "button";
        prevBtn.className = "secondary-btn";
        prevBtn.textContent = "上一页";
        prevBtn.disabled = currentPage <= 1;
        prevBtn.addEventListener("click", () => {
            if (currentPage <= 1) return;
            currentPage -= 1;
            apply(false);
        });
        pagination.appendChild(prevBtn);

        for (let i = 1; i <= totalPages; i += 1) {
            const pageBtn = document.createElement("button");
            pageBtn.type = "button";
            pageBtn.className = `secondary-btn${i === currentPage ? " is-active" : ""}`;
            pageBtn.textContent = String(i);
            pageBtn.addEventListener("click", () => {
                currentPage = i;
                apply(false);
            });
            pagination.appendChild(pageBtn);
        }

        const nextBtn = document.createElement("button");
        nextBtn.type = "button";
        nextBtn.className = "secondary-btn";
        nextBtn.textContent = "下一页";
        nextBtn.disabled = currentPage >= totalPages;
        nextBtn.addEventListener("click", () => {
            if (currentPage >= totalPages) return;
            currentPage += 1;
            apply(false);
        });
        pagination.appendChild(nextBtn);
    }

    function apply(resetPage = false) {
        if (resetPage) currentPage = 1;
        const f = currentFilters();
        const matchedRows = [];
        bodyRows.forEach((row) => {
            const pri = cellText(row, idxPriority);
            const prob = cellText(row, idxProbability);
            const mode = cellText(row, idxMode);

            let ok = true;
            if (f.priority && pri !== f.priority) ok = false;
            if (ok && f.probability && prob !== f.probability) ok = false;
            if (ok && f.mode && mode !== f.mode) ok = false;
            if (ok && f.query) {
                ok = rowText(row).toLowerCase().includes(f.query);
            }

            if (ok) {
                matchedRows.push(row);
            } else {
                row.style.display = "none";
            }
        });

        const visible = matchedRows.length;
        const totalPages = Math.max(1, Math.ceil(visible / pageSize));
        if (currentPage > totalPages) currentPage = totalPages;
        const start = (currentPage - 1) * pageSize;
        const end = start + pageSize;

        matchedRows.forEach((row, idx) => {
            row.style.display = idx >= start && idx < end ? "" : "none";
        });

        renderPagination(visible, totalPages);
        if (visibleCountEl) {
            visibleCountEl.textContent = String(visible);
        }
    }

    inputs.forEach((el) => {
        el.addEventListener("input", () => apply(true));
        el.addEventListener("change", () => apply(true));
    });
    apply(true);
}

function syncKeywordTemplate() {
    if (!templateSelect) {
        return;
    }

    const selectedOption = templateSelect.options[templateSelect.selectedIndex];
    const description = selectedOption?.dataset.description || "";
    const keywords = selectedOption?.dataset.keywords || "";
    const isCustom = selectedOption?.value === "custom";

    if (templateHint) {
        templateHint.textContent = description;
    }

    if (!keywordsInput || isCustom || !keywords) {
        return;
    }

    keywordsInput.value = keywords;
}

if (templateSelect) {
    syncKeywordTemplate();
    templateSelect.addEventListener("change", syncKeywordTemplate);
}

function syncAmapKeywordTemplate() {
    if (!amapTemplateSelect) {
        return;
    }
    const selectedOption = amapTemplateSelect.options[amapTemplateSelect.selectedIndex];
    const description = selectedOption?.dataset.description || "";
    const keywords = selectedOption?.dataset.keywords || "";
    const isCustom = selectedOption?.value === "custom";

    if (amapTemplateHint) {
        amapTemplateHint.textContent = description;
    }
    if (!amapKeywordsInput || isCustom || !keywords) {
        return;
    }
    amapKeywordsInput.value = keywords;
}

if (amapTemplateSelect) {
    syncAmapKeywordTemplate();
    amapTemplateSelect.addEventListener("change", syncAmapKeywordTemplate);
}

function syncSelectedSites() {
    if (!selectedSitesLabel) {
        return;
    }

    const selected = sourceCheckboxes
        .filter((checkbox) => checkbox.checked)
        .map((checkbox) => checkbox.dataset.sourceLabel || checkbox.name);

    if (!selected.length) {
        selectedSitesLabel.textContent = "当前未选择任何网站，请至少勾选一个再开始采集。";
        return;
    }

    selectedSitesLabel.textContent = `已选择 ${selected.length} 个网站：${selected.join("、")}`;
}

function syncSourceCards() {
    if (!sourceCards.length) {
        return;
    }

    sourceCards.forEach((card) => {
        const checkbox = card.querySelector("[data-source-checkbox]");
        card.classList.toggle("is-selected", Boolean(checkbox && checkbox.checked));
    });
}

if (sourceCheckboxes.length) {
    syncSelectedSites();
    syncSourceCards();
    syncCollectorParams();

    sourceCheckboxes.forEach((checkbox) => {
        checkbox.addEventListener("change", () => {
            syncSelectedSites();
            syncSourceCards();
            syncCollectorParams();
        });
    });

    siteActionButtons.forEach((button) => {
        button.addEventListener("click", () => {
            const mode = button.dataset.selectSites;
            sourceCheckboxes.forEach((checkbox) => {
                checkbox.checked = mode === "all";
            });
            syncSelectedSites();
            syncSourceCards();
            syncCollectorParams();
        });
    });
}

if (sourceLinks.length) {
    sourceLinks.forEach((link) => {
        link.addEventListener("click", (event) => {
            event.stopPropagation();
        });
    });
}

setupResultFilters();
try {
    setupDashboardViews();
} catch (err) {
    console.error("dashboard view fallback:", err);
    forceLocalWorkspaceVisible();
}
// 强兜底：若右侧仍是空白，强制回到“线索识别（CSV导入）”
setTimeout(() => {
    const workspaceHidden = workspaceSection && workspaceSection.style.display === "none";
    const localHidden = localWorkspacePanel && localWorkspacePanel.style.display === "none";
    const currentHash = (window.location.hash || "").replace("#", "");
    if ((workspaceHidden || localHidden) && !["overview", "history", "cs", "kb", "cslog"].includes(currentHash)) {
        forceLocalWorkspaceVisible();
    }
}, 0);

function loadAmapScript(key, securityCode) {
    return new Promise((resolve, reject) => {
        if (!key) return resolve(false);
        // 某些高德账号需要注入安全密钥，否则可能只显示灰底不出底图
        if (securityCode) {
            window._AMapSecurityConfig = { securityJsCode: securityCode };
        }
        if (window.AMap) return resolve(true);
        const script = document.createElement("script");
        script.src = `https://webapi.amap.com/maps?v=2.0&key=${encodeURIComponent(key)}&plugin=AMap.MouseTool`;
        script.async = true;
        script.onload = () => resolve(true);
        script.onerror = () => reject(new Error("楂樺痉鍦板浘鑴氭湰鍔犺浇澶辫触"));
        document.head.appendChild(script);
    });
}

async function setupAmapPicker() {
    if (!amapMapEl || !amapPolygonEl) return;
    const key = amapMapEl.dataset.amapKey || "";
    const securityCode = amapMapEl.dataset.amapSecurityCode || "";
    if (amapStatusEl && !securityCode) {
        amapStatusEl.textContent = "提示：若地图灰屏，请在 local_settings.json 中增加 amap_security_js_code。";
    }
    try {
        const ok = await loadAmapScript(key, securityCode);
        if (!ok) return;
    } catch {
        if (amapStatusEl) {
            amapStatusEl.textContent = "地图脚本加载失败：请检查 amap_js_key、域名白名单和安全密钥。";
        }
        return;
    }

    const map = new window.AMap.Map(amapMapEl, {
        zoom: 11,
        center: [116.397428, 39.90923],
    });
    map.on("complete", () => {
        if (amapStatusEl && !amapPolygonEl.value) {
            amapStatusEl.textContent = "地图加载完成，可框选区域。";
        }
    });
    map.on("error", () => {
        if (amapStatusEl) {
            amapStatusEl.textContent = "地图加载异常：请核对 JS Key 白名单和安全密钥。";
        }
    });

    const mouseTool = new window.AMap.MouseTool(map);
    let drawn = null;
    let drawMode = false;
    let firstCorner = null;
    let drawWatchdog = null;

    function setStatus(text) {
        if (amapStatusEl) amapStatusEl.textContent = text;
    }

    function applyPolygonValue(swLng, swLat, neLng, neLat) {
        const polygon = `${swLng},${swLat}|${neLng},${neLat}`;
        amapPolygonEl.value = polygon;
    }

    function clearDraw() {
        drawMode = false;
        firstCorner = null;
        if (drawWatchdog) {
            clearTimeout(drawWatchdog);
            drawWatchdog = null;
        }
        try {
            mouseTool.close(true);
        } catch {
            // ignore
        }
        if (drawn) {
            map.remove(drawn);
            drawn = null;
        }
        amapPolygonEl.value = "";
        setStatus("鏈€夋嫨鑼冨洿");
    }

    function pickLngLat(point) {
        const lng = typeof point.getLng === "function" ? point.getLng() : point.lng;
        const lat = typeof point.getLat === "function" ? point.getLat() : point.lat;
        return { lng: Number(lng), lat: Number(lat) };
    }

    function applyRectByCorners(p1, p2) {
        const a = pickLngLat(p1);
        const b = pickLngLat(p2);
        const sw = { lng: Math.min(a.lng, b.lng), lat: Math.min(a.lat, b.lat) };
        const ne = { lng: Math.max(a.lng, b.lng), lat: Math.max(a.lat, b.lat) };

        if (drawn) map.remove(drawn);
        drawn = new window.AMap.Rectangle({
            bounds: new window.AMap.Bounds([sw.lng, sw.lat], [ne.lng, ne.lat]),
            strokeColor: "#6c86a1",
            strokeOpacity: 0.9,
            strokeWeight: 2,
            fillColor: "#6c86a1",
            fillOpacity: 0.12,
        });
        map.add(drawn);

        applyPolygonValue(sw.lng, sw.lat, ne.lng, ne.lat);
        setStatus("已选择范围，可开始检索");
    }

    if (amapClearBtn) {
        amapClearBtn.addEventListener("click", clearDraw);
    }

    if (amapDrawBtn) {
        amapDrawBtn.addEventListener("click", () => {
            drawMode = true;
            firstCorner = null;
            try {
                mouseTool.rectangle({
                    strokeColor: "#6c86a1",
                    strokeOpacity: 0.9,
                    strokeWeight: 2,
                    fillColor: "#6c86a1",
                    fillOpacity: 0.12,
                });
            } catch {
                // 插件异常时启用手动两点框选兜底
            }
            setStatus("请在地图上拖拽框选范围…（若拖拽无效，可连续点击两个对角点）");
            if (drawWatchdog) clearTimeout(drawWatchdog);
            drawWatchdog = setTimeout(() => {
                if (drawMode && !amapPolygonEl.value) {
                    setStatus("拖拽未生效：请在地图上连续点击两个对角点完成框选。");
                }
            }, 2200);
        });
    }

    mouseTool.on("draw", (event) => {
        // event.obj is a Rectangle (Polygon)
        drawMode = false;
        firstCorner = null;
        if (drawWatchdog) {
            clearTimeout(drawWatchdog);
            drawWatchdog = null;
        }
        if (drawn) map.remove(drawn);
        drawn = event.obj;
        const bounds = drawn.getBounds();
        const sw = bounds.getSouthWest();
        const ne = bounds.getNorthEast();
        // AMap WebService polygon: 涓ょ偣鐭╁舰鏍煎紡 "lng1,lat1|lng2,lat2"
        applyPolygonValue(sw.lng, sw.lat, ne.lng, ne.lat);
        setStatus("已选择范围，可开始检索");
        mouseTool.close(true);
    });

    // 兜底框选：连续点击两个对角点成框
    map.on("click", (event) => {
        if (!drawMode) return;
        if (!firstCorner) {
            firstCorner = event.lnglat;
            setStatus("已记录第一个点，请再点击对角点完成框选。");
            return;
        }
        applyRectByCorners(firstCorner, event.lnglat);
        drawMode = false;
        firstCorner = null;
        if (drawWatchdog) {
            clearTimeout(drawWatchdog);
            drawWatchdog = null;
        }
        try {
            mouseTool.close(true);
        } catch {
            // ignore
        }
    });

}

setupAmapPicker();

function csConversationId() {
    const key = "yk_cs_conversation_id";
    let id = localStorage.getItem(key);
    if (!id) {
        id = `${Date.now().toString(16)}${Math.random().toString(16).slice(2, 8)}`;
        localStorage.setItem(key, id);
    }
    return id;
}

function csUserId() {
    const key = "yk_cs_user_id";
    let id = localStorage.getItem(key);
    if (!id) {
        id = `csu-${Date.now().toString(16)}${Math.random().toString(16).slice(2, 10)}`;
        localStorage.setItem(key, id);
    }
    return id;
}

if (csUserLabel) {
    csUserLabel.textContent = csUserId();
}

function appendCsMessage(role, text) {
    if (!csBody) return;
    const row = document.createElement("div");
    row.className = `cs-msg cs-msg-${role}`;
    const bubble = document.createElement("div");
    bubble.className = "cs-bubble";
    bubble.textContent = text;
    row.appendChild(bubble);
    csBody.appendChild(row);
    csBody.scrollTop = csBody.scrollHeight;
}

async function sendCsMessage(text) {
    const userId = csUserId();
    const conv = csConversationId();
    const res = await authorizedCsFetch("/cs/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: userId, conversation_id: conv, message: text }),
    });
    const data = await res.json();
    if (!data.ok) {
        throw new Error(data.error || "AI 客服暂时繁忙，请稍后再试或转人工。");
    }
    return data;
}

async function handoffCs(reason) {
    const userId = csUserId();
    const conv = csConversationId();
    await authorizedCsFetch("/cs/handoff", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ user_id: userId, conversation_id: conv, reason: reason || "用户请求转人工" }),
    });
}

async function fetchCsReport() {
    const res = await authorizedCsFetch("/cs/report");
    return res.json();
}

function openCs() {
    if (!csWidget) return;
    csWidget.setAttribute("aria-hidden", "false");
    csWidget.classList.add("is-open");
    if (csInput) csInput.focus();
}

function closeCs() {
    if (!csWidget) return;
    csWidget.setAttribute("aria-hidden", "true");
    csWidget.classList.remove("is-open");
}

if (csOpenBtn) csOpenBtn.addEventListener("click", openCs);
if (csCloseBtn) csCloseBtn.addEventListener("click", closeCs);

if (csForm && csInput) {
    csForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const text = (csInput.value || "").trim();
        if (!text) return;
        csInput.value = "";
        appendCsMessage("user", text);
        appendCsMessage("system", "正在思考…");
        try {
            const data = await sendCsMessage(text);
            // remove last "thinking"
            if (csBody && csBody.lastElementChild) csBody.removeChild(csBody.lastElementChild);
            appendCsMessage("assistant", data.answer || "");
            if (data.degraded) {
                const reason = String(data.degraded_reason || "").trim();
                let note = "本轮为知识库降级（未使用完整大模型润色）。";
                if (reason === "kb_only_no_llm") {
                    note =
                        "本轮未调用大模型：未读取到有效 API Key。请检查本目录 local_settings.json 或环境变量 CS_API_KEY（勿留空占位），修改后需重启服务。";
                } else if (reason) {
                    note = `大模型不可用，已用知识库兜底。原因：${reason}`;
                }
                appendCsMessage("system", note);
            }
            if (data.handoff_suggested) {
                appendCsMessage("system", "这类问题建议转人工，以便更准确报价或核对信息。你可以点击“转人工”。");
            }
        } catch (err) {
            if (csBody && csBody.lastElementChild) csBody.removeChild(csBody.lastElementChild);
            const message = err?.message || err || "AI 客服暂时繁忙，请稍后再试或转人工。";
            appendCsMessage("system", `发送失败：${message}`);
        }
    });
}

if (csHandoffBtn) {
    csHandoffBtn.addEventListener("click", async () => {
        appendCsMessage("system", "已为你发起转人工，请留下你的城市、用途、面积等关键信息，方便销售快速接手。");
        try {
            await handoffCs("用户点击转人工");
        } catch {
            // ignore
        }
    });
}
