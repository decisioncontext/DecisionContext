const formEl = document.getElementById("connect-form");
const urlInput = document.getElementById("server-url");
const nameInput = document.getElementById("server-name");
const testBtn = document.getElementById("test-btn");
const connectBtn = document.getElementById("connect-btn");
const quickLocalBtn = document.getElementById("quick-local-btn");
const serversListEl = document.getElementById("servers-list");
const serverCountEl = document.getElementById("server-count");
const versionBadgeEl = document.getElementById("version-badge");
const bannerEl = document.getElementById("status-banner");
const statusMsgEl = document.getElementById("status-message");
const certDetailsEl = document.getElementById("cert-details");
const certActionsEl = document.getElementById("cert-actions");
const certHostEl = document.getElementById("cert-host");
const certSubjectEl = document.getElementById("cert-subject");
const certIssuerEl = document.getElementById("cert-issuer");
const certFpEl = document.getElementById("cert-fp");
const trustCertBtn = document.getElementById("trust-cert-btn");
const prefTrayEl = document.getElementById("pref-tray");
const prefLoginEl = document.getElementById("pref-login");
const trustedCertsLabelEl = document.getElementById("trusted-certs-label");
const clearCertsBtn = document.getElementById("clear-certs-btn");

let pendingCertPayload = null;
let busy = false;

function setBusy(nextBusy) {
  busy = nextBusy;
  testBtn.disabled = nextBusy;
  connectBtn.disabled = nextBusy;
  trustCertBtn.disabled = nextBusy;
}

function hideBanner() {
  bannerEl.classList.add("hidden");
  bannerEl.classList.remove("ok", "warn");
  certDetailsEl.classList.add("hidden");
  certActionsEl.classList.add("hidden");
  pendingCertPayload = null;
}

function showBanner(kind, message, certInfo, targetUrl, targetName) {
  bannerEl.classList.remove("hidden", "ok", "warn");
  if (kind === "ok") bannerEl.classList.add("ok");
  if (kind === "warn") bannerEl.classList.add("warn");
  statusMsgEl.textContent = message;

  if (certInfo) {
    certHostEl.textContent = certInfo.hostPort || "";
    certSubjectEl.textContent = certInfo.subjectName || "";
    certIssuerEl.textContent = certInfo.issuerName || "";
    certFpEl.textContent = certInfo.fingerprint || "";
    certDetailsEl.classList.remove("hidden");
    certActionsEl.classList.remove("hidden");
    pendingCertPayload = {
      url: targetUrl,
      name: targetName || undefined,
      hostPort: certInfo.hostPort,
      fingerprint: certInfo.fingerprint,
      subjectName: certInfo.subjectName,
      issuerName: certInfo.issuerName,
    };
  } else {
    certDetailsEl.classList.add("hidden");
    certActionsEl.classList.add("hidden");
    pendingCertPayload = null;
  }
}

function renderServers(servers, activeServerId) {
  serverCountEl.textContent = `${servers.length} saved`;
  serversListEl.textContent = "";

  if (!servers.length) {
    const empty = document.createElement("p");
    empty.className = "empty-note";
    empty.textContent = "No saved servers yet. Enter a URL above to connect.";
    serversListEl.appendChild(empty);
    return;
  }

  for (const srv of servers) {
    const row = document.createElement("div");
    row.className = "server-item";

    const meta = document.createElement("div");
    meta.className = "server-meta";

    const title = document.createElement("span");
    title.className = "server-title";
    title.textContent =
      srv.id === activeServerId ? `${srv.name} (Active)` : srv.name;

    const url = document.createElement("span");
    url.className = "server-url";
    url.textContent = srv.url;

    meta.appendChild(title);
    meta.appendChild(url);

    const btns = document.createElement("div");
    btns.className = "server-btns";

    const useBtn = document.createElement("button");
    useBtn.type = "button";
    useBtn.className = "btn btn-primary btn-xs";
    useBtn.textContent = "Connect";
    useBtn.addEventListener("click", () => {
      urlInput.value = srv.url;
      nameInput.value = srv.name;
      void handleConnect(srv.url, srv.name);
    });

    const delBtn = document.createElement("button");
    delBtn.type = "button";
    delBtn.className = "btn btn-secondary btn-xs";
    delBtn.textContent = "Remove";
    delBtn.addEventListener("click", async () => {
      await window.launcherApi.removeServer(srv.id);
      await loadState();
    });

    btns.appendChild(useBtn);
    btns.appendChild(delBtn);

    row.appendChild(meta);
    row.appendChild(btns);
    serversListEl.appendChild(row);
  }
}

async function loadState() {
  const state = await window.launcherApi.getState();
  if (!state) return;

  versionBadgeEl.textContent = `v${state.version}`;
  prefTrayEl.checked = Boolean(state.preferences?.minimizeToTray);
  prefLoginEl.checked = Boolean(state.preferences?.launchOnLogin);

  const certCount = Number(state.trustedCertCount || 0);
  trustedCertsLabelEl.textContent =
    certCount === 1
      ? "1 trusted LAN certificate"
      : `${certCount} trusted LAN certificates`;
  clearCertsBtn.classList.toggle("hidden", certCount === 0);

  renderServers(state.servers || [], state.activeServerId);

  if (!urlInput.value && state.servers?.length) {
    urlInput.value = state.servers[0].url;
    nameInput.value = state.servers[0].name;
  }

  if (state.lastError) {
    showBanner("error", state.lastError);
  }
}

async function handleTest() {
  const rawUrl = urlInput.value.trim();
  if (!rawUrl || busy) return;
  hideBanner();
  setBusy(true);
  try {
    const res = await window.launcherApi.testServer(rawUrl);
    if (res.ok) {
      urlInput.value = res.url || rawUrl;
      showBanner("ok", `Reachable: ${res.url} (HTTP ${res.statusCode})`);
    } else if (res.needsCertTrust && res.certInfo) {
      showBanner(
        "warn",
        "This server uses a self-signed or LAN TLS certificate. Verify the fingerprint below before trusting it.",
        res.certInfo,
        res.url || rawUrl,
        nameInput.value.trim()
      );
    } else {
      showBanner("error", res.error || "Unable to reach server.");
    }
  } finally {
    setBusy(false);
  }
}

async function handleConnect(overrideUrl, overrideName) {
  const rawUrl = (overrideUrl ?? urlInput.value).trim();
  const label = (overrideName ?? nameInput.value).trim();
  if (!rawUrl || busy) return;

  hideBanner();
  setBusy(true);
  try {
    const res = await window.launcherApi.connectServer(rawUrl, label || undefined);
    if (!res.ok) {
      if (res.needsCertTrust && res.certInfo) {
        showBanner(
          "warn",
          "This server uses a self-signed or LAN TLS certificate. Verify the fingerprint below before trusting it.",
          res.certInfo,
          rawUrl,
          label
        );
      } else {
        showBanner("error", res.error || "Failed to connect.");
      }
    }
  } finally {
    setBusy(false);
  }
}

formEl.addEventListener("submit", (e) => {
  e.preventDefault();
  void handleConnect();
});

testBtn.addEventListener("click", () => {
  void handleTest();
});

quickLocalBtn.addEventListener("click", () => {
  urlInput.value = "http://127.0.0.1:3001";
  if (!nameInput.value.trim()) {
    nameInput.value = "Local Dev";
  }
  hideBanner();
});

trustCertBtn.addEventListener("click", async () => {
  if (!pendingCertPayload || busy) return;
  setBusy(true);
  try {
    const res = await window.launcherApi.trustCertAndConnect(pendingCertPayload);
    if (!res.ok) {
      showBanner("error", res.error || "Failed to connect after trusting certificate.");
    }
  } finally {
    setBusy(false);
  }
});

prefTrayEl.addEventListener("change", () => {
  void window.launcherApi.updatePreferences({
    minimizeToTray: prefTrayEl.checked,
  });
});

prefLoginEl.addEventListener("change", () => {
  void window.launcherApi.updatePreferences({
    launchOnLogin: prefLoginEl.checked,
  });
});

clearCertsBtn.addEventListener("click", async () => {
  await window.launcherApi.clearTrustedCerts();
  await loadState();
});

void loadState();
