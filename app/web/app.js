const dropzone = document.getElementById("dropzone");
const fileInput = document.getElementById("fileInput");
const timeline = document.getElementById("timeline");
const themeToggle = document.getElementById("themeToggle");
const progressBar = document.getElementById("progressBar");
const exportPdfBtn = document.getElementById("exportPdfBtn");
const exportStatus = document.getElementById("exportStatus");
const processOrb = document.getElementById("processOrb");
const totalSavingsEl = document.getElementById("totalSavings");
const savingsBreakdownEl = document.getElementById("savingsBreakdown");
const duplicatesEl = document.getElementById("duplicatesList");
const complianceEl = document.getElementById("complianceList");
const legalEl = document.getElementById("legalList");
const letterEl = document.getElementById("letter");
const dummyButtons = document.getElementById("dummyButtons");

let latestResult = null;
let latestFileName = null;

const money = (value) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  }).format(Number(value || 0));

function renderList(node, items) {
  node.innerHTML = "";
  if (!items || !items.length) {
    node.classList.add("empty");
    const li = document.createElement("li");
    li.textContent = "No major issues found in this category.";
    node.appendChild(li);
    return;
  }
  node.classList.remove("empty");
  for (const text of items) {
    const li = document.createElement("li");
    li.textContent = text;
    node.appendChild(li);
  }
}

function resetOutput() {
  totalSavingsEl.textContent = money(0);
  savingsBreakdownEl.innerHTML = "";
  duplicatesEl.innerHTML = "";
  complianceEl.innerHTML = "";
  legalEl.innerHTML = "";
  letterEl.textContent = "";
  timeline.innerHTML = "";
  progressBar.style.width = "0%";
  processOrb.classList.remove("converged");
  latestResult = null;
  exportPdfBtn.disabled = true;
  exportStatus.textContent = "Run an analysis to enable export.";
}

function pushLog(message, cls = "") {
  const item = document.createElement("li");
  item.textContent = `${new Date().toLocaleTimeString()}  ${message}`;
  if (cls) item.classList.add(cls);
  timeline.prepend(item);
}

function renderSavings(savings) {
  totalSavingsEl.textContent = money(savings.total_potential_savings);
  renderList(savingsBreakdownEl, [
    `Duplicate charges: ${money(savings.duplicate_savings)}`,
    `Potential legal disputes: ${money(savings.legal_savings)}`,
    `Compliance-related disputed fees: ${money(savings.compliance_savings)}`,
    savings.note || "Potential savings estimate shown above.",
  ]);
}

function renderSummary(result) {
  const duplicateItems = (result.duplicate_audit?.duplicates || []).map((item) => {
    const lines = (item.line_nos || []).join(", ");
    return `${item.type.replaceAll("_", " ")} on line(s) ${lines}. ${item.explanation}`;
  });
  renderList(duplicatesEl, duplicateItems);

  const complianceItems = (result.compliance_review?.flags || []).map((item) => {
    const lines = (item.line_nos || []).join(", ");
    return `${item.category.replaceAll("_", " ")} on line(s) ${lines}. ${item.recommendation}`;
  });
  renderList(complianceEl, complianceItems);

  const legalItems = (result.legal_review?.violations || []).map((item) => {
    const lines = (item.line_nos || []).join(", ");
    const basis = (item.legal_basis || []).join("; ");
    return `${item.category.replaceAll("_", " ")} on line(s) ${lines}. ${item.explanation} Legal basis: ${basis}`;
  });
  renderList(legalEl, legalItems);

  renderSavings(result.savings_estimate || {});
  letterEl.textContent = (result.dispute_letter || {}).body || "";
  latestResult = result;
  exportPdfBtn.disabled = false;
  exportStatus.textContent = "Report package ready for PDF export.";
}

async function analyzeFile(file) {
  resetOutput();
  pushLog(`Accepted file "${file.name}". Uploading and streaming analyzer stages.`);
  latestFileName = file.name;
  progressBar.style.width = "10%";
  exportStatus.textContent = "Analyzing file and building report package...";

  const form = new FormData();
  form.append("file", file);

  const response = await fetch("/api/analyze", {
    method: "POST",
    body: form,
  });

  if (!response.ok || !response.body) {
    pushLog(`Request failed (${response.status}).`, "error");
    progressBar.style.width = "0%";
    exportStatus.textContent = "Analysis failed.";
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";

    for (const line of lines) {
      if (!line.trim()) continue;
      const evt = JSON.parse(line);
      if (evt.type === "error") {
        pushLog(evt.message, "error");
        exportStatus.textContent = "Analysis failed.";
        continue;
      }
      if (evt.type === "status" || evt.type === "thinking") {
        pushLog(evt.message);
        if (evt.stage === "parse") progressBar.style.width = "30%";
        if (evt.stage === "duplicates") progressBar.style.width = "48%";
        if (evt.stage === "compliance") progressBar.style.width = "66%";
        if (evt.stage === "legal") progressBar.style.width = "84%";
        continue;
      }
      if (evt.type === "result") {
        const result = evt.result || {};
        pushLog("Completed. Rendering final findings and dispute draft.");
        renderSummary(result);
        progressBar.style.width = "100%";
        processOrb.classList.add("converged");
      }
    }
  }
}

dropzone.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", (e) => {
  const file = e.target.files?.[0];
  if (file) analyzeFile(file);
});

dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("dragover");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  const file = e.dataTransfer?.files?.[0];
  if (file) analyzeFile(file);
});

async function loadDummyButtons() {
  const resp = await fetch("/api/dummy-bills");
  if (!resp.ok) return;
  const data = await resp.json();
  const files = data.files || [];
  for (const name of files) {
    const btn = document.createElement("button");
    btn.className = "dummy-btn";
    btn.textContent = name;
    btn.addEventListener("click", async () => {
      const detail = await fetch(`/api/dummy-bills/${encodeURIComponent(name)}`);
      if (!detail.ok) return;
      const payload = await detail.json();
      const file = new File([payload.text], payload.name, { type: "text/plain" });
      analyzeFile(file);
    });
    dummyButtons.appendChild(btn);
  }
}

loadDummyButtons();

function applyTheme(mode) {
  document.body.classList.toggle("dark", mode === "dark");
  themeToggle.textContent = mode === "dark" ? "Light Mode" : "Dark Mode";
  localStorage.setItem("hb_theme", mode);
}

themeToggle.addEventListener("click", () => {
  const next = document.body.classList.contains("dark") ? "light" : "dark";
  applyTheme(next);
});

const savedTheme = localStorage.getItem("hb_theme") || "light";
applyTheme(savedTheme);

exportPdfBtn.addEventListener("click", async () => {
  if (!latestResult || !latestFileName) return;
  exportStatus.textContent = "Generating PDF report...";
  try {
    const resp = await fetch("/api/report-pdf", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        file_name: latestFileName,
        result: latestResult,
      }),
    });
    if (!resp.ok) {
      exportStatus.textContent = "Failed to export report.";
      return;
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `audit-report-${latestFileName.replace(/\.[^.]+$/, "")}.pdf`;
    anchor.click();
    URL.revokeObjectURL(url);
    exportStatus.textContent = "PDF exported.";
  } catch {
    exportStatus.textContent = "Failed to export report.";
  }
});
