const state = {
  status: null,
  admin: {
    password_state: "configured",
    logged_in: false,
    attempts_remaining: 3,
    locked_seconds: 0,
  },
  activeReport: "records",
};

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(message, type = "info") {
  const container = document.getElementById("toast-container");
  const toast = document.createElement("div");
  toast.className = `toast ${type}`;
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => {
    toast.remove();
  }, 3800);
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.error || `Request failed (${res.status})`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

function todayDateStr() {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function thisMonthStr() {
  return todayDateStr().slice(0, 7);
}

/* ---------------------------------------------------------------
   Tabs & Navigation
--------------------------------------------------------------- */
function setupTabs() {
  const buttons = document.querySelectorAll(".tab-btn");
  const panels = document.querySelectorAll(".tab-panel");
  buttons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      buttons.forEach((b) => {
        const active = b === btn;
        b.classList.toggle("active", active);
        b.setAttribute("aria-selected", String(active));
      });
      panels.forEach((p) => {
        p.classList.toggle("active", p.id === `tab-${target}`);
      });
      if (target === "admin") {
        refreshAdminStatus();
      }
    });
  });

  const subtabs = document.querySelectorAll(".subtab-btn");
  subtabs.forEach((btn) => {
    btn.addEventListener("click", () => {
      state.activeReport = btn.dataset.report;
      subtabs.forEach((b) => b.classList.toggle("active", b === btn));
      document.querySelectorAll(".report-view").forEach((v) => {
        v.classList.toggle("active", v.id === `report-${state.activeReport}`);
      });
      loadActiveAdminReport();
    });
  });
}

/* ---------------------------------------------------------------
   Status, Map & Operations
--------------------------------------------------------------- */
function renderSlotGrid(containerId, slots) {
  const grid = document.getElementById(containerId);
  grid.innerHTML = slots
    .map((slot) => {
      if (!slot.occupied) {
        return `
          <div class="slot-card">
            <div class="slot-label">${escapeHtml(slot.label)}</div>
            <div class="slot-vehicle">- free -</div>
          </div>
        `;
      }
      return `
        <button type="button" class="slot-card occupied" data-exit-vehicle="${escapeHtml(slot.vehicle_number)}" title="Click to select ${escapeHtml(slot.vehicle_number)} for exit">
          <div class="slot-label">${escapeHtml(slot.label)}</div>
          <div class="slot-vehicle">${escapeHtml(slot.vehicle_number)}</div>
          <div class="slot-meta">₹${slot.current_fee} (${escapeHtml(slot.duration)})</div>
        </button>
      `;
    })
    .join("");

  grid.querySelectorAll("[data-exit-vehicle]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const num = btn.dataset.exitVehicle;
      document.getElementById("exit-number").value = num;
      document.getElementById("exit-quick-select").value = num;
      document.getElementById("exit-number").focus();
    });
  });
}

function renderStatus(data) {
  state.status = data;

  document.getElementById("rate-car").textContent = data.rates.Car;
  document.getElementById("rate-bike").textContent = data.rates.Bike;

  document.getElementById("kpi-total-vacant").textContent = data.vacant;
  document.getElementById("kpi-total-sub").textContent = `of ${data.total_spaces} spaces`;

  const car = data.by_type.Car;
  const bike = data.by_type.Bike;
  document.getElementById("kpi-car-vacant").textContent = `${car.vacant} / ${car.total}`;
  document.getElementById("kpi-car-sub").textContent = `${car.occupied} occupied`;
  document.getElementById("kpi-bike-vacant").textContent = `${bike.vacant} / ${bike.total}`;
  document.getElementById("kpi-bike-sub").textContent = `${bike.occupied} occupied`;
  document.getElementById("kpi-occupied").textContent = data.occupied;
  document.getElementById("kpi-clock").textContent = data.server_time;

  document.getElementById("map-car-badge").textContent = `${car.vacant} of ${car.total} free`;
  document.getElementById("map-bike-badge").textContent = `${bike.vacant} of ${bike.total} free`;

  renderSlotGrid("car-slot-grid", data.areas.Car);
  renderSlotGrid("bike-slot-grid", data.areas.Bike);

  const select = document.getElementById("exit-quick-select");
  const prevValue = select.value;
  select.innerHTML = `<option value="">-- Select a parked vehicle --</option>` +
    data.parked_vehicles
      .map(
        (v) =>
          `<option value="${escapeHtml(v.vehicle_number)}">${escapeHtml(v.space_label)} - ${escapeHtml(v.vehicle_number)} (${escapeHtml(v.vehicle_type)})</option>`
      )
      .join("");
  if (data.parked_vehicles.some((v) => v.vehicle_number === prevValue)) {
    select.value = prevValue;
  }

  const tbody = document.getElementById("parked-table-body");
  if (data.parked_vehicles.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">No vehicles parked right now.</td></tr>`;
    return;
  }

  tbody.innerHTML = data.parked_vehicles
    .map(
      (v) => `
      <tr>
        <td><strong>${escapeHtml(v.space_label)}</strong></td>
        <td>${escapeHtml(v.vehicle_number)}</td>
        <td>${escapeHtml(v.vehicle_type)}</td>
        <td>${escapeHtml(v.entry_time)}</td>
        <td>${escapeHtml(v.duration)}</td>
        <td>₹${v.current_fee}</td>
        <td>
          <button type="button" class="btn btn-danger btn-sm" data-quick-exit="${escapeHtml(v.vehicle_number)}">Exit</button>
        </td>
      </tr>
    `
    )
    .join("");

  tbody.querySelectorAll("[data-quick-exit]").forEach((btn) => {
    btn.addEventListener("click", () => performVehicleExit(btn.dataset.quickExit));
  });
}

async function refreshStatus() {
  try {
    const data = await apiFetch("/api/status");
    renderStatus(data);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function performVehicleExit(vehicleNumber) {
  try {
    const res = await apiFetch("/api/exit", {
      method: "POST",
      body: JSON.stringify({ vehicle_number: vehicleNumber }),
    });
    document.getElementById("exit-number").value = "";
    document.getElementById("exit-quick-select").value = "";
    showToast(
      `${res.vehicle_number} exited from ${res.space_label}. Paid ₹${res.fee}.`,
      "success"
    );
    openReceiptModal(res.receipt_no, res.receipt_text);
    await refreshStatus();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function setupOperationsForms() {
  document.getElementById("refresh-status-btn").addEventListener("click", refreshStatus);

  document.getElementById("entry-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const numberInput = document.getElementById("entry-number");
    const typeInput = document.querySelector('input[name="entry-type"]:checked');
    try {
      const res = await apiFetch("/api/entry", {
        method: "POST",
        body: JSON.stringify({
          vehicle_number: numberInput.value,
          vehicle_type: typeInput.value,
        }),
      });
      numberInput.value = "";
      showToast(
        `${res.vehicle_type} ${res.vehicle_number} parked in ${res.space_label}.`,
        "success"
      );
      await refreshStatus();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("exit-quick-select").addEventListener("change", (e) => {
    if (e.target.value) {
      document.getElementById("exit-number").value = e.target.value;
    }
  });

  document.getElementById("exit-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const number = document.getElementById("exit-number").value;
    await performVehicleExit(number);
  });
}

/* ---------------------------------------------------------------
   Receipt Modal
--------------------------------------------------------------- */
function openReceiptModal(receiptNo, receiptText) {
  document.getElementById("receipt-pre").textContent = receiptText;
  const link = document.getElementById("download-receipt-link");
  link.href = `/api/receipts/${encodeURIComponent(receiptNo)}?download=1`;
  link.download = `receipt_${receiptNo}.txt`;
  document.getElementById("receipt-modal").classList.remove("hidden");
}

function closeReceiptModal() {
  document.getElementById("receipt-modal").classList.add("hidden");
}

function setupReceiptModal() {
  document.getElementById("close-receipt-btn").addEventListener("click", closeReceiptModal);
  document.getElementById("receipt-backdrop").addEventListener("click", closeReceiptModal);
  document.getElementById("print-receipt-btn").addEventListener("click", () => window.print());
}

/* ---------------------------------------------------------------
   Search Vehicle
--------------------------------------------------------------- */
function setupSearchForm() {
  document.getElementById("search-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const num = document.getElementById("search-number").value;
    try {
      const res = await apiFetch(`/api/search?number=${encodeURIComponent(num)}`);
      renderSearchResults(res);
    } catch (err) {
      showToast(err.message, "error");
    }
  });
}

function renderSearchResults(res) {
  const container = document.getElementById("search-results");
  container.classList.remove("hidden");

  const banner = document.getElementById("search-current-card");
  if (res.parked_now) {
    const c = res.current;
    banner.className = "status-banner parked";
    banner.innerHTML = `
      <div class="card-header-row" style="margin-bottom:0">
        <div>
          <strong>${escapeHtml(res.vehicle_number)} — PARKED NOW</strong><br />
          <span>${escapeHtml(c.vehicle_type)} in Space <strong>${escapeHtml(c.space_label)}</strong></span> |
          <span>Entered: ${escapeHtml(c.entry_time)}</span> |
          <span>Duration: ${escapeHtml(c.duration)}</span> |
          <span>Fee if exiting now: <strong>₹${c.fee_now}</strong></span>
        </div>
        <button type="button" class="btn btn-danger btn-sm" id="search-exit-now-btn">Exit Vehicle</button>
      </div>
    `;
    document.getElementById("search-exit-now-btn").addEventListener("click", async () => {
      await performVehicleExit(res.vehicle_number);
      const updated = await apiFetch(`/api/search?number=${encodeURIComponent(res.vehicle_number)}`);
      renderSearchResults(updated);
    });
  } else {
    banner.className = "status-banner";
    banner.innerHTML = `<strong>${escapeHtml(res.vehicle_number)}</strong> — Not parked right now.`;
  }

  document.getElementById("search-visits-count").textContent = res.total_visits;
  document.getElementById("search-total-paid").textContent = res.total_paid;

  const tbody = document.getElementById("search-history-body");
  if (res.visits.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">No past visits found.</td></tr>`;
    return;
  }
  tbody.innerHTML = res.visits
    .map(
      (v, idx) => `
      <tr>
        <td>${idx + 1}</td>
        <td>${escapeHtml(v.vehicle_type)}</td>
        <td>${escapeHtml(v.entry_time)}</td>
        <td>${escapeHtml(v.exit_time)}</td>
        <td>${v.hours}</td>
        <td>₹${v.fee}</td>
      </tr>
    `
    )
    .join("");
}

/* ---------------------------------------------------------------
   Admin Auth & Reports
--------------------------------------------------------------- */
function renderAdminUI() {
  const pill = document.getElementById("admin-status-pill");
  const authCard = document.getElementById("admin-auth-card");
  const dash = document.getElementById("admin-dashboard");
  const setupView = document.getElementById("admin-setup-view");
  const loginView = document.getElementById("admin-login-view");
  const damagedView = document.getElementById("admin-damaged-view");

  if (state.admin.logged_in) {
    pill.textContent = "Admin: Logged In";
    pill.classList.add("unlocked");
    authCard.classList.add("hidden");
    dash.classList.remove("hidden");
    loadActiveAdminReport();
    return;
  }

  pill.textContent = "Admin: Locked";
  pill.classList.remove("unlocked");
  authCard.classList.remove("hidden");
  dash.classList.add("hidden");

  setupView.classList.toggle("hidden", state.admin.password_state !== "unconfigured");
  loginView.classList.toggle("hidden", state.admin.password_state !== "configured");
  damagedView.classList.toggle("hidden", state.admin.password_state !== "damaged");

  const note = document.getElementById("login-attempts-note");
  if (state.admin.locked_seconds > 0) {
    note.textContent = `Too many failed attempts. Wait ${state.admin.locked_seconds}s.`;
  } else {
    note.textContent = `Attempts remaining: ${state.admin.attempts_remaining}`;
  }
}

async function refreshAdminStatus() {
  try {
    state.admin = await apiFetch("/api/admin/status");
    renderAdminUI();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadActiveAdminReport() {
  if (!state.admin.logged_in) return;
  try {
    if (state.activeReport === "records") {
      const data = await apiFetch("/api/admin/records");
      renderRecordsReport(data);
    } else if (state.activeReport === "daily") {
      const dateInput = document.getElementById("daily-date");
      if (!dateInput.value) dateInput.value = todayDateStr();
      const data = await apiFetch(`/api/admin/daily?date=${encodeURIComponent(dateInput.value)}`);
      renderDailyReport(data);
    } else if (state.activeReport === "monthly") {
      const monthInput = document.getElementById("monthly-month");
      if (!monthInput.value) monthInput.value = thisMonthStr();
      const data = await apiFetch(`/api/admin/monthly?month=${encodeURIComponent(monthInput.value)}`);
      renderMonthlyReport(data);
    }
  } catch (err) {
    if (err.status === 401) {
      await refreshAdminStatus();
    }
    showToast(err.message, "error");
  }
}

function renderRecordsReport(data) {
  document.getElementById("records-count").textContent = data.total_records;
  document.getElementById("records-total").textContent = data.total_collected;

  const tbody = document.getElementById("records-table-body");
  if (data.records.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">No parking records found yet.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.records
    .map(
      (r) => `
      <tr>
        <td>${escapeHtml(r.vehicle_number)}</td>
        <td>${escapeHtml(r.vehicle_type)}</td>
        <td>${escapeHtml(r.entry_time)}</td>
        <td>${escapeHtml(r.exit_time)}</td>
        <td>${r.hours}</td>
        <td>₹${r.fee}</td>
      </tr>
    `
    )
    .join("");
}

function renderDailyReport(data) {
  const car = data.by_type.Car;
  const bike = data.by_type.Bike;
  document.getElementById("daily-summary").innerHTML = `
    <div class="mini-kpi"><span>Vehicles Served</span><strong>${data.vehicles_served}</strong></div>
    <div class="mini-kpi"><span>Hours Charged</span><strong>${data.hours_charged}</strong></div>
    <div class="mini-kpi"><span>Cars</span><strong>${car.count} (₹${car.earnings})</strong></div>
    <div class="mini-kpi"><span>Bikes</span><strong>${bike.count} (₹${bike.earnings})</strong></div>
    <div class="mini-kpi"><span>Total Earnings</span><strong>₹${data.total_earnings}</strong></div>
  `;

  const tbody = document.getElementById("daily-table-body");
  if (data.records.length === 0) {
    tbody.innerHTML = `<tr><td colspan="6" class="empty-cell">No vehicles exited on ${escapeHtml(data.date)}.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.records
    .map(
      (r) => `
      <tr>
        <td>${escapeHtml(r.vehicle_number)}</td>
        <td>${escapeHtml(r.vehicle_type)}</td>
        <td>${escapeHtml(r.entry_time)}</td>
        <td>${escapeHtml(r.exit_time)}</td>
        <td>${r.hours}</td>
        <td>₹${r.fee}</td>
      </tr>
    `
    )
    .join("");
}

function renderMonthlyReport(data) {
  const car = data.by_type.Car;
  const bike = data.by_type.Bike;
  document.getElementById("monthly-summary").innerHTML = `
    <div class="mini-kpi"><span>Active Days</span><strong>${data.days_with_earnings}</strong></div>
    <div class="mini-kpi"><span>Vehicles Served</span><strong>${data.vehicles_served}</strong></div>
    <div class="mini-kpi"><span>Cars</span><strong>${car.count} (₹${car.earnings})</strong></div>
    <div class="mini-kpi"><span>Bikes</span><strong>${bike.count} (₹${bike.earnings})</strong></div>
    <div class="mini-kpi"><span>Total Earnings</span><strong>₹${data.total_earnings}</strong></div>
  `;

  const tbody = document.getElementById("monthly-table-body");
  if (data.days.length === 0) {
    tbody.innerHTML = `<tr><td colspan="4" class="empty-cell">No vehicles exited in ${escapeHtml(data.month)}.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.days
    .map(
      (d) => `
      <tr>
        <td>${escapeHtml(d.date)}</td>
        <td>${d.vehicles}</td>
        <td>${d.hours}</td>
        <td>₹${d.earnings}</td>
      </tr>
    `
    )
    .join("");
}

function setupAdminForms() {
  document.getElementById("admin-setup-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const password = document.getElementById("setup-password").value;
    const confirm = document.getElementById("setup-confirm").value;
    try {
      await apiFetch("/api/admin/setup", {
        method: "POST",
        body: JSON.stringify({ password, confirm }),
      });
      document.getElementById("setup-password").value = "";
      document.getElementById("setup-confirm").value = "";
      showToast("Admin password created.", "success");
      await refreshAdminStatus();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("admin-login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const password = document.getElementById("login-password").value;
    try {
      await apiFetch("/api/admin/login", {
        method: "POST",
        body: JSON.stringify({ password }),
      });
      document.getElementById("login-password").value = "";
      showToast("Admin login successful.", "success");
      await refreshAdminStatus();
    } catch (err) {
      await refreshAdminStatus();
      showToast(err.message, "error");
    }
  });

  document.getElementById("admin-logout-btn").addEventListener("click", async () => {
    try {
      await apiFetch("/api/admin/logout", { method: "POST", body: "{}" });
      showToast("Admin logged out.", "info");
      await refreshAdminStatus();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  document.getElementById("daily-form").addEventListener("submit", (e) => {
    e.preventDefault();
    loadActiveAdminReport();
  });

  document.getElementById("monthly-form").addEventListener("submit", (e) => {
    e.preventDefault();
    loadActiveAdminReport();
  });
}

/* ---------------------------------------------------------------
   Boot
--------------------------------------------------------------- */
document.addEventListener("DOMContentLoaded", () => {
  setupTabs();
  setupOperationsForms();
  setupSearchForm();
  setupAdminForms();
  setupReceiptModal();

  document.getElementById("daily-date").value = todayDateStr();
  document.getElementById("monthly-month").value = thisMonthStr();

  refreshStatus();
  refreshAdminStatus();
  setInterval(refreshStatus, 30000);
});
