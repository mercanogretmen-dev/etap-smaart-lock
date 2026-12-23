// -------------------------------------------------------------
// 📱 ETAP Akıllı Kilit & Mobil Yönetim İstemci Scripti
// -------------------------------------------------------------

let html5QrCode = null;
let isScanning = false;
let totpInterval = null;
let cachedOnlineBoards = [];
let selectedBoard = { id: "", name: "", status: "" };
let isAdminAuthenticated = false;
let adminSessionToken = "";
let adminExecToken = "";
let adminExecExpiresAt = 0;
let execUnlockModeOnly = false;
let activePardusBoardId = "";
let activePardusBoardName = "";
let activeExecBoardId = "";
let activeExecBoardName = "";
let execStatusCache = { enabled: false, pin_configured: false, ttl_seconds: 300, presets: [] };
let requireQrForUnlock = false;
const QR_BOARD_SESSION_TTL_MS = 50 * 60 * 1000; // 50 dk (1 ders süresi)
let teacherSessionToken = localStorage.getItem("etap_teacher_token") || "";
let totpSecret = localStorage.getItem("etap_totp_secret") || "";

// Sayfa yüklendiğinde
document.addEventListener("DOMContentLoaded", async () => {
  // Eski önbellekte kalmış idare PIN kaydını temizle (İdare sekmesi her açılışta giriş ister)
  localStorage.removeItem("etap_admin_pin");

  // Kayıtlı PIN'leri ve son seçilen tahtayı yükle
  const savedPin = localStorage.getItem("etap_teacher_pin");
  if (savedPin) {
    document.getElementById("teacherPin").value = savedPin;
    updateTeacherPinUI(false);
  } else {
    updateTeacherPinUI(true);
  }

  const savedBoardId = localStorage.getItem("etap_selected_board");
  const savedBoardName = localStorage.getItem("etap_selected_board_name");
  if (savedBoardId) {
    selectedBoard = {
      id: savedBoardId,
      name: savedBoardName || savedBoardId,
      status: ""
    };
  }
  updateSelectedBoardBadge();
  renderAdminGateState();
  renderOfflineGateState();
  fetchSchoolName();

  // Eski sürümden kayıtlı öğretmen PIN'i varsa oturum bileti ve TOTP tohumunu al
  if (savedPin && (!teacherSessionToken || !totpSecret)) {
    try {
      const vRes = await fetch("/api/teacher/verify", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin: savedPin })
      });
      if (vRes.ok) {
        const vData = await vRes.json();
        if (vData.token) {
          teacherSessionToken = vData.token;
          localStorage.setItem("etap_teacher_token", teacherSessionToken);
          localStorage.setItem("etap_teacher_verified", "true");
          renderOfflineGateState();
        }
        if (vData.totp_secret) {
          totpSecret = vData.totp_secret;
          localStorage.setItem("etap_totp_secret", totpSecret);
          updateTotpCode();
        }
      }
    } catch (e) {}
  }

  // Çevrimiçi tahtaları listele
  fetchOnlineBoards();

  // Merkezi okul/kurum adını yükle
  fetchSchoolName();

  // Çevrimdışı TOTP sayacını başlat
  startTotpGenerator();

  // PWA (Mobil Uygulama) Desteğini Başlat
  setupPwa();
});

function getAdminTokenValue() {
  if (isAdminAuthenticated && adminSessionToken) {
    return adminSessionToken;
  }
  return "";
}

function getAdminHeaders(extra = {}) {
  const token = getAdminTokenValue();
  const headers = { ...extra };
  if (token) {
    headers["X-Admin-Token"] = token;
  }
  return headers;
}

function getBoardReadHeaders(extra = {}) {
  const headers = { ...extra };
  const adminTok = getAdminTokenValue();
  if (adminTok) {
    headers["X-Admin-Token"] = adminTok;
  } else if (teacherSessionToken) {
    headers["X-Teacher-Token"] = teacherSessionToken;
  }
  return headers;
}

function isSafeImageDataUri(val) {
  return typeof val === "string" && /^data:image\/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$/i.test(val.trim());
}

function renderOfflineGateState() {
  const gate = document.getElementById("offlinePinGate");
  const content = document.getElementById("offlineTotpContent");
  if (!gate || !content) return;

  const isTeacherVerified = localStorage.getItem("etap_teacher_verified") === "true";
  if (isTeacherVerified) {
    gate.classList.add("hidden");
    content.classList.remove("hidden");
  } else {
    gate.classList.remove("hidden");
    content.classList.add("hidden");
  }
}

async function verifyOfflineTabAccess() {
  const input = document.getElementById("offlineVerifyPin");
  const errorEl = document.getElementById("offlineVerifyError");
  const btn = document.getElementById("btnVerifyOfflinePin");
  if (!input) return;

  const pin = input.value.trim();
  if (!pin) {
    if (errorEl) {
      errorEl.textContent = "Lütfen Ortak Öğretmen PIN Kodunu giriniz.";
      errorEl.classList.remove("hidden");
    }
    input.focus();
    return;
  }

  if (errorEl) {
    errorEl.classList.add("hidden");
    errorEl.textContent = "";
  }
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Doğrulanıyor...";
  }

  try {
    const res = await fetch("/api/teacher/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin: pin })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      localStorage.setItem("etap_teacher_verified", "true");
      localStorage.setItem("etap_teacher_pin", pin);
      if (data.token) {
        teacherSessionToken = data.token;
        localStorage.setItem("etap_teacher_token", teacherSessionToken);
      }
      if (data.totp_secret) {
        totpSecret = data.totp_secret;
        localStorage.setItem("etap_totp_secret", totpSecret);
        updateTotpCode();
      }
      const teacherPinInput = document.getElementById("teacherPin");
      if (teacherPinInput) {
        teacherPinInput.value = pin;
        updateTeacherPinUI(false);
      }
      input.value = "";
      renderOfflineGateState();
      fetchOnlineBoards();
      showToast("Öğretmen doğrulandı. Acil PIN ekranı açıldı.", "success");
    } else {
      const msg = data.detail || "Hatalı Öğretmen PIN Kodu!";
      if (errorEl) {
        errorEl.textContent = msg;
        errorEl.classList.remove("hidden");
      }
      showToast(msg, "error");
      input.select();
    }
  } catch (err) {
    const msg = "Sunucuya bağlanılamadı!";
    if (errorEl) {
      errorEl.textContent = msg;
      errorEl.classList.remove("hidden");
    }
    showToast(msg, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "🔓 Kodu Göster";
    }
  }
}

function renderAdminGateState() {
  const gate = document.getElementById("adminLoginGate");
  const protectedView = document.getElementById("adminProtectedContent");
  if (!gate || !protectedView) return;

  if (isAdminAuthenticated) {
    gate.classList.add("hidden");
    protectedView.classList.remove("hidden");
  } else {
    gate.classList.remove("hidden");
    protectedView.classList.add("hidden");
  }
}

async function verifyAdminLogin() {
  const input = document.getElementById("adminLoginPin");
  const errorEl = document.getElementById("adminLoginError");
  const btn = document.getElementById("btnAdminLogin");
  if (!input) return;

  const pin = input.value.trim();
  if (!pin) {
    if (errorEl) {
      errorEl.textContent = "Lütfen İdare Giriş Kodunu giriniz.";
      errorEl.classList.remove("hidden");
    }
    input.focus();
    return;
  }

  if (errorEl) {
    errorEl.classList.add("hidden");
    errorEl.textContent = "";
  }
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Doğrulanıyor...";
  }

  try {
    const res = await fetch("/api/admin/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ admin_pin: pin })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      isAdminAuthenticated = true;
      adminSessionToken = data.token || "";
      input.value = "";
      renderAdminGateState();
      showToast(data.message || "İdare girişi doğrulandı.", "success");

      const isFleetActive = document.getElementById("adminSubFleetView")?.classList.contains("active");
      if (isFleetActive) {
        fetchAdminFleet();
      } else {
        fetchOnlineBoards();
      }
      fetchSchoolName();
      fetchBoardKeyStatus();
      fetchRemoteExecStatus();
    } else {
      const msg = data.detail || "Hatalı Müdür/İdare Giriş Kodu!";
      if (errorEl) {
        errorEl.textContent = msg;
        errorEl.classList.remove("hidden");
      }
      showToast(msg, "error");
      input.select();
    }
  } catch (err) {
    const msg = "Sunucuya bağlanılamadı!";
    if (errorEl) {
      errorEl.textContent = msg;
      errorEl.classList.remove("hidden");
    }
    showToast(msg, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "🔓 Giriş Yap";
    }
  }
}

function logoutAdminPanel(silent = false) {
  stopLiveWatch();
  stopPreviewWall();
  const prevToken = adminSessionToken;
  const prevExec = adminExecToken;
  if (prevToken) {
    const hdrs = { "X-Admin-Token": prevToken };
    if (prevExec) hdrs["X-Exec-Token"] = prevExec;
    fetch("/api/admin/logout", {
      method: "POST",
      headers: hdrs
    }).catch(() => {});
  }
  isAdminAuthenticated = false;
  adminSessionToken = "";
  adminExecToken = "";
  adminExecExpiresAt = 0;
  updatePkgExecNotice();
  const loginInput = document.getElementById("adminLoginPin");
  if (loginInput) loginInput.value = "";
  const errorEl = document.getElementById("adminLoginError");
  if (errorEl) {
    errorEl.textContent = "";
    errorEl.classList.add("hidden");
  }
  renderAdminGateState();
  if (!silent) {
    showToast("İdare oturumu kapatıldı. 🔒", "info");
  }
}

// -------------------------------------------------------------
// 📑 Sekme Değiştirme
// -------------------------------------------------------------
function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach(btn => btn.classList.remove("active"));
  document.querySelectorAll(".tab-content").forEach(content => content.classList.remove("active"));

  if (tabName === "teacher") {
    document.querySelector(".tab-btn:nth-child(1)").classList.add("active");
    document.getElementById("teacherTab").classList.add("active");
  } else if (tabName === "offline") {
    document.querySelector(".tab-btn:nth-child(2)").classList.add("active");
    document.getElementById("offlineTab").classList.add("active");
    renderOfflineGateState();
  } else if (tabName === "admin") {
    document.querySelector(".tab-btn:nth-child(3)").classList.add("active");
    document.getElementById("adminTab").classList.add("active");
    renderAdminGateState();
    if (isAdminAuthenticated) {
      const isFleetActive = document.getElementById("adminSubFleetView")?.classList.contains("active");
      if (isFleetActive) {
        fetchAdminFleet();
      } else {
        fetchOnlineBoards();
      }
      fetchSchoolName();
      fetchBoardKeyStatus();
      fetchRemoteExecStatus();
    } else {
      setTimeout(() => document.getElementById("adminLoginPin")?.focus(), 50);
    }
  }

  // Kamera açıksa ve başka sekmeye geçildiyse kapat
  if (tabName !== "teacher" && isScanning) {
    stopCameraScanner();
  }
  // İdare sekmesinden çıkıldıysa kota koruması olarak canlı akışları durdur
  if (tabName !== "admin") {
    stopPreviewWall();
    stopLiveWatch();
  }
}

function switchAdminSubTab(subTabName) {
  const fleetBtn = document.getElementById("adminSubFleetBtn");
  const manageBtn = document.getElementById("adminSubManageBtn");
  const fleetView = document.getElementById("adminSubFleetView");
  const manageView = document.getElementById("adminSubManageView");

  if (!fleetBtn || !manageBtn || !fleetView || !manageView) return;

  fleetBtn.classList.remove("active");
  manageBtn.classList.remove("active");
  fleetView.classList.remove("active");
  manageView.classList.remove("active");

  if (subTabName === "fleet") {
    fleetBtn.classList.add("active");
    fleetView.classList.add("active");
    fetchAdminFleet();
  } else if (subTabName === "manage") {
    manageBtn.classList.add("active");
    manageView.classList.add("active");
    stopPreviewWall();
    fetchOnlineBoards();
    fetchSchoolName();
    fetchBoardKeyStatus();
  }
}

// -------------------------------------------------------------
// 📡 Çevrimiçi Tahtaları Listeleme (Sadece Aktif Tahtalar)
// -------------------------------------------------------------
async function fetchOnlineBoards() {
  const adminTarget = document.getElementById("adminTarget");
  const adminFileTarget = document.getElementById("adminFileTarget");
  const headers = getBoardReadHeaders();

  if (!headers["X-Admin-Token"] && !headers["X-Teacher-Token"]) {
    const grid = document.getElementById("teacherBoardGrid");
    if (grid) {
      grid.innerHTML = '<div class="board-grid-empty">🔒 Sınıfları görmek için önce Öğretmen PIN kodunuzu girin</div>';
    }
    return;
  }

  try {
    const res = await fetch("/api/boards?online_only=true", { headers });
    if (res.status === 401) {
      if (!headers["X-Admin-Token"]) {
        teacherSessionToken = "";
        localStorage.removeItem("etap_teacher_token");
      }
      const grid = document.getElementById("teacherBoardGrid");
      if (grid) {
        grid.innerHTML = '<div class="board-grid-empty">🔒 Sınıfları görmek için önce Öğretmen PIN kodunuzu girin</div>';
      }
      return;
    }
    const data = await res.json();

    if (data.success && data.boards) {
      if (adminTarget) {
        adminTarget.innerHTML = '<option value="all">📢 TÜM OKUL (Tüm Tahtalar)</option>';
      }
      if (adminFileTarget) {
        while (adminFileTarget.firstChild) adminFileTarget.removeChild(adminFileTarget.firstChild);
        const allFOpt = document.createElement("option");
        allFOpt.value = "all";
        allFOpt.textContent = "📢 TÜM OKUL (Tüm Tahtalar)";
        adminFileTarget.appendChild(allFOpt);
      }

      const adminPkgTarget = document.getElementById("adminPkgTarget");
      let prevPkgTargetVal = "all";
      if (adminPkgTarget) {
        prevPkgTargetVal = adminPkgTarget.value || "all";
        while (adminPkgTarget.firstChild) adminPkgTarget.removeChild(adminPkgTarget.firstChild);
        const allPkgOpt = document.createElement("option");
        allPkgOpt.value = "all";
        allPkgOpt.textContent = "📢 TÜM OKUL (Tüm Tahtalar)";
        adminPkgTarget.appendChild(allPkgOpt);
      }

      // Sadece ve sadece çevrimiçi (online) tahtaları göster
      const onlineBoards = data.boards.filter(b => b.online);
      cachedOnlineBoards = onlineBoards;

      onlineBoards.forEach(b => {
        const displayName = b.name || b.id;
        // Müdür duyuru hedefi
        if (adminTarget) {
          const adminOpt = document.createElement("option");
          adminOpt.value = b.id;
          adminOpt.textContent = `🖥️ ${displayName}`;
          adminTarget.appendChild(adminOpt);
        }
        // Müdür dosya gönderme hedefi
        if (adminFileTarget) {
          const fileOpt = document.createElement("option");
          fileOpt.value = b.id;
          fileOpt.textContent = `🖥️ ${displayName}`;
          adminFileTarget.appendChild(fileOpt);
        }
        // Pardus paket kurucu hedefi
        if (adminPkgTarget) {
          const pkgOpt = document.createElement("option");
          pkgOpt.value = b.id;
          pkgOpt.textContent = `🖥️ ${displayName}`;
          adminPkgTarget.appendChild(pkgOpt);
        }
      });
      if (adminPkgTarget) {
        const hasPrev = Array.from(adminPkgTarget.options).some(o => o.value === prevPkgTargetVal);
        if (hasPrev) adminPkgTarget.value = prevPkgTargetVal;
      }

      // 1A Öğretmen dokunmatik sınıf kartlarını & 2A bilgi rozetini güncelle
      renderTeacherBoardGrid(onlineBoards);

      // Canlı Filo Listesini Güncelle
      renderAdminBoardFleet(onlineBoards);
    }
  } catch (err) {
    console.warn("Sunucuya bağlanılamadı veya çevrimdışı:", err);
  }
}

async function cleanupOfflineBoards() {
  const token = getAdminTokenValue();
  if (!token) {
    logoutAdminPanel(true);
    showToast("Lütfen İdare girişi yapınız!", "error");
    return;
  }
  try {
    const res = await fetch("/api/boards/cleanup", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({})
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message || "Temizlendi", "success");
      fetchOnlineBoards();
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Temizleme yetkisi reddedildi", "error");
    }
  } catch (e) {
    showToast("Temizleme sırasında hata oluştu", "error");
  }
}

function openBoardPickerSheet() {
  if (requireQrForUnlock) {
    showToast("Bu okulda tahta seçimi yalnızca QR kod tarayarak yapılır!", "warning");
    return;
  }
  const sheet = document.getElementById("boardPickerSheet");
  if (!sheet) return;
  sheet.classList.remove("hidden");
  fetchOnlineBoards();
}

function closeBoardPickerSheet() {
  const sheet = document.getElementById("boardPickerSheet");
  if (sheet) sheet.classList.add("hidden");
}

function onBoardSheetBackdropClick(event) {
  if (event.target && event.target.id === "boardPickerSheet") {
    closeBoardPickerSheet();
  }
}

function selectTeacherBoard(boardId, boardName, boardStatus = "") {
  const cleanId = (boardId || "").trim();
  if (!cleanId) return;

  const cleanName = (boardName || cleanId).trim();
  selectedBoard = {
    id: cleanId,
    name: cleanName,
    status: boardStatus || ""
  };

  localStorage.setItem("etap_selected_board", cleanId);
  localStorage.setItem("etap_selected_board_name", cleanName);

  updateSelectedBoardBadge();

  document.querySelectorAll("#teacherBoardGrid .sheet-board-item").forEach(item => {
    item.classList.toggle("selected", item.dataset.boardId === cleanId);
  });
}

// Seçili Tahta ID'sini Al
function getSelectedBoardId() {
  return (selectedBoard.id || "").trim();
}

function getSelectedBoardDisplayName() {
  return (selectedBoard.name || selectedBoard.id || "").trim();
}

function updateSelectedBoardBadge() {
  const trigger = document.getElementById("selectedBoardTrigger");
  const titleEl = document.getElementById("selectedBoardTitle");
  const statusEl = document.getElementById("selectedBoardStatus");
  const metaEl = document.getElementById("selectedBoardMeta");
  const actionEl = document.getElementById("selectedBoardAction");
  if (!trigger || !titleEl || !statusEl || !metaEl || !actionEl) return;

  if (!selectedBoard.id) {
    trigger.classList.add("empty");
    titleEl.textContent = "🖥️ Sınıf Seçin";
    statusEl.className = "selected-status-pill hidden";
    statusEl.textContent = "";
    metaEl.textContent = "Dokunarak çevrimiçi tahtalardan seçin";
    actionEl.textContent = "Seç";
    return;
  }

  trigger.classList.remove("empty");
  titleEl.textContent = `🖥️ ${getSelectedBoardDisplayName()}`;

  const statusMap = {
    unlocked: { text: "🟢 Açık", cls: "unlocked" },
    locked: { text: "🔒 Kilitli", cls: "locked" },
    updating: { text: "🔄 Güncelleniyor", cls: "updating" },
    offline: { text: "⚪ Çevrimdışı", cls: "offline" }
  };
  const info = statusMap[selectedBoard.status];
  if (info) {
    statusEl.textContent = info.text;
    statusEl.className = `selected-status-pill ${info.cls}`;
  } else {
    statusEl.className = "selected-status-pill hidden";
    statusEl.textContent = "";
  }

  metaEl.textContent = `Kimlik: ${selectedBoard.id}`;
  actionEl.textContent = "Değiştir";
}

function renderTeacherBoardGrid(boards) {
  const grid = document.getElementById("teacherBoardGrid");
  const countEl = document.getElementById("onlineBoardCount");
  const searchInput = document.getElementById("boardSearchInput");
  if (!grid) return;

  const list = Array.isArray(boards) ? boards : [];
  if (countEl) {
    countEl.textContent = String(list.length);
  }

  if (searchInput) {
    if (list.length > 6) {
      searchInput.classList.remove("hidden");
    } else {
      searchInput.classList.add("hidden");
      searchInput.value = "";
    }
  }

  // Seçili tahta canlı listedeyse adını/durumunu tazele; tek tahta varsa otomatik seç
  if (selectedBoard.id) {
    const liveMatch = list.find(
      b => b.id === selectedBoard.id || (b.name && b.name === selectedBoard.id)
    );
    if (liveMatch) {
      selectedBoard.id = liveMatch.id;
      selectedBoard.name = liveMatch.name || liveMatch.id;
      selectedBoard.status = liveMatch.status || "locked";
      localStorage.setItem("etap_selected_board", selectedBoard.id);
      localStorage.setItem("etap_selected_board_name", selectedBoard.name);
    } else {
      selectedBoard.status = "offline";
    }
  } else if (list.length === 1) {
    const only = list[0];
    selectedBoard = {
      id: only.id,
      name: only.name || only.id,
      status: only.status || "locked"
    };
    localStorage.setItem("etap_selected_board", selectedBoard.id);
    localStorage.setItem("etap_selected_board_name", selectedBoard.name);
  }
  updateSelectedBoardBadge();

  if (list.length === 0) {
    grid.innerHTML = '<div class="board-grid-empty">⚠️ Şu an çevrimiçi tahta bulunmuyor</div>';
    return;
  }

  const query = (searchInput && !searchInput.classList.contains("hidden") ? searchInput.value : "").trim().toLocaleLowerCase("tr-TR");
  const filtered = query
    ? list.filter(b => {
        const name = (b.name || "").toLocaleLowerCase("tr-TR");
        const id = (b.id || "").toLocaleLowerCase("tr-TR");
        return name.includes(query) || id.includes(query);
      })
    : list;

  if (filtered.length === 0) {
    grid.innerHTML = '<div class="board-grid-empty">🔍 Aramanızla eşleşen sınıf bulunamadı</div>';
    return;
  }

  grid.innerHTML = "";
  const statusPillMap = {
    unlocked: { text: "🟢 Açık", cls: "unlocked" },
    locked: { text: "🔒 Kilitli", cls: "locked" },
    updating: { text: "🔄 Güncelleniyor", cls: "updating" }
  };

  filtered.forEach(b => {
    const displayName = b.name || b.id;
    const status = b.status || "locked";
    const statusEmoji = status === "unlocked" ? "🟢" : (status === "updating" ? "🔄" : "🔒");
    const pillInfo = statusPillMap[status] || statusPillMap.locked;
    const isSelected = selectedBoard.id === b.id;

    const item = document.createElement("button");
    item.type = "button";
    item.dataset.boardId = b.id;
    item.className = `sheet-board-item status-${status}${isSelected ? " selected" : ""}`;

    const leftDiv = document.createElement("div");
    leftDiv.className = "sheet-board-item-left";

    const iconSpan = document.createElement("span");
    iconSpan.className = "board-chip-icon";
    iconSpan.textContent = statusEmoji;

    const textDiv = document.createElement("div");
    textDiv.className = "sheet-board-item-text";

    const mainSpan = document.createElement("span");
    mainSpan.className = "sheet-board-item-main";
    mainSpan.textContent = displayName;

    const subSpan = document.createElement("span");
    subSpan.className = "sheet-board-item-sub";
    subSpan.textContent = `Kimlik: ${b.id}`;

    textDiv.appendChild(mainSpan);
    textDiv.appendChild(subSpan);
    leftDiv.appendChild(iconSpan);
    leftDiv.appendChild(textDiv);

    const statusPill = document.createElement("span");
    statusPill.className = `selected-status-pill ${pillInfo.cls}`;
    statusPill.textContent = isSelected ? `✓ ${pillInfo.text}` : pillInfo.text;

    item.appendChild(leftDiv);
    item.appendChild(statusPill);
    item.addEventListener("click", () => {
      selectTeacherBoard(b.id, displayName, status);
      closeBoardPickerSheet();
    });
    grid.appendChild(item);
  });
}

function filterTeacherBoards() {
  renderTeacherBoardGrid(cachedOnlineBoards);
}

function updateTeacherPinUI(showEditor) {
  const editor = document.getElementById("teacherPinEditor");
  const toggleBtn = document.getElementById("teacherPinToggleBtn");
  const pinInput = document.getElementById("teacherPin");
  if (!editor || !pinInput) return;

  const hasPin = pinInput.value.trim().length > 0;
  if (toggleBtn) {
    toggleBtn.textContent = hasPin ? "🔑 PIN ✓" : "🔑 PIN";
    toggleBtn.classList.toggle("pin-saved", hasPin);
  }

  if (showEditor || !hasPin) {
    editor.classList.remove("hidden");
  } else {
    editor.classList.add("hidden");
  }
}

function toggleTeacherPinEditor(forceState) {
  const editor = document.getElementById("teacherPinEditor");
  const nextState = typeof forceState === "boolean"
    ? forceState
    : (editor ? editor.classList.contains("hidden") : true);

  updateTeacherPinUI(nextState);
  if (nextState) {
    const pinInput = document.getElementById("teacherPin");
    if (pinInput) {
      pinInput.focus();
      pinInput.select();
    }
  }
}

async function saveAndCollapseTeacherPin() {
  const pinInput = document.getElementById("teacherPin");
  const val = (pinInput?.value || "").trim();
  if (!val) {
    showToast("Lütfen geçerli bir Öğretmen PIN kodu girin!", "error");
    if (pinInput) pinInput.focus();
    return;
  }

  try {
    const res = await fetch("/api/teacher/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin: val })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      localStorage.setItem("etap_teacher_pin", val);
      localStorage.setItem("etap_teacher_verified", "true");
      if (data.token) {
        teacherSessionToken = data.token;
        localStorage.setItem("etap_teacher_token", teacherSessionToken);
      }
      if (data.totp_secret) {
        totpSecret = data.totp_secret;
        localStorage.setItem("etap_totp_secret", totpSecret);
        updateTotpCode();
      }
      renderOfflineGateState();
      updateTeacherPinUI(false);
      fetchOnlineBoards();
      showToast("Öğretmen PIN doğrulandı ve kaydedildi.", "success");
    } else {
      showToast(data.detail || "Hatalı Öğretmen PIN Kodu!", "error");
      if (pinInput) {
        pinInput.focus();
        pinInput.select();
      }
    }
  } catch (err) {
    localStorage.setItem("etap_teacher_pin", val);
    updateTeacherPinUI(false);
    showToast("Öğretmen PIN kodu yerel olarak kaydedildi.", "info");
  }
}

// -------------------------------------------------------------
// 📷 Kamera QR Okuyucu
// -------------------------------------------------------------
async function toggleCameraScanner() {
  if (isScanning) {
    stopCameraScanner();
  } else {
    startCameraScanner();
  }
}

async function startCameraScanner() {
  const qrDiv = document.getElementById("qrReader");
  const btn = document.getElementById("startScanBtn");

  qrDiv.classList.remove("hidden");
  btn.textContent = "🛑 Taramayı Durdur";
  isScanning = true;

  html5QrCode = new Html5Qrcode("qrReader");
  const config = { fps: 10, qrbox: { width: 220, height: 220 } };

  try {
    await html5QrCode.start(
      { facingMode: "environment" },
      config,
      (decodedText) => {
        // QR okundu!
        onQrCodeSuccess(decodedText);
      },
      (error) => {
        // Okuma anlık başarısız, sessizce devam et
      }
    );
  } catch (err) {
    showToast("Kamera açılamadı: " + err, "error");
    stopCameraScanner();
  }
}

async function stopCameraScanner() {
  if (html5QrCode && isScanning) {
    try {
      await html5QrCode.stop();
      html5QrCode.clear();
    } catch (e) {}
  }
  document.getElementById("qrReader").classList.add("hidden");
  document.getElementById("startScanBtn").textContent = "📷 Tahtadaki QR Kodu Tara";
  isScanning = false;
}

function onQrCodeSuccess(decodedText) {
  // Titreşim desteği (hissedilebilir başarı geri bildirimi)
  if (navigator.vibrate) navigator.vibrate(100);

  stopCameraScanner();

  let qrToken = "";
  try {
    if (decodedText.startsWith("etap://")) {
      const url = new URL(decodedText);
      const boardId = url.searchParams.get("board");
      const boardName = url.searchParams.get("name") || boardId;
      const tParam = url.searchParams.get("t");
      const sigParam = url.searchParams.get("sig");
      if (tParam && sigParam) {
        qrToken = `${tParam}.${sigParam}`;
      }
      if (boardId) {
        selectTeacherBoard(boardId, boardName, "");
      }
    } else {
      selectTeacherBoard(decodedText, decodedText, "");
    }
  } catch (e) {
    selectTeacherBoard(decodedText, decodedText, "");
  }

  showToast("Tahta algılandı! Açılıyor...", "success");

  // Otomatik Kilidi Açmayı Tetikle (imzalı QR token varsa sunucuya ilet)
  sendUnlock(qrToken);
}

// -------------------------------------------------------------
// 🔓 Kilidi Aç & 🔒 Kilitle İstekleri
// -------------------------------------------------------------
async function sendUnlock(qrToken = "") {
  const boardId = getSelectedBoardId();
  const pin = document.getElementById("teacherPin").value.trim();

  if (!boardId) {
    showToast("Lütfen bir sınıf/tahta seçin veya QR okutun!", "error");
    return;
  }
  if (!pin) {
    toggleTeacherPinEditor(true);
    showToast("Lütfen Ortak Öğretmen PIN Kodunu girin!", "error");
    return;
  }

  localStorage.setItem("etap_teacher_pin", pin);
  localStorage.setItem("etap_selected_board", boardId);
  localStorage.setItem("etap_selected_board_name", getSelectedBoardDisplayName());

  const btn = document.getElementById("unlockBtn");
  btn.disabled = true;
  btn.textContent = "⏳ Açılıyor...";

  try {
    const payload = { board_id: boardId, pin: pin };
    if (qrToken) {
      payload.qr_token = qrToken;
    }
    const res = await fetch("/api/unlock", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await res.json();

    if (res.ok && data.success) {
      localStorage.setItem("etap_teacher_verified", "true");
      if (data.teacher_token) {
        teacherSessionToken = data.teacher_token;
        localStorage.setItem("etap_teacher_token", teacherSessionToken);
      }
      if (data.totp_secret) {
        totpSecret = data.totp_secret;
        localStorage.setItem("etap_totp_secret", totpSecret);
        updateTotpCode();
      }
      if (qrToken) {
        localStorage.setItem("etap_selected_board_ts", String(Date.now()));
      }
      renderOfflineGateState();
      showToast(data.message, "success");
      updateTeacherPinUI(false);
      if (navigator.vibrate) navigator.vibrate([100, 50, 100]);
    } else {
      showToast(data.detail || "Kilit açılamadı!", "error");
    }
  } catch (err) {
    showToast("Sunucuya ulaşılamadı! İnternet yoksa 'Çevrimdışı PIN' sekmesini kullanın.", "error");
  } finally {
    applyQrOnlyTeacherPolicy();
    fetchOnlineBoards();
  }
}

async function sendLock() {
  const boardId = getSelectedBoardId();
  const pin = document.getElementById("teacherPin").value.trim();

  if (requireQrForUnlock && enforceQrSelectedBoardExpiry()) {
    showToast("Sınıf seçim süreniz (50 dk) doldu! Lütfen tahtadaki QR kodu tekrar okutun.", "warning");
    return;
  }
  if (!boardId) {
    showToast("Lütfen bir sınıf/tahta seçin!", "error");
    return;
  }
  if (!pin) {
    toggleTeacherPinEditor(true);
    showToast("Lütfen Ortak Öğretmen PIN Kodunu girin!", "error");
    return;
  }
  if (requireQrForUnlock && !confirm(`🔒 '${getSelectedBoardDisplayName()}' tahtasını kilitlemek istiyor musunuz?`)) {
    return;
  }

  localStorage.setItem("etap_teacher_pin", pin);

  const btn = document.getElementById("lockBtn");
  btn.disabled = true;
  btn.textContent = "⏳ Kilitleniyor...";

  try {
    const res = await fetch("/api/lock", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ board_id: boardId, pin: pin })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      localStorage.setItem("etap_teacher_verified", "true");
      if (data.teacher_token) {
        teacherSessionToken = data.teacher_token;
        localStorage.setItem("etap_teacher_token", teacherSessionToken);
      }
      if (data.totp_secret) {
        totpSecret = data.totp_secret;
        localStorage.setItem("etap_totp_secret", totpSecret);
        updateTotpCode();
      }
      renderOfflineGateState();
      showToast(data.message, "success");
      if (requireQrForUnlock) {
        clearSelectedTeacherBoard();
      }
    } else {
      showToast(data.detail || "Hata oluştu!", "error");
    }
  } catch (err) {
    showToast("Sunucuya ulaşılamadı!", "error");
  } finally {
    btn.textContent = "🔒 Kilitle";
    applyQrOnlyTeacherPolicy();
    fetchOnlineBoards();
  }
}

// -------------------------------------------------------------
// ⚡ Tahtayı Kapatma (Güç Kapatma / Shutdown)
// -------------------------------------------------------------
function confirmPoweroff() {
  if (requireQrForUnlock && enforceQrSelectedBoardExpiry()) {
    showToast("Sınıf seçim süreniz (50 dk) doldu! Lütfen tahtadaki QR kodu tekrar okutun.", "warning");
    return;
  }
  const boardId = getSelectedBoardId();
  const pin = document.getElementById("teacherPin").value.trim();

  if (!boardId) {
    showToast("Lütfen kapatılacak tahtayı seçin!", "error");
    return;
  }
  if (!pin) {
    toggleTeacherPinEditor(true);
    showToast("Lütfen yetkili PIN kodunuzu girin!", "error");
    return;
  }

  const modal = document.getElementById("powerModal");
  const modalDesc = document.getElementById("modalDesc");
  const displayName = getSelectedBoardDisplayName();

  modalDesc.textContent = `'${displayName}' akıllı tahtası tamamen kapatılacaktır. Tahta üzerindeki tüm pencereler kapanacaktır. Devam etmek istiyor musunuz?`;
  modal.classList.remove("hidden");
}

function closePowerModal() {
  document.getElementById("powerModal").classList.add("hidden");
}

async function sendPoweroff() {
  const boardId = getSelectedBoardId();
  const pin = document.getElementById("teacherPin").value.trim();
  const confirmBtn = document.getElementById("modalConfirmBtn");

  closePowerModal();

  if (!boardId || !pin) {
    showToast("Tahta ve PIN kodu gereklidir!", "error");
    return;
  }

  showToast("Tahtaya kapatma komutu iletiliyor...", "info");

  try {
    const res = await fetch("/api/poweroff", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ board_id: boardId, pin: pin })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      showToast(data.message, "success");
      if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
      if (requireQrForUnlock) {
        clearSelectedTeacherBoard();
      }
    } else {
      showToast(data.detail || "Kapatma komutu gönderilemedi!", "error");
    }
  } catch (err) {
    showToast("Sunucuya ulaşılamadı!", "error");
  } finally {
    setTimeout(fetchOnlineBoards, 3000);
  }
}

// -------------------------------------------------------------
// 📢 Müdür / İdare Duyuru Yayını & Bağlantı Gönderme
// -------------------------------------------------------------
async function sendBroadcast() {
  const adminToken = getAdminTokenValue();
  const target = document.getElementById("adminTarget").value;
  const message = document.getElementById("adminMessage").value.trim();
  const linkUrl = (document.getElementById("adminLinkUrl")?.value || "").trim();
  const linkLabel = (document.getElementById("adminLinkLabel")?.value || "").trim();
  const duration = parseInt(document.getElementById("adminDuration").value) || 120;

  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapın!", "error");
    return;
  }
  if (!message) {
    showToast("Lütfen bir duyuru metni yazın!", "error");
    return;
  }

  try {
    const res = await fetch("/api/broadcast", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        target: target,
        message: message,
        link_url: linkUrl,
        link_label: linkLabel,
        duration_sec: duration
      })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      showToast(data.message, "success");
      document.getElementById("adminMessage").value = "";
      if (document.getElementById("adminLinkUrl")) {
        document.getElementById("adminLinkUrl").value = "";
      }
      if (document.getElementById("adminLinkLabel")) {
        document.getElementById("adminLinkLabel").value = "";
      }
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Duyuru iletilemedi!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

async function clearBroadcast() {
  const adminToken = getAdminTokenValue();
  const target = document.getElementById("adminTarget").value;

  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapın!", "error");
    return;
  }

  try {
    const res = await fetch("/api/broadcast/clear", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        target: target
      })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      showToast(data.message || "Aktif duyurular temizlendi!", "success");
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Duyurular temizlenemedi!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

// -------------------------------------------------------------
// 📁 Yönetici Masaüstüne Dosya Gönderme
// -------------------------------------------------------------
function formatFileSize(bytes) {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  const kb = bytes / 1024;
  if (kb < 1024) return `${kb.toFixed(1)} KB`;
  return `${(kb / 1024).toFixed(2)} MB`;
}

function onAdminFileSelected() {
  const input = document.getElementById("adminFileInput");
  const info = document.getElementById("adminFileInfo");
  if (!input || !info) return;

  const file = input.files && input.files[0];
  if (!file) {
    info.textContent = "📎 PDF, PPTX, DOCX, MP3 veya küçük video seçin (Maks. 25 MB)";
    info.classList.remove("has-file");
    return;
  }
  info.textContent = `📄 ${file.name} (${formatFileSize(file.size)})`;
  info.classList.add("has-file");
}

function sendFileToBoards() {
  const adminToken = getAdminTokenValue();
  const target = document.getElementById("adminFileTarget")?.value || "all";
  const fileInput = document.getElementById("adminFileInput");
  const openAfter = Boolean(document.getElementById("adminFileOpenAfter")?.checked);
  const btn = document.getElementById("btnSendFile");
  const progressWrap = document.getElementById("fileUploadProgressWrap");
  const progressBar = document.getElementById("fileUploadProgressBar");
  const progressText = document.getElementById("fileUploadProgressText");

  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapın!", "error");
    return;
  }

  const file = fileInput && fileInput.files && fileInput.files[0];
  if (!file) {
    showToast("Lütfen gönderilecek dosyayı seçin!", "error");
    return;
  }

  const MAX_BYTES = 25 * 1024 * 1024;
  if (file.size > MAX_BYTES) {
    showToast(`Dosya çok büyük (${formatFileSize(file.size)})! En fazla 25 MB desteklenir.`, "error");
    return;
  }

  const formData = new FormData();
  formData.append("target", target);
  formData.append("open_after", openAfter ? "true" : "false");
  formData.append("file", file);

  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Yükleniyor...";
  }
  if (progressWrap) progressWrap.classList.remove("hidden");
  if (progressBar) progressBar.style.width = "0%";
  if (progressText) progressText.textContent = "Yükleniyor: %0";

  const resetUploadUI = () => {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "📤 Masaüstüne Gönder";
    }
    setTimeout(() => {
      if (progressWrap) progressWrap.classList.add("hidden");
    }, 1500);
  };

  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/files/send", true);
  xhr.setRequestHeader("X-Admin-Token", adminToken);
  xhr.timeout = 120000;

  xhr.upload.onprogress = (e) => {
    if (e.lengthComputable) {
      const pct = Math.min(99, Math.round((e.loaded / e.total) * 100));
      if (progressBar) progressBar.style.width = `${pct}%`;
      if (progressText) progressText.textContent = `Yükleniyor: %${pct} (${formatFileSize(e.loaded)} / ${formatFileSize(e.total)})`;
    }
  };

  xhr.onload = () => {
    let data = {};
    try {
      data = JSON.parse(xhr.responseText || "{}");
    } catch (e) {}

    if (xhr.status >= 200 && xhr.status < 300 && data.success) {
      if (progressBar) progressBar.style.width = "100%";
      if (progressText) progressText.textContent = "✅ Tahtalara iletildi!";
      showToast(data.message || "Dosya gönderildi!", "success");
      if (fileInput) fileInput.value = "";
      onAdminFileSelected();
    } else {
      if (xhr.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Dosya gönderilemedi!", "error");
    }
    resetUploadUI();
  };

  xhr.onerror = () => {
    showToast("Dosya yüklenirken bağlantı hatası oluştu!", "error");
    resetUploadUI();
  };

  xhr.ontimeout = () => {
    showToast("Dosya yükleme zaman aşımına uğradı!", "error");
    resetUploadUI();
  };

  xhr.send(formData);
}

// -------------------------------------------------------------
// 🏫 Okul / Kurum Adı Yönetimi (Merkezi Yayın)
// -------------------------------------------------------------
function clearSelectedTeacherBoard() {
  selectedBoard = { id: "", name: "", status: "" };
  localStorage.removeItem("etap_selected_board");
  localStorage.removeItem("etap_selected_board_name");
  localStorage.removeItem("etap_selected_board_ts");
  updateSelectedBoardBadge();
  applyQrOnlyTeacherPolicy();
}

function enforceQrSelectedBoardExpiry() {
  if (!requireQrForUnlock || !selectedBoard.id) return false;
  const savedTs = Number(localStorage.getItem("etap_selected_board_ts") || "0");
  if (!savedTs || (Date.now() - savedTs) > QR_BOARD_SESSION_TTL_MS) {
    clearSelectedTeacherBoard();
    return true;
  }
  return false;
}

function applyQrOnlyTeacherPolicy() {
  if (requireQrForUnlock) {
    enforceQrSelectedBoardExpiry();
  }
  const unlockBtn = document.getElementById("unlockBtn");
  const lockBtn = document.getElementById("lockBtn");
  const powerBtn = document.getElementById("powerBtn");
  const noticeEl = document.getElementById("qrOnlyUnlockNotice");
  const pickerCard = document.getElementById("selectedBoardTrigger");
  const pickerAction = document.getElementById("selectedBoardAction");
  const hasSelected = Boolean(selectedBoard && selectedBoard.id);

  if (requireQrForUnlock) {
    if (unlockBtn) {
      unlockBtn.disabled = true;
      unlockBtn.classList.add("hidden");
      unlockBtn.textContent = "📷 QR ile Açın";
    }
    if (lockBtn) lockBtn.disabled = !hasSelected;
    if (powerBtn) powerBtn.disabled = !hasSelected;
    noticeEl?.classList.remove("hidden");
    pickerCard?.classList.add("qr-locked");
    if (pickerAction) pickerAction.textContent = hasSelected ? "🔒 QR (50 dk)" : "🔒 QR";
  } else {
    if (unlockBtn) {
      unlockBtn.disabled = false;
      unlockBtn.classList.remove("hidden");
      unlockBtn.textContent = "🔓 Kilidi Aç";
    }
    if (lockBtn) lockBtn.disabled = false;
    if (powerBtn) powerBtn.disabled = false;
    noticeEl?.classList.add("hidden");
    pickerCard?.classList.remove("qr-locked");
    if (pickerAction) pickerAction.textContent = "Seç";
  }
  const qrToggle = document.getElementById("adminQrPolicyToggle");
  const qrStatus = document.getElementById("adminQrPolicyStatus");
  if (qrToggle) qrToggle.checked = Boolean(requireQrForUnlock);
  if (qrStatus) {
    qrStatus.textContent = requireQrForUnlock
      ? "📷 Aktif: Öğretmenler yalnızca QR kod okutarak açıp kendi tahtasını kilitleyebilir."
      : "🔓 Kapalı: Öğretmenler hem QR okutabilir hem listeden sınıf seçip açabilir.";
    qrStatus.style.color = requireQrForUnlock ? "#fbbf24" : "#34d399";
  }
}

async function toggleQrPolicySetting() {
  const qrToggle = document.getElementById("adminQrPolicyToggle");
  if (!qrToggle) return;
  const desired = Boolean(qrToggle.checked);
  if (!getAdminTokenValue()) {
    qrToggle.checked = Boolean(requireQrForUnlock);
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }
  qrToggle.disabled = true;
  try {
    const res = await fetch("/api/settings/qr-policy", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ require_qr_for_unlock: desired })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      requireQrForUnlock = Boolean(data.require_qr_for_unlock);
      applyQrOnlyTeacherPolicy();
      showToast(data.message || "QR politikası güncellendi.", "success");
    } else {
      qrToggle.checked = Boolean(requireQrForUnlock);
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "QR politikası güncellenemedi!", "error");
    }
  } catch (err) {
    qrToggle.checked = Boolean(requireQrForUnlock);
    showToast("Sunucu hatası: " + err, "error");
  } finally {
    qrToggle.disabled = false;
  }
}

function switchAdminManageSection(sectionKey) {
  const keys = ["bulk", "comms", "pardus", "settings"];
  const target = keys.includes(sectionKey) ? sectionKey : "bulk";
  keys.forEach(k => {
    const sec = document.getElementById(`adminManageSec-${k}`);
    const btn = document.getElementById(`adminMenuBtn-${k}`);
    if (sec) sec.classList.toggle("hidden", k !== target);
    if (btn) btn.classList.toggle("active", k === target);
  });
  if (target === "settings") fetchBoardKeyStatus();
  if (target === "pardus") fetchRemoteExecStatus();
}

async function fetchSchoolName() {
  try {
    const res = await fetch("/api/settings/school");
    if (res.ok) {
      const data = await res.json();
      const input = document.getElementById("schoolNameInput");
      if (input && data.school_name) {
        input.value = data.school_name;
      }
      requireQrForUnlock = Boolean(data.require_qr_for_unlock);
      applyQrOnlyTeacherPolicy();
    }
  } catch (e) {
    console.log("Kurum adı çekilemedi:", e);
  }
}

async function sendSchoolNameUpdate() {
  const adminToken = getAdminTokenValue();
  const schoolName = document.getElementById("schoolNameInput").value.trim();

  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapın!", "error");
    return;
  }
  if (!schoolName) {
    showToast("Lütfen Okul / Kurum adını yazın!", "error");
    return;
  }

  try {
    const res = await fetch("/api/settings/school", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        school_name: schoolName
      })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      showToast(data.message, "success");
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Kurum adı güncellenemedi!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

// -------------------------------------------------------------
// 🔐 PIN & Güvenlik Ayarları (Öğretmen & İdare PIN Değiştirme)
// -------------------------------------------------------------
async function sendPinUpdate() {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }

  const newTeacherEl = document.getElementById("newTeacherPin");
  const newAdminEl = document.getElementById("newAdminPin");
  const confirmAdminEl = document.getElementById("confirmAdminPin");
  const btn = document.getElementById("btnUpdatePins");

  const newTeacherPin = (newTeacherEl?.value || "").trim();
  const newAdminPin = (newAdminEl?.value || "").trim();
  const confirmAdminPin = (confirmAdminEl?.value || "").trim();

  if (!newTeacherPin && !newAdminPin) {
    showToast("Lütfen değiştirmek istediğiniz yeni PIN kodunu giriniz!", "error");
    return;
  }

  const pinRegex = /^\d{4,8}$/;
  const adminPwdRegex = /^[\x21-\x7e]{4,32}$/;
  if (newTeacherPin && !pinRegex.test(newTeacherPin)) {
    showToast("Öğretmen PIN kodu 4 ile 8 hane arasında sadece rakamlardan oluşmalıdır!", "error");
    newTeacherEl?.focus();
    return;
  }
  if (newAdminPin && !adminPwdRegex.test(newAdminPin)) {
    showToast("İdare şifresi 4 ile 32 karakter arasında olmalı ve boşluk içermemelidir!", "error");
    newAdminEl?.focus();
    return;
  }
  if (newAdminPin && newAdminPin !== confirmAdminPin) {
    showToast("Yeni İdare PIN kodları birbiriyle eşleşmiyor!", "error");
    confirmAdminEl?.focus();
    return;
  }

  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Güncelleniyor...";
  }

  try {
    const res = await fetch("/api/settings/pins", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        new_teacher_pin: newTeacherPin || null,
        new_admin_pin: newAdminPin || null
      })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      if (data.token) {
        adminSessionToken = data.token;
      }
      if (newTeacherEl) newTeacherEl.value = "";
      if (newAdminEl) newAdminEl.value = "";
      if (confirmAdminEl) confirmAdminEl.value = "";
      showToast(data.message || "PIN kodları güncellendi!", "success");
    } else {
      if (res.status === 401) {
        logoutAdminPanel(true);
      }
      showToast(data.detail || "PIN kodları güncellenemedi!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "💾 PIN Kodlarını Güncelle";
    }
  }
}

// -------------------------------------------------------------
// 🔑 Tek Tıkla Tahta Güvenlik Anahtarı & TOTP Dağıtımı
// -------------------------------------------------------------
function generateRandomBoardKey() {
  const chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789-_";
  const arr = new Uint8Array(24);
  if (window.crypto && window.crypto.getRandomValues) {
    window.crypto.getRandomValues(arr);
  } else {
    for (let i = 0; i < arr.length; i++) arr[i] = Math.floor(Math.random() * 256);
  }
  let out = "etap-";
  for (let i = 0; i < arr.length; i++) {
    out += chars[arr[i] % chars.length];
  }
  const input = document.getElementById("provisionBoardKey");
  if (input) input.value = out;
}

async function copyBoardKeyInput() {
  const input = document.getElementById("provisionBoardKey");
  const val = (input?.value || "").trim();
  if (!val) {
    showToast("Önce bir anahtar yazın veya '🎲 Üret' butonuna basın!", "error");
    return;
  }
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(val);
    } else if (input) {
      input.select();
      document.execCommand("copy");
    }
    showToast("Tahta anahtarı panoya kopyalandı! 📋", "success");
  } catch (e) {
    showToast("Kopyalanamadı, lütfen kutudan elle seçip kopyalayın.", "error");
  }
}

async function fetchBoardKeyStatus() {
  const badge = document.getElementById("boardKeyStatusBadge");
  const syncBtn = document.getElementById("btnSyncExistingKey");
  const token = getAdminTokenValue();
  if (!badge || !token) return;

  try {
    const res = await fetch("/api/settings/board-key-status", {
      headers: getAdminHeaders()
    });
    if (!res.ok) return;
    const data = await res.json();
    if (data.configured) {
      badge.textContent = `✅ Render Sunucu Anahtarı Aktif (${data.masked || "****"})`;
      badge.style.color = "#34d399";
      if (syncBtn) syncBtn.classList.remove("hidden");
    } else {
      badge.textContent = "⚠️ Render Environment → BOARD_API_KEY henüz tanımlı değil (boş)";
      badge.style.color = "#fbbf24";
      if (syncBtn) syncBtn.classList.add("hidden");
    }
  } catch (e) {}
}

async function syncExistingServerKeyToBoards() {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }

  const btn = document.getElementById("btnSyncExistingKey");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Eşitleniyor...";
  }
  try {
    const res = await fetch("/api/bulk/provision-key", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ board_key: "", sync_totp: true })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message || "Mevcut sunucu anahtarı tahtalara eşitlendi!", "success");
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Eşitleme başarısız!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "🔄 Mevcut Render Anahtarını & TOTP'yi Yeni Tahtalara Eşitle";
    }
  }
}

async function provisionBoardKeyToAll() {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }

  const input = document.getElementById("provisionBoardKey");
  const btn = document.getElementById("btnProvisionKey");
  const boardKey = (input?.value || "").trim();

  if (!/^[\x21-\x7e]{8,64}$/.test(boardKey)) {
    showToast("Tahta anahtarı 8-64 karakter arasında olmalı ve boşluk içermemelidir!", "error");
    input?.focus();
    return;
  }

  if (!confirm(
    `🔑 Bağlı tüm akıllı tahtalara şu güvenlik anahtarı kaydedilecektir:\n\n${boardKey}\n\n` +
    "Ardından bu anahtarı Render → Environment → BOARD_API_KEY alanına girdiğinizde yalnızca gerçek tahtalar bağlanabilecektir. Onaylıyor musunuz?"
  )) {
    return;
  }

  if (btn) {
    btn.disabled = true;
    btn.textContent = "⏳ Dağıtılıyor...";
  }

  try {
    const res = await fetch("/api/bulk/provision-key", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ board_key: boardKey, sync_totp: true })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      showToast(data.message || "Tahta anahtarı tüm bağlı tahtalara dağıtıldı!", "success");
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Anahtar dağıtılamadı!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "📡 Bağlı Tüm Tahtalara Dağıt";
    }
  }
}

// -------------------------------------------------------------
// 🖥️ Canlı Tahta Filosu, Yöntem 1 (Canlı İzle) & Yöntem 2 (Önizleme Duvarı)
// -------------------------------------------------------------
let currentScreenshotBoard = null;
const LIVE_WATCH_INTERVAL_MS = 1800;
const LIVE_WATCH_MAX_MS = 180000;
let liveWatchActive = false;
let liveWatchSessionId = 0;
let liveWatchTimer = null;
let liveWatchStartedAt = 0;
let currentLiveFrameHash = "";

const PREVIEW_WALL_INTERVAL_MS = 9000;
const PREVIEW_WALL_MAX_MS = 180000;
let previewWallActive = false;
let previewWallSessionId = 0;
let previewWallTimer = null;
let previewWallStartedAt = 0;
let previewWallHashes = {};
let previewWallImages = {};
let resumePreviewWallAfterModal = false;

async function fetchAdminFleet() {
  const container = document.getElementById("adminFleetContainer");
  if (container && !previewWallActive) {
    container.innerHTML = '<div style="text-align:center; padding:15px; color:#38bdf8;"><div class="spinner"></div><div style="margin-top:8px;">Tahtalar taranıyor...</div></div>';
  }
  await fetchOnlineBoards();
}

function renderAdminBoardFleet(boards) {
  const container = document.getElementById("adminFleetContainer");
  if (!container) return;

  container.classList.toggle("wall-mode", previewWallActive);

  if (!boards || boards.length === 0) {
    container.innerHTML = "";
    const emptyEl = document.createElement("div");
    emptyEl.style.cssText = "text-align:center; padding:18px; color:#94a3b8; font-size:0.88rem; grid-column: 1 / -1;";
    emptyEl.textContent = "⚠️ Şu anda açık ve çevrimiçi olan akıllı tahta bulunmuyor.";
    container.appendChild(emptyEl);
    return;
  }

  container.innerHTML = "";
  boards.forEach(b => {
    const isUnlocked = b.status === "unlocked";
    const isUpdating = b.status === "updating";
    let statusText = isUnlocked ? "🟢 Açık (Derste)" : "🔒 Kilitli (Beklemede)";
    let statusClass = isUnlocked ? "online-unlocked" : "online-locked";
    if (isUpdating) {
      statusText = b.update_msg ? `🔄 ${b.update_msg}` : "🔄 Güncelleniyor...";
      statusClass = "online-updating";
    }
    const displayName = b.name || b.id;

    const card = document.createElement("div");
    card.className = "fleet-card";

    const infoDiv = document.createElement("div");
    infoDiv.className = "fleet-info";

    const topRow = document.createElement("div");
    topRow.className = "fleet-top-row";

    const nameSpan = document.createElement("span");
    nameSpan.className = "fleet-name";
    nameSpan.textContent = `🖥️ ${displayName}`;
    topRow.appendChild(nameSpan);

    if (b.version) {
      const verSpan = document.createElement("span");
      verSpan.className = "fleet-version-badge";
      verSpan.textContent = b.version;
      topRow.appendChild(verSpan);
    }

    const statusSpan = document.createElement("span");
    statusSpan.className = `fleet-status ${statusClass}`;
    statusSpan.textContent = statusText;

    infoDiv.appendChild(topRow);
    infoDiv.appendChild(statusSpan);

    const pInfo = b.pardus_info || {};
    if (pInfo && pInfo.state) {
      const pBadge = document.createElement("span");
      let pCls = "fleet-pardus-badge";
      let pTxt = "📦 Pardus";
      if (pInfo.state === "checking") {
        const pct = typeof pInfo.progress_pct === "number" ? ` %${pInfo.progress_pct}` : "";
        pTxt = `📦 Pardus kontrol ediliyor...${pct}`;
      } else if (pInfo.state === "upgrading") {
        const pct = typeof pInfo.progress_pct === "number" ? ` %${pInfo.progress_pct}` : "";
        const elapsed = (typeof pInfo.elapsed_sec === "number" && pInfo.elapsed_sec > 0) ? ` (${pInfo.elapsed_sec} sn)` : "";
        pTxt = `⬆️ Pardus güncelleniyor...${pct}${elapsed}`;
      } else if (pInfo.state === "error") {
        pTxt = "⚠️ Pardus işlem hatası";
      } else if (typeof pInfo.count === "number" && pInfo.count > 0) {
        pCls += " has-updates";
        pTxt = `📦 ${pInfo.count} Pardus güncellemesi`;
      } else if (pInfo.reboot_required) {
        pCls += " has-updates";
        pTxt = "🔄 Yeniden başlatma gerekli";
      } else {
        pCls += " up-to-date";
        pTxt = "✅ Pardus güncel";
      }
      pBadge.className = pCls;
      pBadge.textContent = pTxt;
      infoDiv.appendChild(pBadge);
    }

    card.appendChild(infoDiv);

    if (previewWallActive) {
      const cachedImg = isSafeImageDataUri(previewWallImages[b.id]) ? previewWallImages[b.id] : "";
      const thumbBox = document.createElement("div");
      thumbBox.className = "fleet-thumb-box";
      thumbBox.title = "Büyük canlı izlemeyi aç";
      thumbBox.addEventListener("click", () => openScreenshotModal(b.id, displayName, true));

      const thumbImg = document.createElement("img");
      thumbImg.className = `fleet-thumb-img${cachedImg ? "" : " hidden"}`;
      thumbImg.dataset.thumbBoard = b.id;
      if (cachedImg) thumbImg.src = cachedImg;
      thumbImg.alt = displayName;

      const thumbPh = document.createElement("div");
      thumbPh.className = `fleet-thumb-placeholder${cachedImg ? " hidden" : ""}`;
      thumbPh.dataset.thumbPlaceholder = b.id;
      thumbPh.textContent = "🖼️ Kare bekleniyor...";

      const thumbBadge = document.createElement("span");
      thumbBadge.className = "fleet-thumb-badge";
      thumbBadge.textContent = "▶ Canlı";

      thumbBox.appendChild(thumbImg);
      thumbBox.appendChild(thumbPh);
      thumbBox.appendChild(thumbBadge);
      card.appendChild(thumbBox);
    }

    const actionsDiv = document.createElement("div");
    actionsDiv.className = "fleet-actions-grid";

    const btnLockToggle = document.createElement("button");
    btnLockToggle.type = "button";
    if (isUnlocked) {
      btnLockToggle.className = "btn-board-lock";
      btnLockToggle.title = "Bu tahtayı kilitle";
      btnLockToggle.textContent = "🔒 Kilitle";
    } else {
      btnLockToggle.className = "btn-board-unlock";
      btnLockToggle.title = "Bu tahtanın kilidini aç";
      btnLockToggle.textContent = "🔓 Aç";
    }
    btnLockToggle.addEventListener("click", () => triggerSingleBoardLockToggle(b.id, displayName, isUnlocked));

    const btnPower = document.createElement("button");
    btnPower.type = "button";
    btnPower.className = "btn-board-power";
    btnPower.title = "Bu tahtayı kapat (shutdown)";
    btnPower.textContent = "⏻ Kapat";
    btnPower.addEventListener("click", () => triggerSingleBoardPoweroff(b.id, displayName));

    const btnShot = document.createElement("button");
    btnShot.type = "button";
    btnShot.className = "btn-screenshot";
    btnShot.textContent = "📸 Ekran";
    btnShot.addEventListener("click", () => openScreenshotModal(b.id, displayName));

    const btnUpdate = document.createElement("button");
    btnUpdate.type = "button";
    btnUpdate.className = "btn-update-board";
    btnUpdate.title = "Bu tahtayı uzaktan güncelle";
    btnUpdate.textContent = "🔄 Güncelle";
    btnUpdate.addEventListener("click", () => triggerSingleBoardUpdate(b.id, displayName));

    const btnPardus = document.createElement("button");
    btnPardus.type = "button";
    btnPardus.className = "btn-pardus-board";
    btnPardus.title = "Pardus sistem güncellemelerini yönet";
    btnPardus.textContent = "📦 Pardus";
    btnPardus.addEventListener("click", () => openPardusBoardModal(b.id, displayName));

    const btnExec = document.createElement("button");
    btnExec.type = "button";
    btnExec.className = "btn-exec-board";
    btnExec.title = "2FA Korumalı Uzaktan Uçbirim";
    btnExec.textContent = "💻 Uçbirim";
    btnExec.addEventListener("click", () => openRemoteExecModal(b.id, displayName));

    actionsDiv.appendChild(btnLockToggle);
    actionsDiv.appendChild(btnPower);
    actionsDiv.appendChild(btnShot);
    actionsDiv.appendChild(btnUpdate);
    actionsDiv.appendChild(btnPardus);
    actionsDiv.appendChild(btnExec);
    card.appendChild(actionsDiv);

    container.appendChild(card);
  });
}

function togglePreviewWall() {
  if (previewWallActive) {
    stopPreviewWall();
  } else {
    startPreviewWall();
  }
}

function startPreviewWall() {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Önizleme duvarı için önce İdare girişi yapınız!", "error");
    return;
  }

  previewWallActive = true;
  previewWallSessionId += 1;
  previewWallStartedAt = Date.now();
  previewWallHashes = {};

  if (previewWallTimer) {
    clearTimeout(previewWallTimer);
    previewWallTimer = null;
  }

  const btn = document.getElementById("btnTogglePreviewWall");
  if (btn) {
    btn.textContent = "⏹️ Duvarı Durdur";
    btn.classList.add("active");
  }
  const banner = document.getElementById("previewWallBanner");
  if (banner) banner.classList.remove("hidden");

  renderAdminBoardFleet(cachedOnlineBoards);
  const mySession = previewWallSessionId;
  fetchPreviewWallTick(mySession);
}

function stopPreviewWall(preserveResumeFlag = false) {
  const wasActive = previewWallActive;
  previewWallActive = false;
  previewWallSessionId += 1;
  if (previewWallTimer) {
    clearTimeout(previewWallTimer);
    previewWallTimer = null;
  }
  if (!preserveResumeFlag) {
    resumePreviewWallAfterModal = false;
  }

  const btn = document.getElementById("btnTogglePreviewWall");
  if (btn) {
    btn.textContent = "📺 Önizleme Duvarı";
    btn.classList.remove("active");
  }
  const banner = document.getElementById("previewWallBanner");
  if (banner) banner.classList.add("hidden");

  if (wasActive) {
    renderAdminBoardFleet(cachedOnlineBoards);
  }
}

async function fetchPreviewWallTick(sessionId) {
  if (!previewWallActive || sessionId !== previewWallSessionId) return;

  if (Date.now() - previewWallStartedAt >= PREVIEW_WALL_MAX_MS) {
    stopPreviewWall();
    showToast("⏱️ Önizleme Duvarı kota koruması nedeniyle durduruldu (3 dk).", "info");
    return;
  }

  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    stopPreviewWall();
    return;
  }

  try {
    const res = await fetch("/api/boards/thumbnails", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({
        width: 320,
        quality: 40,
        hashes: previewWallHashes
      })
    });
    const data = await res.json();

    if (!previewWallActive || sessionId !== previewWallSessionId) return;

    if (res.status === 401) {
      logoutAdminPanel(true);
      showToast(data.detail || "Hatalı Müdür/İdare Giriş Kodu!", "error");
      return;
    }

    if (res.ok && data.success && data.thumbnails) {
      const imgs = document.querySelectorAll("#adminFleetContainer img[data-thumb-board]");
      const placeholders = document.querySelectorAll("#adminFleetContainer [data-thumb-placeholder]");

      Object.entries(data.thumbnails).forEach(([boardId, info]) => {
        if (info.frame_hash) {
          previewWallHashes[boardId] = info.frame_hash;
        }
        if (!info.unchanged && isSafeImageDataUri(info.image)) {
          previewWallImages[boardId] = info.image;
          imgs.forEach(img => {
            if (img.dataset.thumbBoard === boardId) {
              img.src = info.image;
              img.classList.remove("hidden");
            }
          });
          placeholders.forEach(ph => {
            if (ph.dataset.thumbPlaceholder === boardId) {
              ph.classList.add("hidden");
            }
          });
        }
      });
    }
  } catch (err) {
    console.warn("Önizleme duvarı karesi alınamadı:", err);
  } finally {
    if (previewWallActive && sessionId === previewWallSessionId) {
      previewWallTimer = setTimeout(() => fetchPreviewWallTick(sessionId), PREVIEW_WALL_INTERVAL_MS);
    }
  }
}

async function openScreenshotModal(boardId, boardName, autoStartLive = false) {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }

  stopLiveWatch();
  if (previewWallActive) {
    resumePreviewWallAfterModal = true;
    stopPreviewWall(true);
  }

  currentScreenshotBoard = { id: boardId, name: boardName };
  currentLiveFrameHash = "";

  const modal = document.getElementById("screenshotModal");
  const title = document.getElementById("screenshotBoardTitle");
  const loading = document.getElementById("screenshotLoading");
  const wrapper = document.getElementById("screenshotImgWrapper");
  const statusEl = document.getElementById("liveWatchStatus");

  title.textContent = `📸 ${boardName} — Canlı Ekran`;
  if (statusEl) {
    statusEl.textContent = "● Anlık Kare";
    statusEl.style.color = "#34d399";
  }
  loading.classList.remove("hidden");
  wrapper.classList.add("hidden");
  modal.classList.remove("hidden");

  const ok = await requestBoardScreenshot(boardId, adminToken, {
    width: autoStartLive ? 720 : 960,
    quality: autoStartLive ? 55 : 72,
    lastHash: "",
    silent: false
  });
  if (ok && autoStartLive && currentScreenshotBoard && currentScreenshotBoard.id === boardId) {
    startLiveWatch();
  }
}

async function refreshCurrentScreenshot() {
  if (!currentScreenshotBoard) return;
  const adminToken = getAdminTokenValue();
  const loading = document.getElementById("screenshotLoading");
  const wrapper = document.getElementById("screenshotImgWrapper");
  currentLiveFrameHash = "";

  loading.classList.remove("hidden");
  wrapper.classList.add("hidden");

  await requestBoardScreenshot(currentScreenshotBoard.id, adminToken, {
    width: liveWatchActive ? 720 : 960,
    quality: liveWatchActive ? 55 : 72,
    lastHash: "",
    silent: false
  });
}

async function requestBoardScreenshot(boardId, adminToken, options = {}) {
  const loading = document.getElementById("screenshotLoading");
  const wrapper = document.getElementById("screenshotImgWrapper");
  const img = document.getElementById("screenshotImg");
  const timeEl = document.getElementById("screenshotTimestamp");
  const statusEl = document.getElementById("liveWatchStatus");

  const width = options.width ?? 960;
  const quality = options.quality ?? 72;
  const lastHash = options.lastHash || "";
  const silent = Boolean(options.silent);

  try {
    const res = await fetch("/api/board/screenshot", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(adminToken ? { "X-Admin-Token": adminToken } : {})
      },
      body: JSON.stringify({
        board_id: boardId,
        width: width,
        quality: quality,
        last_hash: lastHash
      })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      const d = new Date((data.timestamp || Date.now() / 1000) * 1000);
      timeEl.textContent = `🕒 Son Kontrol: ${d.toLocaleTimeString("tr-TR")}`;

      if (data.frame_hash) {
        currentLiveFrameHash = data.frame_hash;
      }

      if (data.unchanged) {
        if (statusEl && liveWatchActive) {
          statusEl.textContent = "⚡ Sabit Ekran (0 KB)";
          statusEl.style.color = "#38bdf8";
        }
        return true;
      }

      if (isSafeImageDataUri(data.image)) {
        img.src = data.image;
        loading.classList.add("hidden");
        wrapper.classList.remove("hidden");
        if (statusEl && liveWatchActive) {
          statusEl.innerHTML = '<span class="live-dot-active"></span> CANLI (2 sn)';
          statusEl.style.color = "#f87171";
        }
        return true;
      }
    }

    if (silent) {
      if (res.status === 401) {
        closeScreenshotModal();
        logoutAdminPanel(true);
        showToast(data.detail || "İdare oturumu sona erdi.", "error");
      } else if (res.status === 404) {
        stopLiveWatch();
        showToast(data.detail || "Canlı izleme durduruldu.", "error");
      } else if (statusEl && liveWatchActive) {
        statusEl.textContent = "⚠️ Kare gecikti";
        statusEl.style.color = "#fbbf24";
      }
      return false;
    }

    loading.classList.add("hidden");
    showToast(data.detail || "Ekran görüntüsü alınamadı!", "error");
    closeScreenshotModal();
    if (res.status === 401) {
      logoutAdminPanel(true);
    }
    return false;
  } catch (err) {
    if (silent) {
      if (statusEl && liveWatchActive) {
        statusEl.textContent = "⚠️ Bağlantı bekleniyor";
        statusEl.style.color = "#fbbf24";
      }
      return false;
    }
    loading.classList.add("hidden");
    showToast("Sunucu bağlantı hatası: " + err, "error");
    closeScreenshotModal();
    return false;
  }
}

function toggleLiveWatch() {
  if (liveWatchActive) {
    stopLiveWatch();
  } else {
    startLiveWatch();
  }
}

function startLiveWatch() {
  if (!currentScreenshotBoard) return;
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }

  liveWatchActive = true;
  liveWatchSessionId += 1;
  liveWatchStartedAt = Date.now();
  if (liveWatchTimer) {
    clearTimeout(liveWatchTimer);
    liveWatchTimer = null;
  }

  const btn = document.getElementById("btnToggleLiveWatch");
  if (btn) {
    btn.textContent = "⏹️ Canlı İzlemeyi Durdur";
    btn.classList.add("live-active");
  }
  const statusEl = document.getElementById("liveWatchStatus");
  if (statusEl) {
    statusEl.innerHTML = '<span class="live-dot-active"></span> CANLI (2 sn)';
    statusEl.style.color = "#f87171";
  }

  const mySession = liveWatchSessionId;
  liveWatchTimer = setTimeout(() => fetchLiveWatchTick(mySession), LIVE_WATCH_INTERVAL_MS);
}

function stopLiveWatch() {
  liveWatchActive = false;
  liveWatchSessionId += 1;
  if (liveWatchTimer) {
    clearTimeout(liveWatchTimer);
    liveWatchTimer = null;
  }

  const btn = document.getElementById("btnToggleLiveWatch");
  if (btn) {
    btn.textContent = "🔴 Canlı İzle";
    btn.classList.remove("live-active");
  }
  const statusEl = document.getElementById("liveWatchStatus");
  if (statusEl) {
    statusEl.textContent = "● Anlık Kare";
    statusEl.style.color = "#34d399";
  }
}

async function fetchLiveWatchTick(sessionId) {
  if (!liveWatchActive || sessionId !== liveWatchSessionId || !currentScreenshotBoard) return;

  if (Date.now() - liveWatchStartedAt >= LIVE_WATCH_MAX_MS) {
    stopLiveWatch();
    showToast("⏱️ Canlı izleme kota koruması nedeniyle durduruldu (3 dk).", "info");
    return;
  }

  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    stopLiveWatch();
    return;
  }

  await requestBoardScreenshot(currentScreenshotBoard.id, adminToken, {
    width: 720,
    quality: 55,
    lastHash: currentLiveFrameHash,
    silent: true
  });

  if (liveWatchActive && sessionId === liveWatchSessionId) {
    liveWatchTimer = setTimeout(() => fetchLiveWatchTick(sessionId), LIVE_WATCH_INTERVAL_MS);
  }
}

function closeScreenshotModal() {
  stopLiveWatch();
  currentScreenshotBoard = null;
  currentLiveFrameHash = "";
  const modal = document.getElementById("screenshotModal");
  if (modal) modal.classList.add("hidden");

  if (resumePreviewWallAfterModal) {
    resumePreviewWallAfterModal = false;
    const isFleetViewVisible = document.getElementById("adminTab")?.classList.contains("active") &&
      document.getElementById("adminSubFleetView")?.classList.contains("active");
    if (isFleetViewVisible && !document.hidden) {
      startPreviewWall();
    }
  }
}

// -------------------------------------------------------------
// ⚡ Toplu Yönetim Aksiyonları
// -------------------------------------------------------------
async function triggerBulkAction(action) {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }

  const endpointMap = {
    lock: "/api/bulk/lock",
    unlock: "/api/bulk/unlock",
    poweroff: "/api/bulk/poweroff",
    update: "/api/bulk/update"
  };

  if (action === "unlock" && !confirm("⚠️ DİKKAT: Okuldaki tüm akıllı tahtaların kilidi AÇILACAKTIR!\n\nOnaylıyor musunuz?")) {
    return;
  }

  try {
    const res = await fetch(endpointMap[action], {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({})
    });
    const data = await res.json();

    if (res.ok && data.success) {
      showToast(data.message, "success");
      fetchOnlineBoards();
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "İşlem gerçekleştirilemedi!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

function confirmBulkPoweroff() {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }

  if (confirm("🛑 DİKKAT: Okuldaki açık olan TÜM akıllı tahtalar tamamen kapatılacaktır (shutdown)!\n\nDevam etmek istiyor musunuz?")) {
    triggerBulkAction("poweroff");
  }
}

function confirmBulkUpdate() {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }

  if (confirm("🔄 DİKKAT: Okuldaki çevrimiçi TÜM akıllı tahtalar GitHub'dan en güncel sürüme otomatik güncellenip yeniden başlatılacaktır.\n\nDevam etmek istiyor musunuz?")) {
    triggerBulkAction("update");
  }
}

async function triggerSingleBoardLockToggle(boardId, boardName, isCurrentlyUnlocked) {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }
  const endpoint = isCurrentlyUnlocked ? "/api/board/lock" : "/api/board/unlock";
  try {
    const res = await fetch(endpoint, {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ board_id: boardId })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message, "success");
      fetchAdminFleet();
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "İşlem gerçekleştirilemedi!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

async function triggerSingleBoardPoweroff(boardId, boardName) {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }
  if (!confirm(`⏻ '${boardName}' tahtası tamamen kapatılacaktır (shutdown).\n\nOnaylıyor musunuz?`)) {
    return;
  }
  try {
    const res = await fetch("/api/board/poweroff", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ board_id: boardId })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message, "success");
      fetchAdminFleet();
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Kapatma komutu gönderilemedi!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

async function triggerSingleBoardUpdate(boardId, boardName) {
  const adminToken = getAdminTokenValue();
  if (!adminToken) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }

  if (!confirm(`🔄 '${boardName}' tahtası GitHub üzerinden en güncel sürüme güncellenip yeniden başlatılsın mı?`)) {
    return;
  }

  try {
    const res = await fetch("/api/board/update", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ board_id: boardId })
    });
    const data = await res.json();

    if (res.ok && data.success) {
      showToast(data.message, "success");
      fetchOnlineBoards();
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Güncelleme komutu gönderilemedi!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

function escapeHtml(str) {
  if (!str) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

// -------------------------------------------------------------
// 🔢 Çevrimdışı RFC 6238 HMAC-SHA256 TOTP (Gizli Tohumlu 4 Haneli PIN)
// -------------------------------------------------------------
const _SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2
]);

function _sha256Bytes(data) {
  const len = data.length;
  const bitLenHi = Math.floor((len * 8) / 0x100000000);
  const bitLenLo = (len * 8) >>> 0;
  const paddedLen = Math.ceil((len + 9) / 64) * 64;
  const buf = new Uint8Array(paddedLen);
  buf.set(data);
  buf[len] = 0x80;
  const view = new DataView(buf.buffer);
  view.setUint32(paddedLen - 8, bitLenHi, false);
  view.setUint32(paddedLen - 4, bitLenLo, false);

  let h0 = 0x6a09e667, h1 = 0xbb67ae85, h2 = 0x3c6ef372, h3 = 0xa54ff53a;
  let h4 = 0x510e527f, h5 = 0x9b05688c, h6 = 0x1f83d9ab, h7 = 0x5be0cd19;
  const w = new Uint32Array(64);

  for (let off = 0; off < paddedLen; off += 64) {
    for (let i = 0; i < 16; i++) {
      w[i] = view.getUint32(off + i * 4, false);
    }
    for (let i = 16; i < 64; i++) {
      const x0 = w[i - 15], x1 = w[i - 2];
      const s0 = ((x0 >>> 7) | (x0 << 25)) ^ ((x0 >>> 18) | (x0 << 14)) ^ (x0 >>> 3);
      const s1 = ((x1 >>> 17) | (x1 << 15)) ^ ((x1 >>> 19) | (x1 << 13)) ^ (x1 >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
    for (let i = 0; i < 64; i++) {
      const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
      const ch = (e & f) ^ (~e & g);
      const temp1 = (h + S1 + ch + _SHA256_K[i] + w[i]) >>> 0;
      const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const temp2 = (S0 + maj) >>> 0;
      h = g; g = f; f = e; e = (d + temp1) >>> 0;
      d = c; c = b; b = a; a = (temp1 + temp2) >>> 0;
    }
    h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0; h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0; h5 = (h5 + f) >>> 0; h6 = (h6 + g) >>> 0; h7 = (h7 + h) >>> 0;
  }

  const out = new Uint8Array(32);
  const outView = new DataView(out.buffer);
  [h0, h1, h2, h3, h4, h5, h6, h7].forEach((val, idx) => outView.setUint32(idx * 4, val, false));
  return out;
}

function _hmacSha256Bytes(keyBytes, msgBytes) {
  let k = keyBytes;
  if (k.length > 64) {
    k = _sha256Bytes(k);
  }
  const oPad = new Uint8Array(64 + 32);
  const iPad = new Uint8Array(64 + msgBytes.length);
  for (let i = 0; i < 64; i++) {
    const kb = i < k.length ? k[i] : 0;
    oPad[i] = kb ^ 0x5c;
    iPad[i] = kb ^ 0x36;
  }
  iPad.set(msgBytes, 64);
  const innerHash = _sha256Bytes(iPad);
  oPad.set(innerHash, 64);
  return _sha256Bytes(oPad);
}

function computeTotpCode(secret, nowSec, digits = 4, period = 30) {
  if (!secret) return "----";
  const counter = Math.floor(nowSec / period);
  const msg = new Uint8Array(8);
  const view = new DataView(msg.buffer);
  view.setUint32(0, Math.floor(counter / 0x100000000), false);
  view.setUint32(4, counter >>> 0, false);

  const keyBytes = new TextEncoder().encode(secret);
  const digest = _hmacSha256Bytes(keyBytes, msg);
  const offset = digest[digest.length - 1] & 0x0f;
  const codeInt = (
    ((digest[offset] & 0x7f) << 24) |
    ((digest[offset + 1] & 0xff) << 16) |
    ((digest[offset + 2] & 0xff) << 8) |
    (digest[offset + 3] & 0xff)
  ) >>> 0;
  return String(codeInt % Math.pow(10, digits)).padStart(digits, "0");
}

function startTotpGenerator() {
  updateTotpCode();
  setInterval(updateTotpCode, 1000);
}

function updateTotpCode() {
  const now = Math.floor(Date.now() / 1000);
  const period = 30; // 30 saniyelik periyot
  const remainingSec = period - (now % period);

  const activeSecret = totpSecret || localStorage.getItem("etap_totp_secret") || "";
  const pinCode = activeSecret ? computeTotpCode(activeSecret, now, 4, period) : "----";

  const codeEl = document.getElementById("totpCode");
  const barEl = document.getElementById("totpBar");
  const secEl = document.getElementById("totpSec");

  if (codeEl) codeEl.textContent = pinCode;
  if (barEl) barEl.style.width = `${(remainingSec / period) * 100}%`;
  if (secEl) secEl.textContent = activeSecret ? `${remainingSec} saniye sonra değişecek` : "Öğretmen doğrulaması bekleniyor";
}

// -------------------------------------------------------------
// 🔔 Bildirim Toast'ı
// -------------------------------------------------------------
function showToast(text, type = "info") {
  const toast = document.getElementById("toast");
  toast.textContent = text;
  toast.className = `toast ${type}`;
  toast.classList.remove("hidden");

  setTimeout(() => {
    toast.classList.add("hidden");
  }, 3500);
}

// -------------------------------------------------------------
// 📱 PWA & Mobil Uygulama Kurulum Yöneticisi
// -------------------------------------------------------------
let deferredInstallPrompt = null;

function setupPwa() {
  // 1. Service Worker Kaydı (Çevrimdışı önbellek ve PWA kabiliyeti)
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js")
        .then((reg) => {
          console.log("📦 ServiceWorker başarıyla devrede:", reg.scope);
        })
        .catch((err) => {
          console.warn("⚠️ ServiceWorker kaydı:", err);
        });
    });
  }

  // 2. Uygulama zaten standalone modunda açılmışsa bildirimleri gizle
  const isStandalone = window.matchMedia("(display-mode: standalone)").matches || 
                       window.navigator.standalone === true;
  if (isStandalone) {
    console.log("📱 Uygulama tam ekran standalone modunda çalışıyor.");
    return;
  }

  // 3. Android / Chrome: 'Uygulamayı Yükle' tetikleyicisini dinle
  window.addEventListener("beforeinstallprompt", (e) => {
    e.preventDefault();
    deferredInstallPrompt = e;
    const banner = document.getElementById("pwaInstallBanner");
    if (banner && !sessionStorage.getItem("pwa_dismissed")) {
      banner.classList.remove("hidden");
    }
  });

  const installBtn = document.getElementById("pwaInstallBtn");
  if (installBtn) {
    installBtn.addEventListener("click", async () => {
      if (deferredInstallPrompt) {
        deferredInstallPrompt.prompt();
        const { outcome } = await deferredInstallPrompt.userChoice;
        console.log("Kullanıcı yükleme tercihi:", outcome);
        deferredInstallPrompt = null;
        dismissPwaBanner();
      }
    });
  }

  // 4. iOS (iPhone Safari) Tespiti ve Rehber Gösterimi
  const userAgent = window.navigator.userAgent.toLowerCase();
  const isIos = /iphone|ipad|ipod/.test(userAgent);
  const isSafari = /^((?!chrome|android).)*safari/i.test(navigator.userAgent);

  if (isIos && isSafari && !isStandalone && !sessionStorage.getItem("ios_guide_dismissed")) {
    const iosGuide = document.getElementById("iosInstallGuide");
    if (iosGuide) {
      setTimeout(() => {
        iosGuide.classList.remove("hidden");
      }, 1200);
    }
  }
}

function dismissPwaBanner() {
  const banner = document.getElementById("pwaInstallBanner");
  if (banner) banner.classList.add("hidden");
  sessionStorage.setItem("pwa_dismissed", "true");
}

function dismissIosGuide() {
  const guide = document.getElementById("iosInstallGuide");
  if (guide) guide.classList.add("hidden");
  sessionStorage.setItem("ios_guide_dismissed", "true");
}

// Telefon arka plana alındığında veya ekran kapandığında kota koruması olarak akışları durdur
document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    stopLiveWatch();
    stopPreviewWall();
  }
});

// -------------------------------------------------------------
// 🐧 Pardus Sistem Güncelleme, Program Kurucu & 2FA Uzaktan Uçbirim
// -------------------------------------------------------------
function hasValidExecToken() {
  return Boolean(adminExecToken && Date.now() < adminExecExpiresAt);
}

function updatePkgExecNotice() {
  const el = document.getElementById("pkgExecLockNotice");
  if (!el) return;
  if (!execStatusCache.enabled) {
    el.textContent = "⚠️ Program Kurucu & Uçbirim sunucuda kapalı (ENABLE_REMOTE_EXEC=false).";
    el.style.color = "#f87171";
  } else if (hasValidExecToken()) {
    const rem = Math.max(1, Math.ceil((adminExecExpiresAt - Date.now()) / 1000));
    el.textContent = `🔓 2FA Yetki Açık (${rem} sn kaldı) — Paket kurma/kaldırma hazır.`;
    el.style.color = "#34d399";
  } else {
    el.textContent = "🔒 Program kurma/kaldırma için Uçbirim Yetkisi (2FA) gerekir.";
    el.style.color = "#fbbf24";
  }
}

async function fetchRemoteExecStatus() {
  if (!getAdminTokenValue()) return;
  try {
    const headers = getAdminHeaders();
    if (hasValidExecToken()) headers["X-Exec-Token"] = adminExecToken;
    const res = await fetch("/api/admin/exec/status", { headers });
    if (!res.ok) return;
    const data = await res.json();
    execStatusCache = data;
    if (!data.unlocked && adminExecToken) {
      adminExecToken = "";
      adminExecExpiresAt = 0;
    }
    updatePkgExecNotice();
  } catch (e) {
    // sessizce yoksay
  }
}

let pardusPollTimer = null;

function stopPardusModalPolling() {
  if (pardusPollTimer) {
    clearInterval(pardusPollTimer);
    pardusPollTimer = null;
  }
}

function startPardusModalPolling() {
  stopPardusModalPolling();
  pardusPollTimer = setInterval(async () => {
    if (!activePardusBoardId) {
      stopPardusModalPolling();
      return;
    }
    const modal = document.getElementById("pardusBoardModal");
    if (!modal || modal.classList.contains("hidden")) {
      stopPardusModalPolling();
      return;
    }
    await fetchAdminFleet();
    const fresh = cachedOnlineBoards.find(b => b.id === activePardusBoardId);
    if (fresh) {
      renderPardusModalData(fresh);
      const st = fresh.pardus_info?.state;
      if (st !== "checking" && st !== "upgrading") {
        stopPardusModalPolling();
      }
    }
  }, 3000);
}

function formatElapsedTurkish(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  if (s < 60) return `${s} sn`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m} dk ${rem} sn`;
}

function renderPardusModalData(boardObj) {
  const summaryEl = document.getElementById("pardusModalSummary");
  const listEl = document.getElementById("pardusPackagesList");
  const outEl = document.getElementById("pardusCommandOutput");
  const progWrap = document.getElementById("pardusProgressWrap");
  const progBar = document.getElementById("pardusProgressBar");
  const progText = document.getElementById("pardusProgressText");
  if (!summaryEl || !listEl || !outEl) return;

  while (listEl.firstChild) listEl.removeChild(listEl.firstChild);
  const pInfo = (boardObj && boardObj.pardus_info) || {};

  if (!pInfo || !pInfo.state) {
    summaryEl.textContent = "Bu tahta için henüz Pardus kontrolü yapılmadı. 'Kontrol Et' butonuna basınız.";
    outEl.classList.add("hidden");
    progWrap?.classList.add("hidden");
    return;
  }

  let msg = `Durum: ${pInfo.state}`;
  const isActive = pInfo.state === "checking" || pInfo.state === "upgrading";
  const pct = typeof pInfo.progress_pct === "number" ? Math.max(0, Math.min(100, pInfo.progress_pct)) : (isActive ? 10 : 100);
  const elapsedTxt = (typeof pInfo.elapsed_sec === "number" && pInfo.elapsed_sec > 0) ? ` • ⏱️ ${formatElapsedTurkish(pInfo.elapsed_sec)}` : "";

  if (pInfo.state === "checking") {
    msg = `⏳ ${pInfo.progress_msg || "Tahtada 'apt-get update' ve güncelleme taraması çalışıyor..."}${elapsedTxt}`;
  } else if (pInfo.state === "upgrading") {
    msg = `⬆️ ${pInfo.progress_msg || "Pardus sistem güncellemeleri / paket işlemi uygulanıyor..."}${elapsedTxt}`;
  } else if (pInfo.state === "done") {
    msg = (typeof pInfo.count === "number" && pInfo.count > 0)
      ? `📦 ${pInfo.count} adet güncellenebilir Pardus paketi bulundu.`
      : "✅ Pardus sistemi tamamen güncel!";
    if (pInfo.reboot_required) msg += " (🔄 Yeniden başlatma önerilir)";
  } else if (pInfo.state === "error") {
    msg = "⚠️ Pardus işlemi hata ile sonuçlandı.";
  }
  summaryEl.textContent = msg;

  if (progWrap && progBar && progText) {
    if (isActive) {
      progWrap.classList.remove("hidden");
      progBar.style.width = `${pct}%`;
      progText.textContent = `%${pct}${elapsedTxt}`;
    } else {
      progWrap.classList.add("hidden");
    }
  }

  const pkgs = Array.isArray(pInfo.packages) ? pInfo.packages : [];
  if (pkgs.length > 0) {
    pkgs.forEach(line => {
      const row = document.createElement("div");
      row.textContent = `• ${line}`;
      listEl.appendChild(row);
    });
  } else {
    const emptyRow = document.createElement("div");
    emptyRow.textContent = "Listelenecek bekleyen paket yok.";
    emptyRow.style.color = "#94a3b8";
    listEl.appendChild(emptyRow);
  }

  if (pInfo.output) {
    outEl.textContent = pInfo.output;
    outEl.classList.remove("hidden");
  } else {
    outEl.textContent = "";
    outEl.classList.add("hidden");
  }
}

function openPardusBoardModal(boardId, boardName) {
  activePardusBoardId = boardId;
  activePardusBoardName = boardName || boardId;
  const titleEl = document.getElementById("pardusModalTitle");
  if (titleEl) titleEl.textContent = `🐧 Pardus — ${activePardusBoardName}`;
  const boardObj = cachedOnlineBoards.find(b => b.id === boardId);
  renderPardusModalData(boardObj);
  document.getElementById("pardusBoardModal")?.classList.remove("hidden");
  const st = boardObj?.pardus_info?.state;
  if (st === "checking" || st === "upgrading") {
    startPardusModalPolling();
  }
}

function closePardusModal() {
  stopPardusModalPolling();
  document.getElementById("pardusBoardModal")?.classList.add("hidden");
  activePardusBoardId = "";
}

async function checkSelectedBoardPardus() {
  if (!activePardusBoardId) return;
  if (!getAdminTokenValue()) {
    logoutAdminPanel(true);
    return;
  }
  try {
    const res = await fetch("/api/board/pardus-updates/check", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ board_id: activePardusBoardId })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message, "success");
      await fetchAdminFleet();
      const fresh = cachedOnlineBoards.find(b => b.id === activePardusBoardId);
      if (fresh) renderPardusModalData(fresh);
      startPardusModalPolling();
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Kontrol başlatılamadı!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

async function upgradeSelectedBoardPardus() {
  if (!activePardusBoardId) return;
  if (!getAdminTokenValue()) {
    logoutAdminPanel(true);
    return;
  }
  if (!confirm(`⬆️ '${activePardusBoardName}' tahtasında bekleyen tüm Pardus sistem güncellemeleri kurulsun mu?`)) return;
  try {
    const res = await fetch("/api/board/pardus-updates/upgrade", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ board_id: activePardusBoardId })
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message, "success");
      await fetchAdminFleet();
      const fresh = cachedOnlineBoards.find(b => b.id === activePardusBoardId);
      if (fresh) renderPardusModalData(fresh);
      startPardusModalPolling();
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Güncelleme başlatılamadı!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

async function triggerBulkPardusCheck() {
  if (!getAdminTokenValue()) {
    logoutAdminPanel(true);
    return;
  }
  try {
    const res = await fetch("/api/bulk/pardus-updates/check", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({})
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message, "success");
      setTimeout(() => fetchOnlineBoards(), 2500);
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Toplu kontrol başlatılamadı!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

async function confirmBulkPardusUpgrade() {
  if (!getAdminTokenValue()) {
    logoutAdminPanel(true);
    return;
  }
  if (!confirm("⬆️ DİKKAT: Okuldaki çevrimiçi TÜM tahtalarda Pardus APT sistem güncellemeleri arka planda kurulacaktır.\n\nOnaylıyor musunuz?")) return;
  try {
    const res = await fetch("/api/bulk/pardus-updates/upgrade", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({})
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message, "success");
      fetchOnlineBoards();
    } else {
      if (res.status === 401) logoutAdminPanel(true);
      showToast(data.detail || "Toplu güncelleme başlatılamadı!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}

function openRemoteExecUnlockOnly() {
  execUnlockModeOnly = true;
  openRemoteExecModal("", "Program Kurucu 2FA Yetkisi");
}

async function openRemoteExecModal(boardId, boardName) {
  if (!getAdminTokenValue()) {
    logoutAdminPanel(true);
    showToast("Lütfen önce İdare girişi yapınız!", "error");
    return;
  }
  execUnlockModeOnly = !boardId;
  activeExecBoardId = boardId || "";
  activeExecBoardName = boardName || boardId || "Program Kurucu";

  const titleEl = document.getElementById("remoteExecTitle");
  if (titleEl) {
    titleEl.textContent = execUnlockModeOnly
      ? "🔐 Uçbirim & Program Kurucu Yetkisi (2FA)"
      : `💻 Uçbirim — ${activeExecBoardName}`;
  }

  const errEl = document.getElementById("execUnlockError");
  if (errEl) {
    errEl.textContent = "";
    errEl.classList.add("hidden");
  }

  await fetchRemoteExecStatus();

  const disabledNotice = document.getElementById("execDisabledNotice");
  const unlockSec = document.getElementById("execUnlockSection");
  const workSec = document.getElementById("execWorkspaceSection");
  const presetGrid = document.getElementById("execPresetGrid");
  const freeGroup = document.getElementById("execFreeCmdGroup");

  if (!execStatusCache.enabled) {
    disabledNotice?.classList.remove("hidden");
    unlockSec?.classList.add("hidden");
    workSec?.classList.add("hidden");
  } else {
    disabledNotice?.classList.add("hidden");
    if (hasValidExecToken()) {
      unlockSec?.classList.add("hidden");
      workSec?.classList.remove("hidden");
      const rem = Math.max(1, Math.ceil((adminExecExpiresAt - Date.now()) / 1000));
      const ttlBadge = document.getElementById("execTtlBadge");
      if (ttlBadge) ttlBadge.textContent = `🔓 Yetki Açık (~${Math.ceil(rem / 60)} dk)`;
    } else {
      unlockSec?.classList.remove("hidden");
      workSec?.classList.add("hidden");
    }
  }

  if (presetGrid) {
    while (presetGrid.firstChild) presetGrid.removeChild(presetGrid.firstChild);
    if (execUnlockModeOnly) {
      presetGrid.classList.add("hidden");
      freeGroup?.classList.add("hidden");
      const outEl = document.getElementById("remoteExecOutput");
      if (outEl) outEl.textContent = "2FA yetkisi açık! Bu pencereyi kapatıp Program Kur / Kaldır butonlarını kullanabilirsiniz.";
    } else {
      presetGrid.classList.remove("hidden");
      freeGroup?.classList.remove("hidden");
      const presets = Array.isArray(execStatusCache.presets) ? execStatusCache.presets : [];
      presets.forEach(p => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = `btn-preset${p.id === "reboot" ? " danger" : ""}`;
        btn.textContent = p.label;
        btn.title = p.desc || "";
        btn.addEventListener("click", () => runPresetRemoteCommand(p.id, p.label));
        presetGrid.appendChild(btn);
      });
    }
  }

  document.getElementById("remoteExecModal")?.classList.remove("hidden");
}

function closeRemoteExecModal() {
  document.getElementById("remoteExecModal")?.classList.add("hidden");
}

async function submitRemoteExecUnlock() {
  const pinInput = document.getElementById("execPinInput");
  const totpInput = document.getElementById("execTotpInput");
  const errEl = document.getElementById("execUnlockError");
  const btn = document.getElementById("btnUnlockExec");

  const execPin = (pinInput?.value || "").trim();
  const totp = (totpInput?.value || "").trim();
  if (!execPin || !totp) {
    if (errEl) {
      errEl.textContent = "Lütfen Uçbirim Şifresini ve 4 haneli TOTP kodunu giriniz.";
      errEl.classList.remove("hidden");
    }
    return;
  }

  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/admin/exec/unlock", {
      method: "POST",
      headers: getAdminHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify({ exec_pin: execPin, totp })
    });
    const data = await res.json();
    if (res.ok && data.success && data.exec_token) {
      adminExecToken = data.exec_token;
      const ttlMs = (Number(data.expires_in) || 300) * 1000;
      adminExecExpiresAt = Date.now() + ttlMs;
      if (pinInput) pinInput.value = "";
      if (totpInput) totpInput.value = "";
      if (errEl) errEl.classList.add("hidden");
      updatePkgExecNotice();
      showToast(data.message || "Uçbirim yetkisi açıldı.", "success");
      await openRemoteExecModal(activeExecBoardId, activeExecBoardName);
    } else {
      const msg = data.detail || "Doğrulama başarısız!";
      if (errEl) {
        errEl.textContent = msg;
        errEl.classList.remove("hidden");
      }
      showToast(msg, "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function runPresetRemoteCommand(presetId, label) {
  if (presetId === "reboot" && !confirm(`🔄 '${activeExecBoardName}' tahtası yeniden başlatılsın mı?`)) {
    return;
  }
  await executeRemoteExecRequest({ board_id: activeExecBoardId, preset: presetId }, label || presetId);
}

async function runFreeRemoteCommand() {
  const input = document.getElementById("remoteExecInput");
  const cmd = (input?.value || "").trim();
  if (!cmd) {
    showToast("Lütfen bir terminal komutu yazınız.", "warning");
    return;
  }
  await executeRemoteExecRequest({ board_id: activeExecBoardId, command: cmd }, `$ ${cmd}`);
}

async function executeRemoteExecRequest(payload, titleLabel) {
  const outEl = document.getElementById("remoteExecOutput");
  if (!hasValidExecToken()) {
    await openRemoteExecModal(activeExecBoardId, activeExecBoardName);
    return;
  }
  if (outEl) outEl.textContent = `${titleLabel}\n⏳ Tahtada çalıştırılıyor...`;

  try {
    const res = await fetch("/api/board/exec", {
      method: "POST",
      headers: getAdminHeaders({
        "Content-Type": "application/json",
        "X-Exec-Token": adminExecToken
      }),
      body: JSON.stringify(payload)
    });
    const data = await res.json();
    if (res.ok && data.success) {
      let text = `${titleLabel}\n[Çıkış Kodu: ${data.exit_code} • ${data.duration_ms} ms]\n`;
      if (data.stdout) text += `\n${data.stdout}`;
      if (data.stderr) text += `\n[STDERR]\n${data.stderr}`;
      if (!data.stdout && !data.stderr) text += "\n(Çıktı boş)";
      if (outEl) outEl.textContent = text;
    } else {
      if (res.status === 401) {
        adminExecToken = "";
        adminExecExpiresAt = 0;
        updatePkgExecNotice();
        await openRemoteExecModal(activeExecBoardId, activeExecBoardName);
      }
      if (outEl) outEl.textContent = `❌ Hata: ${data.detail || "Komut çalıştırılamadı."}`;
      showToast(data.detail || "Komut çalıştırılamadı!", "error");
    }
  } catch (err) {
    if (outEl) outEl.textContent = `❌ Bağlantı hatası: ${err}`;
    showToast("Sunucu hatası: " + err, "error");
  }
}

async function submitPardusPackages(operation) {
  if (!getAdminTokenValue()) {
    logoutAdminPanel(true);
    return;
  }
  if (!hasValidExecToken()) {
    showToast("Program kurma/kaldırma için önce 2FA Uçbirim Yetkisini açınız.", "warning");
    openRemoteExecUnlockOnly();
    return;
  }
  const target = document.getElementById("adminPkgTarget")?.value || "all";
  const pkgs = (document.getElementById("adminPkgInput")?.value || "").trim();
  if (!pkgs) {
    showToast("Lütfen en az bir paket adı yazınız (Örn: vlc gimp).", "warning");
    return;
  }

  const opLabel = operation === "remove" ? "KALDIRILACAK" : "KURULACAK";
  const targetLabel = target === "all" ? "TÜM TAHTALARA" : "Seçili tahtaya";
  if (!confirm(`📦 '${pkgs}' paketleri ${targetLabel} ${opLabel}.\n\nOnaylıyor musunuz?`)) return;

  const url = target === "all" ? "/api/bulk/pardus-packages" : "/api/board/pardus-packages";
  const body = target === "all"
    ? { operation, packages: pkgs }
    : { board_id: target, operation, packages: pkgs };

  try {
    const res = await fetch(url, {
      method: "POST",
      headers: getAdminHeaders({
        "Content-Type": "application/json",
        "X-Exec-Token": adminExecToken
      }),
      body: JSON.stringify(body)
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(data.message, "success");
      fetchOnlineBoards();
    } else {
      if (res.status === 401 && !getAdminTokenValue()) logoutAdminPanel(true);
      if (res.status === 401) {
        adminExecToken = "";
        adminExecExpiresAt = 0;
        updatePkgExecNotice();
      }
      showToast(data.detail || "Paket işlemi başlatılamadı!", "error");
    }
  } catch (err) {
    showToast("Sunucu hatası: " + err, "error");
  }
}
