function csrfToken() {
  return document.body.dataset.csrfToken || "";
}

function _esc(str) {
  const el = document.createElement("span");
  el.textContent = str;
  return el.innerHTML;
}

/* ── Status footer ── */
function setNotice(message, isError = false) {
  const footer = document.getElementById("status-footer");
  if (!footer) return;
  footer.textContent = message;
  footer.className = "status-footer" + (message ? " status-footer-visible" : "");
  if (isError) footer.classList.add("status-footer-error");
  if (message) {
    clearTimeout(footer._fadeTimer);
    footer._fadeTimer = setTimeout(() => {
      footer.classList.remove("status-footer-visible");
    }, 6000);
  }
}

/* ── Render a single VM card from API data ── */
function renderVmCard(vm, tenantId) {
  const ps = vm.power_state.toLowerCase();
  const cls = ["running", "starting"].includes(ps)
    ? "status-green"
    : ps === "deallocated"
      ? "status-red"
      : "status-amber";
  const portal = vm.id
    ? `<a href="https://portal.azure.com/#@${_esc(tenantId)}/resource${_esc(vm.id)}" target="_blank" rel="noopener">Open ↗</a>`
    : "—";
  const url = `/api/vms/${encodeURIComponent(vm.name)}/actions`;

  return `<article class="vm-card" data-vm-name="${_esc(vm.name)}" data-vm-rg="${_esc(vm.resource_group)}">
    <div class="vm-card-header">
      <div>
        <p class="vm-name">${_esc(vm.name)}</p>
        <p class="vm-meta">${_esc(vm.location)} · ${_esc(vm.vm_size)} · ${_esc(vm.provisioning_state)}</p>
      </div>
      <div class="vm-card-controls">
        <button type="button" class="vm-hide-btn vm-edit-only" title="Hide this VM" data-vm-name="${_esc(vm.name)}">✕</button>
        <span class="status-pill ${cls}" data-field="power-state">${_esc(vm.power_state)}</span>
      </div>
    </div>
    <div class="vm-details-block">
      <div class="vm-detail-row"><span class="vm-detail-label">Pvt IP</span><span class="vm-detail-value" data-field="private-ip">${_esc(vm.private_ip || "—")}</span></div>
      <div class="vm-detail-row"><span class="vm-detail-label">Pub IP</span><span class="vm-detail-value" data-field="public-ip">${_esc(vm.public_ip || "—")}</span></div>
      <div class="vm-detail-row"><span class="vm-detail-label">Net</span><span class="vm-detail-value" data-field="vnet-subnet">${_esc(vm.vnet_subnet || "—")}</span></div>
      <div class="vm-detail-row"><span class="vm-detail-label">Portal</span><span class="vm-detail-value">${portal}</span></div>
    </div>
    <div class="vm-actions">
      <button type="button" class="action-button action-start" data-action="start" data-url="${url}">▶ Start</button>
      <button type="button" class="action-button action-stop" data-action="stop" data-url="${url}">■ Stop</button>
      <button type="button" class="action-button action-restart" data-action="restart" data-url="${url}">⟳ Restart</button>
      <button type="button" class="action-button action-refresh" data-action="refresh" data-url="${url}">◉ Status</button>
    </div>
  </article>`;
}

/* ── Rebuild the entire VM grid from API data ── */
function rebuildVmGrid(grid, vms, tenantId) {
  const STORAGE_KEY = "cloudpitty-hidden-vms";
  let hiddenList = [];
  try { hiddenList = JSON.parse(localStorage.getItem(STORAGE_KEY)) || []; } catch {}

  const editMode = grid.classList.contains("vm-grid-edit-mode");
  grid.innerHTML = vms.map(vm => renderVmCard(vm, tenantId)).join("");

  hiddenList.forEach(name => {
    const card = grid.querySelector(`[data-vm-name="${name}"]`);
    if (card) card.classList.add("vm-user-hidden");
  });

  if (editMode) {
    grid.querySelectorAll(".vm-user-hidden").forEach(c => c.classList.remove("vm-hidden"));
  }

  if (grid._showPage) grid._showPage(0);

  const pagBar = document.getElementById("pagination-bar");
  if (pagBar) {
    const pageSize = parseInt(grid.dataset.pageSize, 10) || 8;
    pagBar.style.display = vms.length > pageSize ? "" : "none";
  }
}

async function invokeVmAction(button) {
  const card = button.closest(".vm-card");
  const action = button.dataset.action;
  const url = button.dataset.url;

  card.classList.add("is-busy");
  setNotice(`${action} in progress for ${card.dataset.vmName}...`);

  try {
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() },
      body: JSON.stringify({ action }),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "VM action failed.");
    const grid = document.getElementById("vm-grid");
    const tenantId = grid ? (grid.dataset.tenantId || "") : "";
    card.outerHTML = renderVmCard(payload.vm, tenantId);
    setNotice(payload.message);
  } catch (error) {
    card.classList.remove("is-busy");
    setNotice(error.message, true);
  }
}

/* ── Build refresh URL with selected RGs ── */
function buildRefreshUrl(baseUrl) {
  const bar = document.getElementById("rg-filter-bar");
  if (!bar) return baseUrl;
  const checked = Array.from(bar.querySelectorAll('input[type="checkbox"]:checked'));
  if (checked.length === 0) return baseUrl;
  const params = checked.map(cb => "rg=" + encodeURIComponent(cb.value)).join("&");
  return baseUrl + (baseUrl.includes("?") ? "&" : "?") + params;
}

async function refreshDashboard(button) {
  setNotice("Refreshing VM statuses...");
  button.classList.add("is-busy");

  try {
    const url = buildRefreshUrl(button.dataset.refreshUrl);
    const response = await fetch(url, { headers: { "X-CSRF-Token": csrfToken() } });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.error || "Refresh failed.");
    const grid = document.getElementById("vm-grid");
    if (grid) {
      rebuildVmGrid(grid, payload.vms, grid.dataset.tenantId || "");
    }
    setNotice(`Refreshed ${payload.vms.length} VM(s).`);
  } catch (error) {
    setNotice(error.message, true);
  } finally {
    button.classList.remove("is-busy");
  }
}

/* ── Pagination: 4 cols × 2 rows = 8 per page ── */
function initPagination() {
  const grid = document.getElementById("vm-grid");
  if (!grid) return;

  const PAGE_SIZE = parseInt(grid.dataset.pageSize, 10) || 8;

  function visibleCards() {
    return Array.from(grid.querySelectorAll(".vm-card:not(.vm-user-hidden)"));
  }

  function showPage(page) {
    const cards = visibleCards();
    const totalPages = Math.max(1, Math.ceil(cards.length / PAGE_SIZE));
    const safePage = Math.min(page, totalPages - 1);
    const start = safePage * PAGE_SIZE;
    const end = start + PAGE_SIZE;

    grid.querySelectorAll(".vm-card").forEach(c => c.classList.add("vm-hidden"));
    cards.forEach((card, i) => {
      card.classList.toggle("vm-hidden", i < start || i >= end);
    });

    const prevBtn = document.getElementById("page-prev");
    const nextBtn = document.getElementById("page-next");
    const pageInfo = document.getElementById("page-info");

    if (prevBtn) prevBtn.disabled = safePage === 0;
    if (nextBtn) nextBtn.disabled = safePage >= totalPages - 1;
    if (pageInfo) pageInfo.textContent = `Panel ${safePage + 1} / ${totalPages}`;

    grid._currentPage = safePage;
    grid._totalPages = totalPages;
  }

  const prevBtn = document.getElementById("page-prev");
  const nextBtn = document.getElementById("page-next");
  if (prevBtn) prevBtn.addEventListener("click", () => showPage((grid._currentPage || 0) - 1));
  if (nextBtn) nextBtn.addEventListener("click", () => showPage((grid._currentPage || 0) + 1));

  grid._showPage = showPage;
  showPage(0);
}

/* ── Auto-refresh ── */
function initAutoRefresh() {
  const select = document.getElementById("auto-refresh-select");
  const refreshBtn = document.getElementById("refresh-dashboard");
  if (!select || !refreshBtn) return;

  let timerId = null;

  select.addEventListener("change", () => {
    clearInterval(timerId);
    timerId = null;
    const seconds = parseInt(select.value, 10);
    if (seconds > 0) {
      timerId = setInterval(() => refreshDashboard(refreshBtn), seconds * 1000);
      setNotice(`Auto-refresh every ${seconds}s enabled.`);
    } else {
      setNotice("Auto-refresh disabled.");
    }
  });
}

/* ── RG filter bar with pagination (6 chips per page) ── */
function initRgFilter() {
  const bar = document.getElementById("rg-filter-bar");
  const chipsWrap = document.getElementById("rg-filter-chips");
  const grid = document.getElementById("vm-grid");
  if (!bar || !chipsWrap) return;

  const RG_PAGE_SIZE = 6;
  const chips = Array.from(chipsWrap.querySelectorAll(".rg-filter-chip"));
  const nav = document.getElementById("rg-filter-nav");
  const prevBtn = document.getElementById("rg-prev");
  const nextBtn = document.getElementById("rg-next");
  const pageInfo = document.getElementById("rg-page-info");
  let rgPage = 0;

  if (chips.length <= RG_PAGE_SIZE && nav) nav.style.display = "none";

  function showRgPage(page) {
    const total = Math.max(1, Math.ceil(chips.length / RG_PAGE_SIZE));
    rgPage = Math.max(0, Math.min(page, total - 1));
    const start = rgPage * RG_PAGE_SIZE;
    const end = start + RG_PAGE_SIZE;
    chips.forEach((c, i) => (c.style.display = i >= start && i < end ? "" : "none"));
    if (prevBtn) prevBtn.disabled = rgPage === 0;
    if (nextBtn) nextBtn.disabled = rgPage >= total - 1;
    if (pageInfo) pageInfo.textContent = `${rgPage + 1}/${total}`;
  }

  if (prevBtn) prevBtn.addEventListener("click", () => showRgPage(rgPage - 1));
  if (nextBtn) nextBtn.addEventListener("click", () => showRgPage(rgPage + 1));
  showRgPage(0);

  /* When RG selection changes, fetch matching VMs and rebuild the grid */
  bar.addEventListener("change", async () => {
    if (!grid) return;
    const checked = Array.from(bar.querySelectorAll('input[type="checkbox"]:checked'));
    if (checked.length === 0) return;

    const base = bar.dataset.refreshUrl;
    const params = checked.map(cb => "rg=" + encodeURIComponent(cb.value)).join("&");
    const url = base + (base.includes("?") ? "&" : "?") + params;

    setNotice("Filtering VMs…");
    try {
      const resp = await fetch(url, { headers: { "X-CSRF-Token": csrfToken() } });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "Filter failed.");
      rebuildVmGrid(grid, data.vms, grid.dataset.tenantId || "");
      setNotice(`Showing ${data.vms.length} VM(s) from ${checked.length} RG(s).`);
    } catch (err) {
      setNotice(err.message, true);
    }
  });
}

/* ── Edit mode: hide/show VMs ── */
function initEditMode() {
  const toggleBtn = document.getElementById("toggle-edit-mode");
  const grid = document.getElementById("vm-grid");
  if (!toggleBtn || !grid) return;

  const STORAGE_KEY = "cloudpitty-hidden-vms";
  let editMode = false;

  function loadHidden() {
    try { return JSON.parse(localStorage.getItem(STORAGE_KEY)) || []; }
    catch { return []; }
  }

  function saveHidden(list) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(list));
  }

  const hidden = loadHidden();
  hidden.forEach(name => {
    const card = grid.querySelector(`[data-vm-name="${name}"]`);
    if (card) card.classList.add("vm-user-hidden");
  });

  toggleBtn.addEventListener("click", () => {
    editMode = !editMode;
    grid.classList.toggle("vm-grid-edit-mode", editMode);
    toggleBtn.textContent = editMode ? "✓ Done" : "⚙ Edit";

    if (editMode) {
      grid.querySelectorAll(".vm-user-hidden").forEach(c => c.classList.remove("vm-hidden"));
    } else {
      if (grid._showPage) grid._showPage(grid._currentPage || 0);
    }
  });

  /* Hide buttons only work when edit mode is active */
  grid.addEventListener("click", (e) => {
    const hideBtn = e.target.closest(".vm-hide-btn");
    if (!hideBtn || !editMode) return;

    const vmName = hideBtn.dataset.vmName;
    const card = grid.querySelector(`[data-vm-name="${vmName}"]`);
    if (!card) return;

    const isHidden = card.classList.toggle("vm-user-hidden");
    const list = loadHidden();
    if (isHidden) {
      if (!list.includes(vmName)) list.push(vmName);
    } else {
      const idx = list.indexOf(vmName);
      if (idx >= 0) list.splice(idx, 1);
    }
    saveHidden(list);
  });
}

/* ── Create VM modal & deployment tracker ── */
function initCreateVm() {
  const btn = document.getElementById("create-vm-btn");
  if (!btn) return;
  btn.addEventListener("click", openCreateVmModal);
}

async function openCreateVmModal() {
  let options;
  try {
    const resp = await fetch("/api/vm-create/options", { headers: { "X-CSRF-Token": csrfToken() } });
    options = await resp.json();
    if (!resp.ok) throw new Error(options.error || "Failed to load options.");
  } catch (err) {
    setNotice(err.message, true);
    return;
  }

  const imageOptions = options.images.map((img, i) => `<option value="${i}">${_esc(img.label)}</option>`).join("");
  const skuOptions = options.skus.map(s => `<option value="${_esc(s.value)}">${_esc(s.label)}</option>`).join("");
  let subnetOptions = "";
  options.vnets.forEach(vnet => {
    vnet.subnets.forEach(subnet => {
      subnetOptions += `<option value="${_esc(subnet.id)}">${_esc(vnet.name)} / ${_esc(subnet.name)}</option>`;
    });
  });

  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";
  overlay.innerHTML = `
    <div class="modal-window">
      <div class="modal-header">
        <h3>▶ DEPLOY NEW VM</h3>
        <button type="button" class="modal-close">✕</button>
      </div>
      <div class="modal-body">
        <div class="modal-field">
          <label class="eyebrow">VM Name</label>
          <input type="text" id="cvm-name" required placeholder="my-vm-01">
        </div>
        <div class="modal-field">
          <label class="eyebrow">VM Size</label>
          <select id="cvm-size">${skuOptions}</select>
        </div>
        <div class="modal-field">
          <label class="eyebrow">VM Generation</label>
          <select id="cvm-gen"><option value="V2" selected>V2</option><option value="V1">V1</option></select>
        </div>
        <div class="modal-field">
          <label class="eyebrow">OS Image</label>
          <select id="cvm-image">${imageOptions}</select>
        </div>
        <div class="modal-field">
          <label class="eyebrow">VNet / Subnet</label>
          <select id="cvm-subnet">${subnetOptions || '<option value="">No VNets available</option>'}</select>
        </div>
        <div class="modal-field modal-field-inline">
          <label class="eyebrow"><input type="checkbox" id="cvm-pip"> Public IP</label>
        </div>
        <div class="modal-field">
          <label class="eyebrow">Admin Username</label>
          <input type="text" id="cvm-user" value="azureuser">
        </div>
        <div class="modal-field">
          <label class="eyebrow">Admin Password</label>
          <input type="password" id="cvm-pass" required placeholder="Min 12 characters" minlength="12">
        </div>
      </div>
      <div class="modal-footer">
        <button type="button" class="action-button modal-deploy-btn" id="cvm-deploy">▶ Deploy</button>
        <button type="button" class="secondary-button modal-cancel-btn" id="cvm-cancel">Cancel</button>
      </div>
    </div>`;

  document.body.appendChild(overlay);

  overlay.querySelector(".modal-close").addEventListener("click", () => overlay.remove());
  overlay.querySelector("#cvm-cancel").addEventListener("click", () => overlay.remove());
  overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.remove(); });

  overlay.querySelector("#cvm-deploy").addEventListener("click", () => {
    const vmName = overlay.querySelector("#cvm-name").value.trim();
    const vmSize = overlay.querySelector("#cvm-size").value;
    const vmGen = overlay.querySelector("#cvm-gen").value;
    const imageIndex = parseInt(overlay.querySelector("#cvm-image").value, 10);
    const subnetId = overlay.querySelector("#cvm-subnet").value;
    const wantPip = overlay.querySelector("#cvm-pip").checked;
    const adminUser = overlay.querySelector("#cvm-user").value.trim();
    const adminPass = overlay.querySelector("#cvm-pass").value;

    if (!vmName) { setNotice("VM name is required.", true); return; }
    if (!subnetId) { setNotice("Subnet selection is required.", true); return; }
    if (!adminPass || adminPass.length < 12) { setNotice("Password must be at least 12 characters.", true); return; }

    overlay.remove();
    startVmDeploy({ vm_name: vmName, vm_size: vmSize, vm_generation: vmGen, image_index: imageIndex, subnet_id: subnetId, public_ip: wantPip, admin_username: adminUser, admin_password: adminPass });
  });
}

async function startVmDeploy(params) {
  try {
    const resp = await fetch("/api/vm-create", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken() },
      body: JSON.stringify(params),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "Deploy request failed.");
    createDeployTracker(data.deploy_id, params.vm_name);
  } catch (err) {
    setNotice(err.message, true);
  }
}

function createDeployTracker(deployId, vmName) {
  const tracker = document.createElement("div");
  tracker.className = "deploy-tracker";
  tracker.dataset.deployId = deployId;
  tracker.innerHTML = `<span class="deploy-tracker-dot"></span><span class="deploy-tracker-label">Creating ${_esc(vmName)}...</span>`;
  document.body.appendChild(tracker);

  tracker.addEventListener("click", () => openDeployDetail(deployId, vmName));

  const pollInterval = setInterval(async () => {
    try {
      const resp = await fetch(`/api/vm-create/${encodeURIComponent(deployId)}/status`, { headers: { "X-CSRF-Token": csrfToken() } });
      const status = await resp.json();
      if (!resp.ok) { clearInterval(pollInterval); return; }

      tracker.querySelector(".deploy-tracker-label").textContent = statusLabel(status, vmName);

      if (status.status === "succeeded") {
        clearInterval(pollInterval);
        tracker.classList.add("deploy-tracker-done");
        tracker.querySelector(".deploy-tracker-dot").classList.add("dot-success");
        setNotice(`VM '${vmName}' deployed successfully.`);
        const refreshBtn = document.getElementById("refresh-dashboard");
        if (refreshBtn) refreshDashboard(refreshBtn);
      } else if (status.status === "failed") {
        clearInterval(pollInterval);
        tracker.classList.add("deploy-tracker-failed");
        tracker.querySelector(".deploy-tracker-dot").classList.add("dot-error");
        setNotice(`VM '${vmName}' deployment failed: ${status.error || "unknown error"}`, true);
      }
    } catch { /* ignore transient errors */ }
  }, 2000);

  tracker._pollInterval = pollInterval;
}

function statusLabel(status, vmName) {
  switch (status.status) {
    case "queued": return `Queued: ${vmName}`;
    case "provisioning_ip": return `IP: ${vmName}...`;
    case "provisioning_nic": return `NIC: ${vmName}...`;
    case "provisioning_vm": return `VM: ${vmName}...`;
    case "succeeded": return `✓ ${vmName}`;
    case "failed": return `✗ ${vmName}`;
    default: return `${vmName}...`;
  }
}

function openDeployDetail(deployId, vmName) {
  const existing = document.querySelector(".deploy-detail-overlay");
  if (existing) existing.remove();

  const overlay = document.createElement("div");
  overlay.className = "modal-overlay deploy-detail-overlay";
  overlay.innerHTML = `
    <div class="modal-window deploy-detail-window">
      <div class="modal-header">
        <h3>Deployment: ${_esc(vmName)}</h3>
        <button type="button" class="modal-close">✕</button>
      </div>
      <div class="deploy-timeline" id="deploy-timeline-${deployId}">
        <div class="deploy-step step-pending" data-step="provisioning_ip">○ Public IP</div>
        <div class="deploy-step step-pending" data-step="provisioning_nic">○ Network interface</div>
        <div class="deploy-step step-pending" data-step="provisioning_vm">○ Virtual machine</div>
      </div>
      <div class="deploy-error" style="display:none"></div>
    </div>`;

  document.body.appendChild(overlay);
  overlay.querySelector(".modal-close").addEventListener("click", () => overlay.remove());
  overlay.addEventListener("click", (e) => { if (e.target === overlay) overlay.remove(); });

  updateDeployDetail(deployId);
  const detailPoll = setInterval(() => {
    if (!document.querySelector(".deploy-detail-overlay")) { clearInterval(detailPoll); return; }
    updateDeployDetail(deployId);
  }, 1500);
}

async function updateDeployDetail(deployId) {
  try {
    const resp = await fetch(`/api/vm-create/${encodeURIComponent(deployId)}/status`, { headers: { "X-CSRF-Token": csrfToken() } });
    if (!resp.ok) return;
    const status = await resp.json();
    const timeline = document.getElementById(`deploy-timeline-${deployId}`);
    if (!timeline) return;

    const steps = ["provisioning_ip", "provisioning_nic", "provisioning_vm"];
    const currentIdx = steps.indexOf(status.status);
    const succeeded = status.status === "succeeded";
    const failed = status.status === "failed";

    timeline.querySelectorAll(".deploy-step").forEach((el) => {
      const stepName = el.dataset.step;
      const stepIdx = steps.indexOf(stepName);
      if (succeeded || (currentIdx >= 0 && stepIdx < currentIdx)) {
        el.className = "deploy-step step-done";
        el.textContent = `✓ ${el.textContent.replace(/^[○⟳✓✗] /, "")}`;
      } else if (stepIdx === currentIdx && !failed) {
        el.className = "deploy-step step-active";
        el.textContent = `⟳ ${el.textContent.replace(/^[○⟳✓✗] /, "")}...`;
      } else if (failed && stepIdx === currentIdx) {
        el.className = "deploy-step step-failed";
        el.textContent = `✗ ${el.textContent.replace(/^[○⟳✓✗] /, "")}`;
      } else {
        el.className = "deploy-step step-pending";
        el.textContent = `○ ${el.textContent.replace(/^[○⟳✓✗] ?\.{0,3}/, "")}`;
      }
    });

    const errDiv = timeline.parentElement.querySelector(".deploy-error");
    if (failed && status.error && errDiv) {
      errDiv.textContent = status.error;
      errDiv.style.display = "";
    }
  } catch { /* ignore */ }
}

document.addEventListener("DOMContentLoaded", () => {
  /* ── PWA install prompt ── */
  let deferredPrompt = null;
  const installBtn = document.getElementById("pwa-install-btn");
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredPrompt = e;
    if (installBtn) installBtn.hidden = false;
    showInstallBanner();
  });
  if (installBtn) {
    installBtn.addEventListener("click", async () => {
      if (!deferredPrompt) return;
      deferredPrompt.prompt();
      const { outcome } = await deferredPrompt.userChoice;
      deferredPrompt = null;
      installBtn.hidden = true;
      dismissInstallBanner();
      if (outcome === "accepted") setNotice("CloudPiTTy installed ✓");
    });
  }
  window.addEventListener("appinstalled", () => {
    if (installBtn) installBtn.hidden = true;
    deferredPrompt = null;
    dismissInstallBanner();
  });

  function showInstallBanner() {
    if (document.getElementById("pwa-install-banner")) return;
    if (localStorage.getItem("pwa-banner-dismissed")) return;
    const banner = document.createElement("div");
    banner.id = "pwa-install-banner";
    banner.className = "pwa-install-banner";
    banner.innerHTML =
      '<span class="pwa-install-banner-text">⬡ Dock <strong>CloudPiTTy</strong> as a desktop app for the full cockpit experience</span>' +
      '<button id="pwa-banner-install" class="pwa-banner-btn pwa-banner-accept">Install</button>' +
      '<button id="pwa-banner-dismiss" class="pwa-banner-btn pwa-banner-close">✕</button>';
    const shell = document.querySelector(".shell-frame");
    if (shell) shell.insertBefore(banner, shell.querySelector(".content"));
    document.getElementById("pwa-banner-install").addEventListener("click", () => {
      if (installBtn) installBtn.click();
    });
    document.getElementById("pwa-banner-dismiss").addEventListener("click", () => {
      dismissInstallBanner();
      localStorage.setItem("pwa-banner-dismissed", "1");
    });
  }

  function dismissInstallBanner() {
    const b = document.getElementById("pwa-install-banner");
    if (b) b.remove();
  }

  /* Event delegation for action buttons (cards may be rebuilt dynamically) */
  document.addEventListener("click", (e) => {
    const btn = e.target.closest(".action-button");
    if (btn) invokeVmAction(btn);
  });

  const refreshButton = document.getElementById("refresh-dashboard");
  if (refreshButton) {
    refreshButton.addEventListener("click", () => refreshDashboard(refreshButton));
  }

  initPagination();
  initAutoRefresh();
  initRgFilter();
  initEditMode();
  initCreateVm();
});
