const gridEl = document.getElementById("sources-grid");
const tabScreenBtn = document.getElementById("tab-screen");
const tabWindowBtn = document.getElementById("tab-window");
const audioRowEl = document.getElementById("audio-row");
const shareAudioEl = document.getElementById("share-audio");
const cancelBtn = document.getElementById("cancel-btn");
const shareBtn = document.getElementById("share-btn");

let allSources = [];
let activeTab = "screen";
let selectedId = null;

function render() {
  tabScreenBtn.classList.toggle("active", activeTab === "screen");
  tabWindowBtn.classList.toggle("active", activeTab === "window");

  const filtered = allSources.filter((s) => s.type === activeTab);
  gridEl.textContent = "";

  if (!filtered.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent =
      activeTab === "screen" ? "No screens available." : "No open windows available.";
    gridEl.appendChild(empty);
    shareBtn.disabled = true;
    return;
  }

  if (!filtered.some((s) => s.id === selectedId)) {
    selectedId = filtered[0].id;
  }
  shareBtn.disabled = !selectedId;

  for (const src of filtered) {
    const card = document.createElement("button");
    card.type = "button";
    card.className = `source-card${src.id === selectedId ? " selected" : ""}`;

    const thumbWrap = document.createElement("div");
    thumbWrap.className = "thumb-wrap";
    const img = document.createElement("img");
    img.className = "thumb-img";
    img.src = src.thumbnailDataUrl;
    img.alt = src.name;
    thumbWrap.appendChild(img);

    const label = document.createElement("div");
    label.className = "source-label";
    if (src.appIconDataUrl) {
      const icon = document.createElement("img");
      icon.className = "app-icon";
      icon.src = src.appIconDataUrl;
      icon.alt = "";
      label.appendChild(icon);
    }
    const name = document.createElement("span");
    name.className = "source-name";
    name.textContent = src.name;
    label.appendChild(name);

    card.appendChild(thumbWrap);
    card.appendChild(label);

    card.addEventListener("click", () => {
      selectedId = src.id;
      render();
    });

    card.addEventListener("dblclick", () => {
      selectedId = src.id;
      void confirmShare();
    });

    gridEl.appendChild(card);
  }
}

async function confirmShare() {
  if (!selectedId) return;
  await window.pickerApi.selectSource(selectedId, shareAudioEl.checked);
}

tabScreenBtn.addEventListener("click", () => {
  activeTab = "screen";
  render();
});

tabWindowBtn.addEventListener("click", () => {
  activeTab = "window";
  render();
});

shareBtn.addEventListener("click", () => {
  void confirmShare();
});

cancelBtn.addEventListener("click", () => {
  void window.pickerApi.cancel();
});

window.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    void window.pickerApi.cancel();
  }
});

async function init() {
  const payload = await window.pickerApi.getSources();
  allSources = payload?.sources || [];
  if (payload?.supportsLoopbackAudio) {
    audioRowEl.classList.remove("hidden");
  }
  const hasScreen = allSources.some((s) => s.type === "screen");
  activeTab = hasScreen ? "screen" : "window";
  render();
}

void init();
