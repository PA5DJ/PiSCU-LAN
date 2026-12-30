// The FT8 / FT4 window (a trial), receiving only. The Pi decodes; here is only the list.
// Uses app.js: $, rcEl, rcSend, rig, showError.

// Dial frequencies in kHz, USB.
const DIGI_DIALS = {
  FT8: { "160m": 1840, "80m": 3573, "60m": 5357, "40m": 7074, "30m": 10136, "20m": 14074, "17m": 18100, "15m": 21074, "12m": 24915, "10m": 28074, "6m": 50313 },
  FT4: { "80m": 3575, "40m": 7047.5, "30m": 10140, "20m": 14080, "17m": 18104, "15m": 21140, "12m": 24919, "10m": 28180, "6m": 50318 },
};
const DIGI_SLOT = { FT8: 15, FT4: 7.5 };
const DIGI_ROWS = 300;
let digi = null; // { ws, mode, problem, clock, sound, skew, last }
let digiTimer = 0;

const digiTime = (at) => new Date(at * 1000).toISOString().slice(11, 19);
const digiCall = () => $("digi-call").value.trim().toUpperCase();

function digiOpen() {
  digiClose();
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws/digi`);
  digi = { ws, mode: "", problem: "", clock: true, sound: true, skew: 0, last: "" };
  ws.onmessage = (event) => {
    const m = JSON.parse(event.data);
    if (m.type === "state") {
      if (m.mode !== digi.mode) digi.last = "";
      Object.assign(digi, m, { skew: m.now - Date.now() / 1000 });
      digiShow();
    } else if (m.type === "messages") {
      $("digi-rows").replaceChildren();
      for (const one of m.messages) digiAdd(one);
    } else if (m.type === "message") digiAdd(m);
    else if (m.type === "slot") {
      digi.last = `${digiTime(m.at)}: ` + (m.skipped ? "the Pi was too busy, not everything was decoded" : `${m.found} decoded in ${m.took} s`);
      digiShow();
    } else if (m.type === "error") showError(new Error(m.text));
  };
  ws.onclose = () => { digi = null; digiShow(); if (!$("digi").hidden) digiTimer = setTimeout(digiOpen, 3000); };
  digiTick();
}

function digiClose() {
  clearTimeout(digiTimer);
  if (!digi) return;
  digi.ws.onclose = digi.ws.onmessage = null;
  digi.ws.close();
  digi = null;
}

// The part of the slot that has passed, on the Pi's clock.
function digiTick() {
  if (!digi || $("digi").hidden) return;
  const slot = DIGI_SLOT[digi.mode];
  $("digi-slot").style.width = slot ? `${((Date.now() / 1000 + digi.skew) % slot) / slot * 100}%` : "0%";
  setTimeout(digiTick, 200);
}

function digiMark(row) {
  const words = row.dataset.text.split(" "), call = digiCall();
  row.classList.toggle("cq", words[0] === "CQ");
  row.classList.toggle("me", Boolean(call) && words.some((w) => w.replace(/[<>]/g, "") === call));
}

function digiAdd(m) {
  const list = $("digi-list"), rows = $("digi-rows");
  const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
  const row = document.createElement("tr");
  for (const text of [digiTime(m.at), m.snr > 0 ? `+${m.snr}` : m.snr, m.dt.toFixed(1), m.hz, m.text]) {
    const cell = document.createElement("td");
    cell.textContent = text;
    row.append(cell);
  }
  row.dataset.text = m.text;
  row.dataset.at = m.at;
  row.classList.toggle("first", rows.lastElementChild?.dataset.at !== String(m.at));
  digiMark(row);
  rows.append(row);
  while (rows.children.length > DIGI_ROWS) rows.firstElementChild.remove();
  if (atEnd) list.scrollTop = list.scrollHeight;
}

function digiShow() {
  const status = $("digi-status"), mode = digi?.mode ?? "";
  for (const key of document.querySelectorAll("#digi [data-mode]")) {
    key.classList.toggle("on", key.dataset.mode === mode && mode !== "");
    key.disabled = !digi || Boolean(digi.problem) || (key.dataset.mode === "" && !mode);
  }
  $("rc-digi").classList.toggle("on", !$("digi").hidden);
  const warn = !digi ? "" : digi.problem ||
    (mode && !digi.sound ? "No sound from the radio." : "") ||
    (mode && !digi.clock ? "The Pi's clock has not been set over the internet: decoding needs it right within 1 to 2 seconds." : "");
  status.classList.toggle("warn", Boolean(warn));
  status.textContent = !digi ? "Connecting…" : warn || (!mode ? "Choose FT8 or FT4 to start decoding." : digi.last || `Listening for ${mode}: the first whole slot is being recorded.`);
  digiBands();
}

function digiBands() {
  const pick = $("digi-band"), mode = digi?.mode || "FT8";
  if (pick.dataset.mode !== mode) {
    pick.dataset.mode = mode;
    pick.replaceChildren(new Option("Go to…", ""),
      ...Object.entries(DIGI_DIALS[mode]).map(([band, khz]) => new Option(`${band}  ${(khz / 1000).toFixed(khz % 1 ? 4 : 3)}`, khz * 1000)));
  }
  pick.disabled = !rig?.control;
  pick.title = pick.disabled ? "Start control first" : `The ${mode} frequency, in DATA-U`;
}

// This file comes before app.js, so this waits for both.
addEventListener("DOMContentLoaded", () => {
  $("rc-digi").onclick = () => {
    const panel = $("digi");
    panel.hidden = !panel.hidden;
    $("rc-digi").setAttribute("aria-expanded", !panel.hidden);
    if (panel.hidden) digiClose(); else digiOpen();
    digiShow();
  };
  for (const key of document.querySelectorAll("#digi [data-mode]"))
    key.onclick = () => { showError(null); digi?.ws.send(JSON.stringify({ mode: key.dataset.mode })); };
  $("digi-band").onchange = () => {
    const hz = Number($("digi-band").value);
    $("digi-band").value = "";
    if (!hz || !rig?.control) return;
    rcSend({ set: "mode", value: "DATA-U", rx: 0 });
    rcTune(hz, undefined, 0);
  };
  $("digi-call").value = localStorage.getItem("piscu-call") ?? "";
  $("digi-call").oninput = () => {
    try { localStorage.setItem("piscu-call", digiCall()); } catch { /* only for this page */ }
    for (const row of $("digi-rows").children) digiMark(row);
  };
  $("digi-cq").onchange = () => $("digi-list").classList.toggle("cq-only", $("digi-cq").checked);
  $("digi-clear").onclick = () => $("digi-rows").replaceChildren();
});

// app.js calls this when the radio panel has connected.
function digiPage(supported) {
  $("rc-digi").hidden = !supported;
  if (!supported) $("digi").hidden = true;
  else if (!$("digi").hidden && !digi) digiOpen();
}
