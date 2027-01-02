// The FT8 / FT4 page (a trial). The Pi decodes, keeps the QSO going and transmits; this page shows it and
// passes on what the operator chooses. Its socket stays open on the other radio pages, so a QSO goes on there.
// Uses app.js: $, rcEl, rcSend, rcTune, rcHz, rcBar, rcSetBar, rcWarn, rcInput, rv, rig, showError; and logbook.js.

// Dial frequencies in kHz, USB.
const DIGI_DIALS = {
  FT8: { "160m": 1840, "80m": 3573, "60m": 5357, "40m": 7074, "30m": 10136, "20m": 14074, "17m": 18100, "15m": 21074, "12m": 24915, "10m": 28074, "6m": 50313, "4m": 70154 },
  FT4: { "80m": 3575, "40m": 7047.5, "30m": 10140, "20m": 14080, "17m": 18104, "15m": 21140, "12m": 24919, "10m": 28180, "6m": 50318 },
};
const DIGI_SLOT = { FT8: 15, FT4: 7.5 };
const DIGI_WIDE = { FT8: 50, FT4: 83 }; // Hz of one signal
const DIGI_ROWS = 300;
const DIGI_TOP = 3000; // Hz shown in the waterfall
const DIGI_BIN = 16000 / 4096; // Hz per level of a row
const DIGI_MEAN = 6; // rows in the mean that is drawn: 0.75 s
const DIGI_NEAR = 10; // Hz: this close to the RX marker counts as on it
let digi = null; // { ws, last, floor, shown and the Pi's state }
let digiTimer = 0;
let digiShown = false; // this page is in front: the waterfall runs
let digiClick = "rx";
let digiSlotSeen = 0;

const digiTime = (at) => new Date(at * 1000).toISOString().slice(11, 19);
const digiCall = () => digi?.station?.call ?? "";
const digiNow = () => Date.now() / 1000 + (digi?.skew ?? 0);

function digiSend(request) {
  if (digi?.ws.readyState === WebSocket.OPEN) digi.ws.send(JSON.stringify(request));
}
const digiLevel = (db) => { $("digi-level-out").textContent = `${db < 0 ? "−" : ""}${Math.abs(db).toFixed(1)} dB`; };

function digiSet(values) {
  showError(null);
  digiSend({ set: values });
}

function digiOpen(shown) {
  if (shown && !digiShown) for (const id of ["digi-list", "digi-mine"]) $(id).scrollTop = $(id).scrollHeight; // the newest
  digiShown = shown;
  if (digi) {
    digiSend({ waterfall: shown ? 1 : 0 });
    digiTick();
    return digiShow();
  }
  clearTimeout(digiTimer);
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws/digi`);
  ws.binaryType = "arraybuffer";
  digi = { ws, mode: "", problem: "", clock: true, sound: true, skew: 0, last: "", floor: 0, messages: {}, messages_: [] };
  ws.onopen = () => digiSend({ waterfall: digiShown ? 1 : 0 });
  ws.onmessage = (event) => {
    if (event.data instanceof ArrayBuffer) return digiRow(new Uint8Array(event.data));
    const m = JSON.parse(event.data);
    if (m.type === "beat") { digiSend({ alive: 1 }); digiLeft(m.left); } // without this the Pi stops transmitting
    else if (m.type === "state") {
      if (m.mode !== digi.mode) digi.last = "";
      Object.assign(digi, m, { skew: m.now - Date.now() / 1000 });
      digiShow();
    } else if (m.type === "messages") {
      $("digi-rows").replaceChildren();
      digi.messages_ = m.messages;
      for (const one of m.messages) digiAdd(one);
      digiMine();
    } else if (m.type === "message") {
      digi.messages_.push(m);
      digi.messages_.splice(0, digi.messages_.length - DIGI_ROWS);
      digiAdd(m);
      if (digiIsMine(m)) digiPut($("digi-mine-rows"), $("digi-mine"), m);
    } else if (m.type === "slot") {
      digi.last = `${digiTime(m.at)}: ` + (m.skipped ? "the Pi was too busy, not everything was decoded" :
        m.more ? `${m.found} decoded, looking for weaker ones…` :
        `${m.found} decoded, ${m.early} of them before the next slot began`);
      digiShow();
    } else if (m.type === "logged") logChanged(m.callsign);
    else if (m.type === "error") showError(new Error(m.text));
  };
  ws.onclose = () => {
    digi = null;
    digiShow();
    if (rigShown()) digiTimer = setTimeout(() => digiOpen(digiShown), 3000);
  };
  digiTick();
}

function digiClose() {
  clearTimeout(digiTimer);
  logAsk(null);
  if (!digi) return;
  digi.ws.onclose = digi.ws.onmessage = digi.ws.onopen = null;
  digi.ws.close();
  digi = null;
}

// The clock and the part of the slot that has passed, on the Pi's clock.
let digiTicking = 0;
function digiTick() {
  clearTimeout(digiTicking);
  if (!digi || !digiShown) return;
  const slot = DIGI_SLOT[digi.mode], now = digiNow();
  $("digi-slot").style.width = slot ? `${(now % slot) / slot * 100}%` : "0%";
  $("digi-clock").textContent = `${digiTime(now)} UTC`;
  digiTicking = setTimeout(digiTick, 200);
}

// ------------------------------------------------------------- the waterfall

// It lies above everything with the newest row at the top, or on a desktop it stands at the left or the right, with the newest at the left: then the
// frequency goes from top to bottom. All is drawn as if it lies; standing, x and y are swapped.
const FALL_WIDE = matchMedia("(min-width: 1181px)"); // as in the CSS
const FALL_DEEP = 640, FALL_LONG = 1152, FALL_LOW = 80; // px: what there is to see, the frequencies, and the least that is shown
let fallTall = false;
const fallKept = (name, value) => {
  try {
    if (value === undefined) return localStorage.getItem(name);
    if (value === null) localStorage.removeItem(name); else localStorage.setItem(name, value);
  } catch { /* not kept */ }
  return null;
};

// The bar beside it: drag it, or use the arrow keys; twice on it is the standard size. Kept in this browser, for each way apart.
const fallSizes = () => (fallTall ? ["--fall-wide", "digi-fall-wide"] : ["--fall", "digi-fall"]);
const fallSeen = () => $("digi-fall")[fallTall ? "offsetWidth" : "offsetHeight"] - (fallTall ? 50 : 36); // without the scale
function fallSet(size, keep = true) {
  const [css, kept] = fallSizes(), px = size ? Math.round(Math.min(FALL_DEEP, Math.max(FALL_LOW, size))) : null;
  if (px) $("digi-fall").style.setProperty(css, `${px}px`); else $("digi-fall").style.removeProperty(css);
  $("digi-grip").setAttribute("aria-valuenow", px ?? fallSeen());
  if (keep) fallKept(kept, px);
}

const FALL_SIDES = ["", "L", "R"]; // lying, and standing at the left or the right: the key goes from one to the next
const fallSide = () => { const kept = fallKept("digi-tall"); return FALL_SIDES.includes(kept) ? kept : ""; };
function fallWay() {
  const side = fallSide(), tall = FALL_WIDE.matches && side !== "", key = $("digi-tall"), canvas = $("digi-water");
  key.classList.toggle("on", side !== "");
  key.textContent = `VERTICAL ${side}`.trim();
  key.setAttribute("aria-label", `Waterfall: ${{ L: "upright at the left", R: "upright at the right" }[side] ?? "horizontal"}`);
  if (tall !== fallTall) {
    fallTall = tall;
    const old = Object.assign(document.createElement("canvas"), { width: canvas.width, height: canvas.height });
    old.getContext("2d").drawImage(canvas, 0, 0);
    [canvas.width, canvas.height] = tall ? [FALL_DEEP, FALL_LONG] : [FALL_LONG, FALL_DEEP];
    const c = canvas.getContext("2d", { alpha: false });
    c.setTransform(0, 1, 1, 0, 0, 0);
    c.drawImage(old, 0, 0);
    c.resetTransform();
  }
  $("digi").classList.toggle("tall", tall);
  $("digi").classList.toggle("right", tall && side === "R");
  $("digi-grip").setAttribute("aria-orientation", tall ? "vertical" : "horizontal");
  fallSet(Number(fallKept(fallSizes()[1])), false);
  digiScale();
  fallMarks();
}

addEventListener("DOMContentLoaded", () => {
  const grip = $("digi-grip"), way = () => (fallTall && fallSide() === "R" ? -1 : 1); // at the right it grows to the left
  const at = (event) => (fallTall ? event.pageX * way() : event.pageY);
  let from = null; // { at, size }: where the drag began
  grip.onpointerdown = (event) => {
    if (event.button) return;
    from = { at: at(event), size: fallSeen() };
    grip.setPointerCapture(event.pointerId);
  };
  grip.onpointermove = (event) => { if (from) fallSet(Math.max(1, from.size + at(event) - from.at), false); };
  grip.onpointerup = grip.onpointercancel = () => { if (from) fallSet(fallSeen()); from = null; };
  grip.ondblclick = () => fallSet(null);
  grip.onkeydown = (event) => {
    const step = { ArrowDown: 20, ArrowUp: -20, ArrowRight: 20 * way(), ArrowLeft: -20 * way() }[event.key];
    if (!step) return;
    event.preventDefault();
    fallSet(fallSeen() + step);
  };
  $("digi-tall").onclick = () => { fallKept("digi-tall", FALL_SIDES[(FALL_SIDES.indexOf(fallSide()) + 1) % FALL_SIDES.length]); fallWay(); };
  FALL_WIDE.addEventListener("change", fallWay);
  const names = $("digi-names"), show = () => $("digi-fall").classList.toggle("named", names.checked);
  names.checked = fallKept("digi-names") === "1";
  names.onchange = () => { fallKept("digi-names", names.checked ? "1" : ""); show(); };
  show();
  fallWay();
  new ResizeObserver(digiScale).observe($("digi-fall")); // the scale is as long as the window lets it
});

// The times and the callsigns lie over the waterfall, in an element that moves along with the rows.
let fallRows = 0; // since this page was opened
const fallSlots = new Map(); // "FT8 number of the slot": at which row it began
const fallNames = new Map(); // the callsigns shown: one element each
function fallMarks() {
  $("digi-marks").style.transform = fallTall ? `translateX(${fallRows}px)` : `translateY(${fallRows}px)`;
}
// ``row``: where it ends; ``hz``: null for a time, which stands at the edge.
function fallMark(className, text, row, hz = null) {
  const mark = rcEl("span", { className, textContent: text });
  mark.row = row;
  mark.style.setProperty("--row", `${row}px`);
  if (hz !== null) mark.style.setProperty("--hz", `${hz / DIGI_TOP * 100}%`);
  $("digi-marks").append(mark);
  return mark;
}
function fallSlot(mode, number, at) {
  fallSlots.set(`${mode} ${number}`, fallRows);
  fallMark("time", digiTime(at), fallRows);
  for (const mark of [...$("digi-marks").children]) if (fallRows - mark.row > FALL_DEEP + 200) mark.remove();
  for (const [key, row] of fallSlots) if (fallRows - row > FALL_DEEP) fallSlots.delete(key);
  for (const [key, mark] of fallNames) if (!mark.isConnected) fallNames.delete(key);
}

// Who sends this message; "" when it does not say so.
const digiIsCall = (word) => /^(?=.*[A-Z])(?=.*\d)[A-Z0-9/]{3,}$/.test(word) && !/^(RR73|[A-R]{2}\d\d|R?\d+)$/.test(word);
function digiFrom(text) {
  const words = text.split(" "), bare = words.map((word) => word.replace(/[<>]/g, ""));
  if (words[0] === "CQ") return bare.slice(1).find(digiIsCall) ?? "";
  if (text.includes(";")) return bare[words.findIndex((word) => /^<.*\d.*>$/.test(word))] ?? ""; // one that answers two stations at once
  return digiIsCall(bare[1] ?? "") ? bare[1] : "";
}
function fallName(m, row) {
  const began = fallSlots.get(`${m.mode} ${Math.round(m.at / DIGI_SLOT[m.mode])}`), call = m.tx ? "" : digiFrom(m.text), key = `${m.at} ${m.hz} ${call}`;
  if (!call || began === undefined || fallNames.has(key)) return;
  const mark = fallMark("who", call, began + 3, m.hz + DIGI_WIDE[m.mode] / 2);
  mark.style.background = row.style.background;
  mark.style.color = row.style.color;
  fallNames.set(key, mark);
}


const digiContrast = () => Number($("digi-contrast").value);

const DIGI_POWER = Float32Array.from({ length: 256 }, (_, level) => 10 ** (level / 20));

// One row: a byte that is 1 while the Pi sends, then levels of half a dB. What is drawn is the mean power of the last
// rows: that takes the grain out of the noise and makes a band of a signal, which jumps between its tones. The noise
// is made equally dark all the time, and the brightness bends off, so that strong stations keep their edges.
function digiRow(data) {
  const canvas = $("digi-water"), c = canvas.getContext("2d", { alpha: false }), slot = DIGI_SLOT[digi.mode];
  const bins = Math.min(data.length - 1, Math.round(DIGI_TOP / DIGI_BIN)), sending = data[0] === 1;
  const levels = new Float32Array(bins), low = Math.round(200 / DIGI_BIN);
  if (sending) digi.recent = [];
  else {
    digi.recent = [...(digi.recent ?? []).slice(1 - DIGI_MEAN), data.subarray(1, 1 + bins)];
    for (const row of digi.recent) for (let i = 0; i < bins; i++) levels[i] += DIGI_POWER[row[i]];
    for (let i = 0; i < bins; i++) levels[i] = 20 * Math.log10(levels[i] / digi.recent.length);
    const middle = levels.slice(low).sort()[Math.floor((bins - low) * 0.4)];
    digi.floor = digi.floor ? digi.floor + (middle - digi.floor) * 0.1 : middle;
  }
  digi.line ??= new ImageData(bins, 1);
  const contrast = digiContrast();
  for (let i = 0; i < bins; i++) {
    const at = 16 + 239 * (1 - Math.exp(-Math.max(0, levels[i] - digi.floor) * contrast / 239));
    const [r, g, b] = sending ? [60, 12, 12] : COLOURS[Math.round(at)];
    digi.line.data.set([r, g, b, 255], i * 4);
  }
  digi.strip ??= Object.assign(document.createElement("canvas"), { width: bins, height: 1 });
  digi.strip.getContext("2d").putImageData(digi.line, 0, 0);
  if (fallTall) c.drawImage(canvas, 0, 0, FALL_DEEP - 1, FALL_LONG, 1, 0, FALL_DEEP - 1, FALL_LONG);
  else c.drawImage(canvas, 0, 0, FALL_LONG, FALL_DEEP - 1, 0, 1, FALL_LONG, FALL_DEEP - 1);
  if (fallTall) c.setTransform(0, 1, 1, 0, 0, 0);
  c.drawImage(digi.strip, 0, 0, bins, 1, 0, 0, FALL_LONG, 1);
  // A line where a slot begins, with its time.
  const now = digiNow(), number = slot ? Math.floor(now / slot) : 0;
  if (slot && number !== digiSlotSeen) {
    digiSlotSeen = number;
    c.fillStyle = "#ffffffb0";
    c.fillRect(0, 0, FALL_LONG, 1);
    fallSlot(digi.mode, number, number * slot);
  }
  c.resetTransform();
  fallRows += 1;
  fallMarks();
}

// The scale, with a bracket as wide as a signal at the RX (green) and TX (red) frequency.
function digiScale() {
  const canvas = $("digi-scale"), c = canvas.getContext("2d"), long = canvas[fallTall ? "clientHeight" : "clientWidth"] || FALL_LONG, deep = fallTall ? 48 : 34;
  const x = (hz) => hz / DIGI_TOP * long, [w, h] = fallTall ? [deep, long] : [long, deep];
  if (canvas.width !== w || canvas.height !== h) [canvas.width, canvas.height] = [w, h];
  const fill = (along, down, size, high) => (fallTall ? c.fillRect(down, along, high, size) : c.fillRect(along, down, size, high));
  c.fillStyle = "#10181b";
  c.fillRect(0, 0, w, h);
  c.fillStyle = "#cfd8dc";
  c.font = "12px system-ui, sans-serif";
  c.textAlign = fallTall ? "right" : "center";
  c.textBaseline = fallTall ? "middle" : "alphabetic";
  for (let hz = 100; hz < DIGI_TOP; hz += 100) {
    fill(x(hz), deep - (hz % 500 ? 4 : 8), 1, 8);
    if (hz % 500 === 0) c.fillText(hz, fallTall ? deep - 11 : x(hz), fallTall ? x(hz) : deep - 11);
  }
  const wide = DIGI_WIDE[digi?.mode] ?? 50;
  for (const [hz, colour, y, id] of [[digi?.rx_hz, "#35d06a", deep - 6, "digi-rx-line"], [digi?.tx_hz, "#ff5a4d", 2, "digi-tx-line"]]) {
    $(id).hidden = !hz;
    if (!hz) continue;
    c.fillStyle = colour;
    fill(x(hz), y, x(wide), 4);
    fill(x(hz) - 1, y, 3, id === "digi-tx-line" ? 12 : -10);
    fill(x(hz + wide) - 1, y, 3, id === "digi-tx-line" ? 12 : -10);
    const [at, size] = [`${hz / DIGI_TOP * 100}%`, `${wide / DIGI_TOP * 100}%`];
    Object.assign($(id).style, fallTall ? { top: at, height: size, left: "", width: "" } : { left: at, width: size, top: "", height: "" });
  }
}

// ------------------------------------------------------------- the messages

// To me, from me, or on the RX frequency.
const digiForMe = (m) => Boolean(digiCall()) && m.text.split(" ").some((w) => w.replace(/[<>]/g, "") === digiCall());
const digiIsMine = (m) => m.tx || digiForMe(m) || Math.abs(m.hz - (digi?.rx_hz ?? -99)) <= DIGI_NEAR;

// The grey row above the messages of a slot in the band activity, made when the first of them comes.
function digiCycle(rows, m) {
  let head = rows.lastElementChild;
  while (head && head.cycle?.at !== m.at) head = head.previousElementSibling;
  if (!head) {
    head = rcEl("tr", { className: "cycle" }, rcEl("td", { colSpan: 6 }));
    head.cycle = { at: m.at, heard: 0 };
    rows.append(head);
  }
  if (!m.tx) head.cycle.heard += 1;
  else head.cycle.sent = true;
  const first = Math.floor(m.at / (DIGI_SLOT[m.mode] ?? 15)) % 2 === 0;
  head.firstElementChild.textContent = [digiTime(m.at), first ? "1st slot" : "2nd slot", `${m.band ?? ""} ${m.mode}`.trim(),
    ...(head.cycle.sent ? ["transmitting"] : []), ...(head.cycle.heard ? [`${head.cycle.heard} decoded`] : [])].join("  ·  ");
  return head;
}

function digiPut(rows, list, m) {
  const atEnd = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
  const row = document.createElement("tr");
  const cells = m.tx ? [digiTime(m.at), "TX", "", m.hz, m.text, ""] :
    [digiTime(m.at), m.snr > 0 ? `+${m.snr}` : m.snr, m.dt.toFixed(1), m.hz, m.text + (m.unsure ? " ?" : ""), m.country ?? ""];
  for (const text of cells) {
    const cell = document.createElement("td");
    cell.textContent = text;
    row.append(cell);
  }
  const cq = m.text.startsWith("CQ ");
  row.classList.toggle("tx", Boolean(m.tx));
  row.classList.toggle("cq", cq && !m.tx);
  row.classList.toggle("new", cq && Boolean(m.new) && !m.tx);
  row.classList.toggle("me", !m.tx && digiForMe(m));
  row.message = m;
  digiPaint(row);
  if (rows.id === "digi-rows") {
    const head = digiCycle(rows, m);
    if (row.matches(".cq, .me, .tx")) head.classList.add("any"); // stays when only those are shown
    let after = head.nextElementSibling;
    while (after && !after.cycle) after = after.nextElementSibling;
    rows.insertBefore(row, after); // a late one goes with its own slot
  } else rows.append(row);
  while (rows.children.length > DIGI_ROWS) {
    const [top, next] = rows.children;
    (top.cycle && next && !next.cycle ? next : top).remove();
  }
  if (atEnd) list.scrollTop = list.scrollHeight;
  return row;
}

// The colours: the first kind in the operator's list that is on and that the message is of.
const DIGI_KINDS = {
  me: "My callsign", tx: "Transmitted message", cq: "CQ", dxcc: "New DXCC", dxcc_band: "New DXCC on this band", call: "New callsign",
  call_band: "New callsign on this band", grid: "New grid", grid_band: "New grid on this band", cont: "New continent", cont_band: "New continent on this band",
  cqz: "New CQ zone", cqz_band: "New CQ zone on this band", ituz: "New ITU zone", ituz_band: "New ITU zone on this band",
};
function digiPaint(row) {
  const m = row.message, kinds = m.tx ? ["tx"] : [...(digiForMe(m) ? ["me"] : []), ...(m.text.startsWith("CQ ") ? ["cq"] : []), ...(m.kinds ?? [])];
  const mine = digi?.station?.call && kinds.length ? kinds : kinds.filter((k) => k === "cq" || k === "tx"); // without a logbook everything is new
  const paint = digi?.colours?.find(([kind, on]) => on && mine.includes(kind));
  row.classList.toggle("painted", Boolean(paint));
  row.style.background = paint?.[2] ?? "";
  row.style.color = paint?.[3] ?? "";
  row.title = mine.map((k) => DIGI_KINDS[k]).join(", ");
}

let digiPainted = "";
function digiRepaint() {
  const key = JSON.stringify([digi.colours, digiCall()]);
  if (key === digiPainted) return;
  digiPainted = key;
  for (const row of document.querySelectorAll("#digi-rows tr:not(.cycle), #digi-mine-rows tr")) digiPaint(row);
}

// The list in the dialog; every change goes to the Pi at once.
function digiColours() {
  const list = digi.colours.map((c) => [...c]), send = () => { digi.colours = list; digiSet({ colours: list }); digiRepaint(); digiColours(); };
  $("digi-colour-rows").replaceChildren(...list.map((one, i) => {
    const [kind, on, back, text] = one, name = DIGI_KINDS[kind];
    const box = rcEl("input", { type: "checkbox", checked: on }), sample = rcEl("span", { className: "digi-sample", textContent: name });
    sample.style.background = back;
    sample.style.color = text;
    sample.classList.toggle("off", !on);
    box.setAttribute("aria-label", name);
    box.onchange = () => { one[1] = box.checked; send(); };
    const picks = [[2, "Background"], [3, "Text"]].map(([at, what]) => {
      const pick = rcEl("input", { type: "color", value: one[at], title: what });
      pick.setAttribute("aria-label", `${what} of ${name}`);
      pick.oninput = () => { sample.style[at === 2 ? "background" : "color"] = pick.value; };
      pick.onchange = () => { one[at] = pick.value; send(); };
      return pick;
    });
    const moves = [[-1, "▲", "Up"], [1, "▼", "Down"]].map(([way, textContent, what]) => {
      const key = rcEl("button", { type: "button", className: "rc-key", textContent, disabled: !list[i + way], title: `${what}: ${way < 0 ? "more" : "less"} important` });
      key.setAttribute("aria-label", `${name} ${what.toLowerCase()}`);
      key.onclick = () => { [list[i], list[i + way]] = [list[i + way], list[i]]; send(); };
      return key;
    });
    return rcEl("div", { className: "digi-colour" }, box, sample, ...picks, ...moves);
  }));
}

function digiPsk() {
  const s = digi.psk_state, note = $("digi-psk-note");
  note.textContent = !digi.psk ? "" : s.problem ? `${s.problem}; ${s.waiting} reports wait.` : !digi.station?.locator ? "Needs a logbook with your callsign and locator." :
    s.sent ? `${s.sent} reports sent, last at ${digiTime(s.at)} UTC.` : digi.mode ? `${s.waiting} reports wait: they go together, every five minutes.` : "Starts when decoding starts.";
}

const digiAdd = (m) => fallName(m, digiPut($("digi-rows"), $("digi-list"), m));

function digiMine() {
  $("digi-mine-rows").replaceChildren();
  for (const m of digi?.messages_ ?? []) if (digiIsMine(m)) digiPut($("digi-mine-rows"), $("digi-mine"), m);
}

// ------------------------------------------------------------- the QSO

const DIGI_STEPS = ["", "Tx 1", "Tx 2", "Tx 3", "Tx 4", "Tx 5", "Tx 6"];

// Each message: a key that makes it the next one, the text, which the operator may change, and a key that applies the
// change or puts the standard text back. What is typed stays there until it is applied.
function digiSteps() {
  const box = $("digi-messages");
  if (!box.children.length) {
    for (let step = 1; step <= 6; step++) {
      const next = rcEl("button", { type: "button", className: "rc-key", textContent: DIGI_STEPS[step] });
      const field = rcEl("input", { type: "text", maxLength: 37, enterKeyHint: "done", autocomplete: "off", spellcheck: false });
      const apply = rcEl("button", { type: "button", className: "rc-key" });
      const write = (text, take) => {
        text = text.toUpperCase().trim().replace(/\s+/g, " ");
        field.sent = text; // it stays typed until the Pi took it, so a refused text can be corrected
        if (!text || text === digi?.messages?.[step]) field.typed = false;
        showError(null);
        digiSend({ message: { step, text, take } });
        field.blur();
        digiSteps();
      };
      next.setAttribute("role", "radio");
      field.setAttribute("aria-label", `Message ${DIGI_STEPS[step]}`);
      next.onclick = () => { if (field.typed) write(field.value, 1); else digiSet({ step }); };
      field.oninput = () => { field.typed = true; field.sent = null; digiSteps(); };
      field.onkeydown = (event) => {
        if (event.key === "Enter" && field.typed) write(field.value, 0);
        if (event.key === "Escape") { field.typed = false; field.blur(); digiSteps(); }
      };
      apply.onclick = () => write(field.typed ? field.value : "", 0);
      box.append(rcEl("div", {}, next, field, apply));
    }
  }
  const other = box.dx !== digi?.dx;
  box.dx = digi?.dx;
  [...box.children].forEach((row, i) => {
    const [key, field, apply] = row.children, step = i + 1;
    const text = digi?.messages?.[step] ?? "", next = digi?.step === step, own = Boolean(digi?.own?.includes(step));
    if (other && step < 6 || field.sent === text) field.typed = false; // it was for another station, or the Pi took it
    if (!field.typed && field.value !== text) field.value = text;
    key.disabled = !text && !field.typed;
    key.title = field.typed ? "Apply the change and send this message next; now, when transmitting" : "Send this message next; now, when transmitting";
    field.disabled = !digi?.messages;
    row.classList.toggle("on", next);
    row.classList.toggle("air", Boolean(text) && text === digi.sending);
    row.classList.toggle("typed", Boolean(field.typed));
    key.setAttribute("aria-checked", next);
    apply.textContent = own && !field.typed ? "RESET" : "APPLY";
    apply.disabled = !field.typed && !own;
    apply.title = own && !field.typed ? "Back to the standard message" : "Apply the change (Enter)";
  });
}

// Shows a value the Pi has, unless the operator is typing there.
function digiFill(id, value) {
  const field = $(id);
  if (document.activeElement !== field && field.value !== String(value ?? "")) field.value = value ?? "";
}

// The runaway timeout: seconds left, null when transmitting is not enabled.
function digiLeft(left) {
  const key = $("digi-runaway");
  key.disabled = left === null || left === undefined; // out of sight, but it keeps its place
  if (key.disabled) return;
  key.textContent = `STOPS IN ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}`;
  key.classList.toggle("warn", left <= 60);
}

let digiMineKey = "";
function digiShow() {
  const mode = digi?.mode ?? "", status = $("digi-status");
  for (const key of document.querySelectorAll("#digi [data-mode]")) {
    key.classList.toggle("on", key.dataset.mode === mode && mode !== "");
    key.disabled = !digi || Boolean(digi.problem) || (key.dataset.mode === "" ? !mode : Boolean(digiUser));
  }
  const warn = !digi ? "" : digi.problem || (digiUser ? $("rc-status").textContent : "") || (digi.why ? `Transmitting stopped: ${digi.why}.` : "") ||
    (mode && !digi.sound ? "No sound from the radio." : "") ||
    (mode && !digi.clock ? "The Pi's clock has not been set, and decoding needs it right within a second." : "");
  status.classList.toggle("warn", Boolean(warn));
  const next = digi?.waiting ? "" : digi?.messages?.[digi.step]; // changed too late for this slot
  status.classList.toggle("sending", Boolean(digi?.sending || digi?.tuning));
  status.textContent = !digi ? "Connecting…" : digi.tuning ? "Transmitting a tuning tone" :
    digi.sending ? `Transmitting: ${digi.sending}${next && next !== digi.sending ? ` (next: ${next})` : ""}` : warn || (!mode ? "Choose FT8 or FT4 to start decoding." :
    digi.last || `Listening for ${mode}: the first whole slot is being recorded.`);
  $("digi-set-clock").hidden = !digi || digi.clock !== false;
  if (!digi || digi.rx_hz === undefined) return;
  const station = $("digi-station");
  station.replaceChildren(digi.station ? `${digi.station.call} ${digi.station.locator}` : rcEl("a", { href: "#logbook", textContent: "Make a logbook with your callsign to transmit" }));
  digiFill("digi-rx", digi.rx_hz);
  digiFill("digi-tx", digi.tx_hz);
  digiFill("digi-delay", digi.tx_delay);
  digiFill("digi-runaway-set", digi.runaway);
  if (!digi.enabled) digiLeft(null);
  $("digi-qrz").checked = Boolean(digi.qrz);
  digiFill("digi-dx", digi.dx);
  digiFill("digi-grid", digi.dx_grid);
  digiFill("digi-sent", Number(digi.sent));
  digiFill("digi-cqwho", digi.cq);
  digiFill("digi-free", digi.free);
  digiFill("digi-first", digi.first ? 1 : 0);
  if (document.activeElement !== $("digi-level")) $("digi-level").value = digi.tx_db;
  digiLevel(digi.tx_db);
  const names = mode === "FT4" ? ["1st slot (0, 15, 30, 45)", "2nd slot (7.5, 22.5 …)"] : ["1st slot (00, 30)", "2nd slot (15, 45)"];
  names.forEach((name, i) => { $("digi-first").options[i].textContent = name; });
  for (const box of document.querySelectorAll("#digi [data-kept]")) box.checked = digi[box.dataset.kept];
  $("digi-enable").classList.toggle("on", digi.enabled);
  $("digi-enable").setAttribute("aria-pressed", digi.enabled);
  $("digi-enable").disabled = !mode;
  $("digi-tune").classList.toggle("on", digi.tuning);
  $("digi-tune").disabled = !mode;
  $("digi-halt").disabled = !(digi.enabled || digi.sending || digi.tuning);
  $("digi-logkey").disabled = !digi.dx;
  digiRepaint();
  digiPsk();
  digiSteps();
  digiScale();
  digiBands();
  const key = `${digi.rx_hz} ${digiCall()}`;
  if (key !== digiMineKey) { digiMineKey = key; digiMine(); }
  logAsk(digi.pending);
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

const DIGI_METERS = [["PWR", "po", "#4696f5", 1], ["ALC", "alc", "#3ccd6e", 120 / 255], ["SWR", "swr", "#ebbe3c", 1]];

// The map of PSK Reporter: who received ``call`` on this band in the last 15 minutes, with the strength in the labels.
// Its bands run from the top of the one below, in Hz. The same link as in ShackAssistant.
const DIGI_PSK_TOPS = [6e5, 3e6, 5e6, 6e6, 8e6, 12e6, 16e6, 19e6, 22e6, 26e6, 27999999, 31e6, 45e6, 55e6, 63e6, 75e6];
function digiPskMap(call, hz, mode, locator) {
  const i = DIGI_PSK_TOPS.findIndex((top) => hz <= top), at = logPoint(locator);
  return "https://pskreporter.info/pskmap.html?preset" + (call ? `&callsign=${encodeURIComponent(call)}&txrx=tx` : "") + `&mode=${mode}` +
    (i > 0 ? `&band=${DIGI_PSK_TOPS[i - 1]}-${DIGI_PSK_TOPS[i]}` : "") + "&timerange=900&distunit=km&showgrid=1&showsnr=1&showlines=1" +
    (at ? `&mapCenter=${at.map((x) => x.toFixed(3)).join(",")},2.3` : "");
}

let digiUser = ""; // who else has the radio

// app.js calls this whenever the state of the radio changed.
function digiRig() {
  if (!rig) return;
  const start = $("digi-start");
  start.textContent = $("rc-start").textContent;
  start.disabled = $("rc-start").disabled;
  start.classList.toggle("on", Boolean(rig.control));
  if (digiUser !== rig.user) { digiUser = rig.user; digiShow(); }
  const mode = RC_MODE_KEYS.find(([, code]) => code === String(rv("mode0")))?.[0] ?? "";
  $("digi-dial").textContent = `${rcHz(rcFreq(0))} ${mode}`;
  $("digi-dial").classList.toggle("warn", Boolean(mode) && mode !== "DATA-U");
  const box = $("digi-meters");
  if (!box.children.length) {
    for (const [name, , colour, red] of DIGI_METERS)
      box.append(rcEl("div", { className: "rc-meter" }, rcEl("b", { textContent: name }), rcBar(colour, red), rcEl("output")));
  }
  DIGI_METERS.forEach(([name, key, , red], i) => {
    const [, bar, out] = box.children[i].children, v = rv(key) ?? 0, on = Boolean(rv("tx"));
    rcSetBar(bar, on ? v / (name === "ALC" ? 255 / 120 * RC_ALC_TOP : 255) : 0, red);
    out.textContent = !on ? "–" : name === "PWR" ? `${Math.round(v / 255 * rig.model.max_power)} W` : name === "SWR" ? rcSwr(v) : `${Math.round(v / RC_ALC_TOP * 100)} %`;
  });
  const input = rcInput(true);
  $("digi-input").hidden = !rig.control || input === undefined || input >= 2; // USB, or AUTO on the FT-710
  digiBands();
}

addEventListener("DOMContentLoaded", () => {
  $("digi-set-clock").onclick = () => run($("digi-set-clock"), setDeviceTime);
  $("digi-start").onclick = () => $("rc-start").click();
  for (const key of document.querySelectorAll("#digi [data-mode]"))
    key.onclick = () => { showError(null); digiSend({ mode: key.dataset.mode }); };
  $("digi-band").onchange = () => {
    const hz = Number($("digi-band").value);
    $("digi-band").value = "";
    if (!hz || !rig?.control) return;
    rcSend({ set: "mode", value: "DATA-U", rx: 0 });
    rcTune(hz, undefined, 0);
  };
  $("digi-usb").onclick = () => rcSend({ set: "mod_input", value: 2, data: true });

  // Markers: a click sets what "Click sets" says; Shift sets TX and Ctrl both, as in WSJT-X.
  const clicks = document.querySelectorAll("#digi [data-click]");
  const showClick = () => { for (const key of clicks) { key.classList.toggle("on", key.dataset.click === digiClick); key.setAttribute("aria-pressed", key.dataset.click === digiClick); } };
  for (const key of clicks) key.onclick = () => { digiClick = key.dataset.click; showClick(); };
  showClick();
  // Dragging takes them along; what is on the air moves with TX.
  const fall = $("digi-fall");
  let held = null, waits = 0;
  const place = (event) => {
    const box = $("digi-fall").getBoundingClientRect();
    const hz = Math.round((fallTall ? (event.clientY - box.top) / box.height : (event.clientX - box.left) / box.width) * DIGI_TOP - (DIGI_WIDE[digi?.mode] ?? 50) / 2);
    const right = event.button === 2 || event.buttons & 2;
    const what = right ? "tx" : event.ctrlKey || event.metaKey ? "both" : event.shiftKey ? "tx" : digiClick;
    digiSet({ ...(what !== "tx" ? { rx_hz: hz } : {}), ...(what !== "rx" ? { tx_hz: hz } : {}) });
  };
  fall.onclick = place; // also where the drag ended
  fall.onpointerdown = (event) => { if (event.button === 0 || event.button === 2) { held = event; fall.setPointerCapture(event.pointerId); } };
  fall.onpointermove = (event) => {
    if (!held || !digi) return;
    if (held.type === "pointerdown" && Math.hypot(event.clientX - held.clientX, event.clientY - held.clientY) < 4) return; // a click
    held = event;
    waits ||= setTimeout(() => { waits = 0; if (held) place(held); }, 100);
  };
  fall.onpointerup = (event) => { if (held && event.button === 2) place(event); held = null; }; // no click comes for this one
  fall.onpointercancel = () => { held = null; };
  fall.oncontextmenu = (event) => event.preventDefault();
  for (const [id, name] of [["digi-rx", "rx_hz"], ["digi-tx", "tx_hz"]])
    $(id).onchange = () => { if ($(id).value) digiSet({ [name]: Number($(id).value) }); };
  $("digi-same").onclick = () => digiSet({ tx_hz: digi.rx_hz });
  $("digi-contrast").value = localStorage.getItem("digi-contrast") ?? 4;
  $("digi-contrast").oninput = () => { try { localStorage.setItem("digi-contrast", $("digi-contrast").value); } catch { /* only now */ } };

  for (const rows of [$("digi-rows"), $("digi-mine-rows")]) {
    rows.onclick = (event) => {
      const m = event.target.closest("tr")?.message;
      if (m && event.detail === 1) digiSet({ rx_hz: m.hz });
    };
    rows.ondblclick = (event) => {
      const m = event.target.closest("tr")?.message;
      if (!m || m.tx) return;
      getSelection().removeAllRanges();
      showError(null);
      digiSend({ call: { text: m.text, at: m.at, hz: m.hz, snr: m.snr } });
    };
  }
  $("digi-cq").onchange = () => {
    $("digi-list").classList.toggle("cq-only", $("digi-cq").checked);
  };
  $("digi-clear").onclick = () => { $("digi-rows").replaceChildren(); if (digi) digi.messages_ = []; digiMine(); };

  for (const [id, name] of [["digi-dx", "dx"], ["digi-grid", "dx_grid"], ["digi-sent", "sent"], ["digi-cqwho", "cq"], ["digi-free", "free"]]) {
    $(id).onchange = () => digiSet({ [name]: $(id).value });
    $(id).enterKeyHint = "done";
    $(id).onkeydown = (event) => { if (event.key === "Enter") $(id).blur(); };
  }
  $("digi-first").onchange = () => { digiSet({ first: $("digi-first").value === "1" }); $("digi-first").blur(); };
  $("digi-level").oninput = () => { const db = Number($("digi-level").value); digiLevel(db); digiSet({ tx_db: db }); };
  for (const [key, step] of [["digi-softer", -0.5], ["digi-louder", 0.5]]) {
    $(key).onclick = () => { $("digi-level").value = Number($("digi-level").value) + step; $("digi-level").oninput(); };
  }
  $("digi-level").onchange = () => $("digi-level").blur();
  for (const box of document.querySelectorAll("#digi [data-kept]")) box.onchange = () => digiSet({ [box.dataset.kept]: box.checked });

  $("digi-settings").onclick = () => $("digi-setup").showModal();
  $("digi-setup-close").onclick = () => $("digi-setup").close();
  $("digi-delay").onchange = () => { if ($("digi-delay").value) digiSet({ tx_delay: Number($("digi-delay").value) }); };
  $("digi-runaway-set").onchange = () => { if ($("digi-runaway-set").value) digiSet({ runaway: Number($("digi-runaway-set").value) }); };
  $("digi-runaway").onclick = () => digiSend({ awake: 1 });
  $("digi-qrz").onchange = () => digiSet({ qrz: $("digi-qrz").checked });
  $("digi-paint").onclick = () => { if (digi?.colours) { digiColours(); $("digi-colours").showModal(); } };
  $("digi-colours-close").onclick = () => $("digi-colours").close();
  $("digi-colours-first").onclick = () => {
    digiSet({ colours: [] });
    setTimeout(() => { if (digi?.colours) digiColours(); }, 500);
  };
  $("digi-psk").onclick = () => {
    open(digiPskMap(digiCall(), rig ? rcFreq(0) : 0, digi?.mode || "FT8", digi?.station?.locator ?? ""), "_blank", "noopener,width=1280,height=860");
  };

  $("digi-enable").onclick = () => { showError(null); digiSend({ tx: digi.enabled ? 0 : 1 }); };
  $("digi-halt").onclick = () => digiSend({ halt: 1 });
  $("digi-tune").onclick = async () => {
    showError(null);
    if (digi.tuning) return digiSend({ tune: 0 });
    if (await rcWarn("TUNE sends a steady tone on the TX frequency, 15 seconds at most.", "Transmit the tone")) digiSend({ tune: 1 });
  };
  $("digi-logkey").onclick = () => logAsk({
    ...logFromRadio(), start: logNow(), end: "", callsign: digi.dx, locator: digi.dx_grid, sent: digi.sent, received: digi.received,
    mode: digi.mode === "FT4" ? "MFSK" : "FT8", submode: digi.mode === "FT4" ? "FT4" : "" }, true);
  addEventListener("keydown", (event) => { if (event.key === "Escape" && digiShown && (digi?.enabled || digi?.sending || digi?.tuning)) digiSend({ halt: 1 }); });
});
