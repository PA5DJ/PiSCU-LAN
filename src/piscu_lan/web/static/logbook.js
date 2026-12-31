// The logbook page: logbooks on the Pi for QSOs in every mode, laid out as in ShackAssistant, with the lookup at
// QRZ.com, and the question whether to log an FT8 QSO.
// Uses app.js: $, api, run, onSubmit, showError, rcEl, rcFreq, rcMode, rv, rig; and digi.js: digiSend.

const LOG_FIELDS = { // name: [label, properties of the input]
  callsign: ["Callsign", { required: true, maxLength: 20 }],
  start: ["Start (UTC)", { type: "datetime-local", step: 1, required: true }],
  end: ["End (UTC)", { type: "datetime-local", step: 1 }],
  mhz: ["Frequency (MHz)", { inputMode: "decimal" }],
  band: ["Band", {}],
  mode: ["Mode", {}],
  sent: ["Sent", { maxLength: 10 }],
  received: ["Received", { maxLength: 10 }],
  power: ["Power (W)", { inputMode: "decimal", maxLength: 10 }],
  comment: ["Comment", { maxLength: 500 }],
  name: ["Name", { maxLength: 100 }],
  qth: ["QTH", { maxLength: 100 }],
  locator: ["Locator", { maxLength: 8 }],
  country: ["Country", { maxLength: 100 }],
  dxcc: ["DXCC code", { inputMode: "numeric", maxLength: 4 }],
  cqz: ["CQ Zone", { inputMode: "numeric", maxLength: 2 }],
  ituz: ["ITU Zone", { inputMode: "numeric", maxLength: 2 }],
  state: ["State", { maxLength: 40 }],
  qsl_via: ["QSL via", { maxLength: 100 }],
  station: ["Station callsign", { maxLength: 20 }],
  operator: ["Operator callsign", { maxLength: 20 }],
  my_locator: ["Station locator", { maxLength: 8 }],
};
const LOG_COLUMNS = [ // heading, field to sort by, text
  ["Date", "start", (q) => q.start.slice(0, 10)], ["Time", "start", (q) => q.start.slice(11)], ["Callsign", "callsign"], ["Uploads", null], ["Name", "name"],
  ["Country", "country"], ["CQZ", "cqz"], ["ITUZ", "ituz"], ["Mode", "mode", (q) => logMode(q.mode, q.submode)], ["Band", "band"],
  ["Frequency", "freq", (q) => (q.freq ? (Number(q.freq) / 1e6).toFixed(3) : "")], ["Sent", "sent"], ["Received", "received"], ["Locator", "locator"],
  ["QTH", "qth"], ["Station Callsign", "station"], ["Operator Callsign", "operator"], ["QSL Via", "qsl_via"], ["Comment", "comment"],
];
// What the operator chooses, as ADIF's mode and submode.
const LOG_MODES = {
  USB: ["SSB", "USB"], LSB: ["SSB", "LSB"], CW: ["CW", ""], FM: ["FM", ""], AM: ["AM", ""], RTTY: ["RTTY", ""], PSK31: ["PSK", "PSK31"],
  FT8: ["FT8", ""], FT4: ["MFSK", "FT4"], SSTV: ["SSTV", ""], "D-STAR": ["DIGITALVOICE", "DSTAR"], DMR: ["DIGITALVOICE", "DMR"], C4FM: ["DIGITALVOICE", "C4FM"],
};
const LOG_BANDS = [["160m", 1.8, 2], ["80m", 3.5, 4], ["60m", 5.06, 5.45], ["40m", 7, 7.3], ["30m", 10.1, 10.15], ["20m", 14, 14.35], ["17m", 18.068, 18.168],
  ["15m", 21, 21.45], ["12m", 24.89, 24.99], ["10m", 28, 29.7], ["6m", 50, 54], ["4m", 70, 71], ["2m", 144, 148], ["70cm", 420, 450], ["23cm", 1240, 1300], ["13cm", 2300, 2450], ["3cm", 10000, 10500]];
const logBand = (mhz) => LOG_BANDS.find(([, low, high]) => mhz >= low && mhz <= high)?.[0] ?? "";
const logMode = (mode, submode) => Object.keys(LOG_MODES).find((k) => LOG_MODES[k][0] === mode && LOG_MODES[k][1] === submode) ?? (submode || mode);
let logState = { books: [], current: null, qrz: "", servers: [], link: { state: "" }, news: 0, uploads: [] };
// The services that QSOs are uploaded to, and what the marks in the list say.
const LOG_UPS = { qrz: ["QRZ", "QRZ.com"], hrdlog: ["HRD", "HRDLog.net"], eqsl: ["eQSL", "eQSL.cc"], clublog: ["Club", "Club Log"] };
const LOG_UP_STATES = {
  waiting: ["…", "waits"], done: ["✓", "uploaded"], duplicate: ["=", "was there already"], refused: ["!", "refused"],
  changed: ["–", "changed here after the upload: correct it on the site itself"],
};
const LOG_LACKS = ["end", "qth", "power"]; // no place for these in ShackAssistant's logbooks
let logChangingBook = false; // the logbook form changes one, instead of making one
let logQsos = [], logPicked = null, logSort = "start", logDown = true;

const logApi = (body) => api("logbook", body);
const logBook = () => logState.books.find((b) => b.id === logState.current);
const logNow = () => new Date().toISOString().slice(0, 19).replace("T", " ");
const logPlain = (mode) => (["CW", "RTTY", "PSK31"].includes(mode) ? "599" : ["FT8", "FT4"].includes(mode) ? "" : "59");
const logMhz = (text) => Number(text.trim().replace(",", "."));

function logForm(place, names) {
  for (const name of names) {
    const [label, props] = LOG_FIELDS[name];
    const input = name === "mode" || name === "band" ? rcEl("select", { name }) : rcEl("input", { name, autocomplete: "off", spellcheck: false, ...props });
    place.append(rcEl("label", {}, `${label} `, input));
  }
}
function logChoices(form) {
  form.elements.mode?.append(...Object.keys(LOG_MODES).map((m) => new Option(m)));
  form.elements.band?.append(new Option("", ""), ...LOG_BANDS.map(([name]) => new Option(name)));
  // The band follows the frequency; another band means that frequency is not it.
  form.elements.mhz.addEventListener("input", () => { if (form.elements.band) form.elements.band.value = logBand(logMhz(form.elements.mhz.value)); });
  form.elements.band?.addEventListener("change", () => { if (logBand(logMhz(form.elements.mhz.value)) !== form.elements.band.value) form.elements.mhz.value = ""; });
}
function logPick(select, value) { // also what is not in the list, from another program
  if (value && ![...select.options].some((o) => o.value === value)) select.append(new Option(value));
  select.value = value;
}

// Fills in the fields that ``qso`` has.
function logPut(form, qso) {
  const f = form.elements;
  for (const name of Object.keys(LOG_FIELDS)) {
    if (!f[name]) continue;
    if (name === "mode") { if (qso.mode) logPick(f.mode, logMode(qso.mode, qso.submode ?? "")); }
    else if (name === "mhz") { if ("freq" in qso) f.mhz.value = qso.freq ? String(Number(qso.freq) / 1e6) : ""; }
    else if (name === "band") { if ("band" in qso || "freq" in qso) logPick(f.band, logBand(Number(qso.freq) / 1e6) || (qso.band ?? "")); }
    else if (name in qso) f[name].value = name === "start" || name === "end" ? (qso[name] ?? "").replace(" ", "T") : qso[name] ?? "";
  }
  if (f.date && qso.start) [f.date.value, f.time.value] = qso.start.split(" ");
}

function logTake(form, old = {}) {
  const f = form.elements, qso = { ...old, ...form.found };
  for (const name of Object.keys(LOG_FIELDS)) {
    if (!f[name]) continue;
    const text = f[name].value.trim();
    if (name === "mode") {
      if (LOG_MODES[text]) [qso.mode, qso.submode] = LOG_MODES[text];
    } else if (name === "mhz") {
      if (text && !(logMhz(text) > 0)) throw new Error("The frequency is in MHz, for example 14.250.");
      if (!text && !(f.band?.value || old.band)) throw new Error("Fill in the frequency in MHz, or the band.");
      qso.freq = text ? String(Math.round(logMhz(text) * 1e6)) : "";
    } else if (name === "start" || name === "end") {
      qso[name] = text ? (text.replace("T", " ") + ":00").slice(0, 19) : "";
    } else qso[name] = text;
  }
  if (f.date) qso.start = `${f.date.value} ${(f.time.value + ":00").slice(0, 8)}`;
  return qso;
}

// What the radio is set to now.
function logFromRadio() {
  const [key, data] = rig && rv("mode0") ? rcMode(0) : ["USB", 0], hz = rig ? rcFreq(0) : 0;
  const [mode, submode] = LOG_MODES[data ? (key === "FM" ? "FM" : "FT8") : key === "PSK" ? "PSK31" : key] ?? ["SSB", "USB"];
  return { freq: hz || "", mode, submode };
}

// ------------------------------------------------------------- QRZ.com

// Looks the callsign of a form up and fills in what is still empty. ``by`` is the key that was pressed, if any.
// Another callsign: what QRZ told about the one before goes, what the operator typed stays.
function logForget(form) {
  for (const [name, value] of Object.entries(form.filled ?? {})) if (form.elements[name].value === value) form.elements[name].value = "";
  form.filled = {};
  form.found = {};
  form.looked = "";
}

async function logLookUp(form, by) {
  const f = form.elements, call = f.callsign.value.trim().toUpperCase();
  if (!call) return;
  if (!logState.qrz) {
    if (by) logQrzLogin();
    return;
  }
  logForget(form);
  form.looked = call;
  let found;
  try {
    found = await logApi({ do: "qrz", callsign: call });
  } catch (error) {
    form.looked = "";
    throw error;
  }
  if (f.callsign.value.trim().toUpperCase() !== call) return; // typed on meanwhile
  for (const [name, value] of Object.entries(found)) {
    if (!f[name]) form.found[name] = value;
    else if (!f[name].value) f[name].value = form.filled[name] = value;
  }
  if (found.locator && f.locator.value.length === 4 && found.locator.startsWith(f.locator.value.toUpperCase())) f.locator.value = form.filled.locator = found.locator; // FT8 gives four
  logAbout();
}

function logQrzLogin() {
  const box = $("log-qrz-dialog"), f = box.querySelector("form").elements;
  f.username.value = logState.qrz;
  f.password.value = "";
  f.password.placeholder = logState.qrz ? "saved" : "";
  $("log-qrz-remove").hidden = !logState.qrz;
  box.querySelector(".log-problem").textContent = "";
  box.showModal();
}

// ------------------------------------------------------------- the entry panel

const logPoint = (locator) => {
  const l = locator.trim().toUpperCase();
  if (!/^[A-R]{2}\d{2}([A-X]{2})?/.test(l)) return null;
  const n = (i, base) => l.charCodeAt(i) - base.charCodeAt(0), small = /^.{4}[A-X]{2}/.test(l);
  return [n(1, "A") * 10 - 90 + n(3, "0") + (small ? (n(5, "A") + 0.5) / 24 : 0.5), n(0, "A") * 20 - 180 + n(2, "0") * 2 + (small ? (n(4, "A") + 0.5) / 12 : 1)];
};
function logPath(from, to) { // km and the short path in degrees
  const rad = Math.PI / 180, [a, b] = [from[0] * rad, to[0] * rad], d = (to[1] - from[1]) * rad;
  const km = 6371 * Math.acos(Math.min(1, Math.sin(a) * Math.sin(b) + Math.cos(a) * Math.cos(b) * Math.cos(d)));
  const to_ = Math.atan2(Math.sin(d) * Math.cos(b), Math.cos(a) * Math.sin(b) - Math.sin(a) * Math.cos(b) * Math.cos(d)) / rad;
  return [Math.round(km), Math.round((to_ + 360) % 360)];
}

// The line under the panel: country, zones, distance and direction.
let logSeen = null; // the QSOs with the station that is filled in
function logAbout() {
  const form = $("log-add"), f = form.elements, d = form.found ?? {}, parts = [];
  if (d.country) parts.push(d.country);
  if (d.cqz || d.ituz) parts.push(`CQ: ${d.cqz ?? "–"}, ITU: ${d.ituz ?? "–"}`);
  const from = logPoint(logBook()?.locator ?? ""), to = logPoint(f.locator.value);
  if (from && to) {
    const [km, way] = logPath(from, to);
    parts.push(`${km} km`, `SP: ${way}° / LP: ${(way + 180) % 360}°`);
  }
  const spans = parts.map((textContent) => rcEl("span", { textContent }));
  if (logSeen) {
    const band = f.band.value, here = logSeen.some((q) => q.band === band);
    spans.push(rcEl("span", { className: here ? "" : "new", textContent: !logSeen.length ? "New station" : here ? `Worked before on ${band}` : `New on ${band || "this band"}` }));
  }
  $("log-about").replaceChildren(...spans);
}

async function logWorked() {
  const call = $("log-add").elements.callsign.value.trim();
  const found = call.length > 2 ? (await logApi({ do: "before", callsign: call })).qsos : null;
  if ($("log-add").elements.callsign.value.trim() !== call) return;
  logSeen = found;
  $("log-before").replaceChildren(...(found ?? []).map((q) => rcEl("tr", {}, ...[q.start.slice(0, 10), q.start.slice(11), q.band, logMode(q.mode, q.submode)].map((textContent) => rcEl("td", { textContent })))));
  logAbout();
}

function logWipe() {
  const form = $("log-add"), f = form.elements;
  for (const name of ["callsign", "locator", "name", "qth", "comment"]) f[name].value = "";
  logForget(form);
  logSeen = null;
  $("log-before").replaceChildren();
  logPut(form, { start: logNow() });
  $("log-track-time").checked = true;
  if ($("log-track").checked) logRig(true);
  f.sent.value = f.received.value = logPlain(f.mode.value);
  logAbout();
}

// The panel is under the radio's controls, folded in until somebody wants to log.
const logFolded = () => $("radio").hidden || $("log-panel").hidden;

async function logFold(open) {
  $("log-panel").hidden = !open;
  $("log-fold").setAttribute("aria-expanded", open);
  if (!open) return;
  $("log-said").textContent = "";
  logShowBooks(await logApi({ do: "books" }));
  if (!$("log-add").elements.callsign.value) logWipe();
}

// The radio changed: with "Track the radio" the panel follows it.
function logRig(now = false) {
  if ((!now && logFolded()) || !$("log-track").checked || !rig) return;
  const form = $("log-add"), f = form.elements, radio = logFromRadio(), mode = f.mode.value;
  if (!radio.freq || f.mhz === document.activeElement || f.mode === document.activeElement) return;
  if (logMhz(f.mhz.value) * 1e6 === radio.freq && mode === logMode(radio.mode, radio.submode)) return;
  logPut(form, radio);
  if (f.mode.value !== mode) f.sent.value = f.received.value = logPlain(f.mode.value);
  logAbout();
}

setInterval(() => {
  if (!logFolded() && $("log-track-time").checked) logPut($("log-add"), { start: logNow() });
}, 1000);

// ------------------------------------------------------------- the list

async function logOpen() {
  logShowBooks(await logApi({ do: "books" }));
  await logFind();
}

function logShowBooks(state) {
  logState = state;
  const book = logBook();
  $("log-choose").replaceChildren(...state.books.map((b) => new Option(`${b.name} (${b.station})`, b.id, false, b.id === state.current)));
  $("log-all").hidden = $("log-add").hidden = !book;
  $("log-none").hidden = Boolean(book);
  $("log-station").textContent = book?.station ?? "";
  $("log-operator").textContent = book ? book.operator || book.station : "";
  $("log-locator").textContent = book?.locator || "–";
  for (const form of [$("log-add"), $("log-qso").querySelector("form"), $("log-edit-qso").querySelector("form")]) {
    for (const name of LOG_LACKS) if (form.elements[name]) form.elements[name].closest("label").hidden = Boolean(book?.server);
  }
  logShowLink();
  logShowUps();
  if (!book) logBookForm(false);
}

// One line for each service that is on, or that still has something waiting.
function logShowUps() {
  $("log-ups").replaceChildren(...logState.uploads.map((u) => {
    const stuck = u.paused || !u.on, parts = [];
    if (u.waiting) parts.push(`${u.waiting} waiting`);
    if (u.refused) parts.push(`${u.refused} refused`);
    const said = `${stuck && u.on ? "stopped, " : ""}${parts.join(", ") || "nothing waiting"}${u.why ? `: ${u.why}` : ""}`;
    const line = rcEl("span", { className: "log-up-line" }, rcEl("b", { textContent: u.name }), rcEl("span", { textContent: said }));
    line.dataset.state = stuck || u.refused ? "stuck" : u.why ? "later" : "ok";
    const key = (text, what, ask) => {
      const button = rcEl("button", { type: "button", textContent: text });
      button.onclick = () => (!ask || confirm(ask)) && run(button, async () => { logShowBooks(await logApi({ do: what, service: u.service })); await logFind(); });
      line.append(button);
    };
    if (u.again) key("Try again", "upload-again");
    if (u.waiting && stuck) key("Skip", "upload-skip", `Do not send the ${u.waiting} waiting QSOs to ${u.name}?`);
    return line;
  }));
}

const logUpText = (service, [state, message]) => `${LOG_UPS[service][1]}: ${LOG_UP_STATES[state][1]}${message ? ` (${message})` : ""}`;

function logUpMarks(qso) {
  const marks = Object.keys(LOG_UPS).filter((s) => qso.up[s]).map((s) => {
    const mark = rcEl("span", { className: "log-up", textContent: `${LOG_UPS[s][0]} ${LOG_UP_STATES[qso.up[s][0]][0]}`, title: logUpText(s, qso.up[s]) });
    mark.dataset.state = qso.up[s][0];
    return mark;
  });
  if (!marks.length) return rcEl("td");
  const key = rcEl("button", { type: "button", className: "log-up-key" }, ...marks);
  key.setAttribute("aria-label", `Uploads: ${Object.keys(qso.up).map((s) => logUpText(s, qso.up[s])).join("; ")}`);
  key.onclick = () => logUpOpen(qso);
  key.ondblclick = (event) => event.stopPropagation();
  return rcEl("td", {}, key);
}

// What each service said of one QSO.
function logUpOpen(qso) {
  const box = $("log-up-dialog"), problem = box.querySelector(".log-problem");
  $("log-up-title").textContent = `Uploads of ${qso.callsign}, ${qso.start} UTC`;
  problem.textContent = "";
  $("log-up-list").replaceChildren(...Object.keys(LOG_UPS).filter((s) => qso.up[s]).map((service) => {
    const line = rcEl("p", { textContent: logUpText(service, qso.up[service]) }), keys = rcEl("span", { className: "log-keys" });
    for (const [text, what] of ["waiting", "refused"].includes(qso.up[service][0]) ? [["Try again", "upload-again"], ["Skip", "upload-skip"]] : []) {
      const key = rcEl("button", { type: "button", textContent: text });
      key.onclick = async () => {
        key.disabled = true;
        try {
          logShowBooks(await logApi({ do: what, service, uid: qso.uid }));
          await logFind();
          const now = logQsos.find((q) => q.uid === qso.uid);
          if (now && Object.keys(now.up).length) logUpOpen(now);
          else box.close();
        } catch (error) { problem.textContent = error.message; key.disabled = false; }
      };
      keys.append(key);
    }
    if (keys.children.length) line.append(keys);
    return line;
  }));
  if (!box.open) box.showModal();
}

// How it goes with the server that the logbook is on.
function logShowLink() {
  const book = logBook(), place = $("log-link"), { state, text } = logState.link;
  place.hidden = !book?.server;
  if (!book?.server) return;
  const waits = book.waiting ? `${book.waiting} ${book.waiting === 1 ? "change waits" : "changes wait"} here and will go there by itself.` : "";
  place.dataset.state = state;
  place.textContent = state === "ok" ? (book.waiting ? "Sending to the server…" : "Up to date with the server.")
    : state === "away" ? `${text}. ${waits || "You can go on logging."}`
      : state === "refused" ? `${text}. ${waits}` : "Reading the logbook from the server…";
}

// What other computers logged comes in by itself.
let logLooking = false;
setInterval(async () => {
  if (logLooking || $("logbook").hidden || document.hidden || !(logBook()?.server || logState.uploads.length)) return;
  logLooking = true;
  try {
    const news = logState.news, count = logBook().qsos, state = await logApi({ do: "books" });
    if (state.current !== logState.current) return;
    const same = (b) => [b.qsos, b.station, b.operator, b.locator].join(), there = state.books.find((b) => b.id === state.current);
    const ups = JSON.stringify(state.uploads) !== JSON.stringify(logState.uploads);
    if (!ups && state.news === news && same(logBook()) === same(there) && state.books.length === logState.books.length) {
      logState = state;
      logShowLink();
    } else {
      logShowBooks(state);
      if (logQsos.length <= 200) await logFind(); // not while somebody looks further down
      else $("log-total").textContent = `Total of ${logBook().qsos ?? count} QSOs in logbook`;
      await logWorked();
    }
  } catch { /* the next time */ } finally { logLooking = false; }
}, 3000);

// The servers that the Pi has a login for; ``pick`` is the one to show.
function logServers(pick) {
  const list = $("log-servers"), any = logState.servers.length > 0;
  list.replaceChildren(...logState.servers.map((s) => new Option(`${s.name} (${s.user}@${s.host}${s.port === 3306 ? "" : `:${s.port}`})`, s.server, false, s.server === pick)));
  list.disabled = !any;
  for (const id of ["log-sql-connect", "log-sql-edit", "log-sql-forget"]) {
    $(id).dataset.off = any ? "" : "1";
    $(id).disabled = !any;
  }
  $("log-sql-books").replaceChildren();
}

function logServerForm(server) { // null: a new one
  const form = $("log-sql-form"), f = form.elements;
  form.server = server?.server ?? "";
  for (const name of ["name", "host", "user"]) f[name].value = server?.[name] ?? "";
  f.port.value = server?.port ?? 3306;
  f.password.value = "";
  f.password.placeholder = server ? "saved" : "";
  $("log-sql-books").replaceChildren();
  $("log-sql-back").hidden = !logState.servers.length;
  form.hidden = false;
  f.name.focus();
}

function logSqlOpen() {
  const box = $("log-sql-dialog");
  box.querySelector(".log-problem").textContent = "";
  $("log-sql-form").hidden = true;
  logServers(logBook()?.server?.split("/")[0]);
  box.showModal();
  if (!logState.servers.length) logServerForm(null);
}

// The station of a logbook on a server, with all that ShackAssistant keeps of it; of a logbook on the Pi only what
// uploading needs. Only what was changed is sent.
async function logSetup() {
  const box = $("log-setup"), form = box.querySelector("form"), book = logState.current;
  const { more, ...own } = await logApi({ do: "station-setup", book });
  form.had = { ...own, ...more };
  form.book = book;
  const server = Boolean(logBook().server);
  for (const part of box.querySelectorAll("[data-sql]")) part.hidden = !server;
  $("log-setup-about").textContent = server ? "This is the setup in the ShackAssistant logbook itself: a change counts for every computer that works in it."
    : `Send what you log in this logbook to others, as ${logBook().station}. Does another program upload these QSOs too? Then leave that service off.`;
  for (const input of logSetupInputs(form)) {
    const value = form.had[input.name];
    if (input.type === "checkbox") input.checked = value;
    else if ("secret" in input.dataset) {
      input.value = "";
      input.placeholder = value ? "saved" : "";
      input.dataset.secret = "";
      input.nextElementSibling.hidden = !value;
    } else input.value = value;
  }
  $("log-setup-title").textContent = `${server ? "Station setup" : "Uploads"} of ${logBook().name}`;
  box.querySelector(".log-problem").textContent = "";
  box.showModal();
  box.scrollTop = 0;
}

const logSetupInputs = (form) => [...form.querySelectorAll("input")].filter((input) => !input.closest("[data-sql][hidden]"));

function logSetupChanged(form) {
  const fields = {}, more = {};
  for (const input of logSetupInputs(form)) {
    const to = ["station", "operator", "locator", "location"].includes(input.name) ? fields : more;
    if ("secret" in input.dataset) {
      if (input.value) to[input.name] = input.value;
      else if (input.dataset.secret === "gone") to[input.name] = null;
    } else {
      const value = input.type === "checkbox" ? input.checked : input.value.trim();
      if (value !== form.had[input.name]) to[input.name] = value;
    }
  }
  return { ...fields, more };
}

function logBookForm(change) {
  const book = logBook(), form = $("log-book");
  logChangingBook = change;
  $("log-book-title").textContent = change ? "Change the logbook" : book ? "New logbook" : "Make your first logbook";
  for (const name of ["name", "station", "locator", "operator"]) form.elements[name].value = change || name !== "name" ? book?.[name] ?? "" : "";
  $("log-first").hidden = $("log-cancel").hidden = Boolean(book);
  $("log-cancel").hidden = !book;
  form.hidden = false;
  if (book) form.elements.name.focus();
}

// The uploads have a column only when there are any.
const logColumns = () => (logState.uploads.length || logQsos.some((q) => Object.keys(q.up).length) ? LOG_COLUMNS : LOG_COLUMNS.filter(([, field]) => field));

function logHeads() {
  $("log-heads").replaceChildren(...logColumns().map(([title, field]) => {
    if (!field) return rcEl("th", { textContent: title });
    const on = field === logSort && title !== "Time", key = rcEl("button", { type: "button", textContent: title + (on ? (logDown ? " ▼" : " ▲") : "") });
    key.onclick = () => {
      logDown = field === logSort ? !logDown : field === "start";
      logSort = field;
      logFind().catch(showError);
    };
    const head = rcEl("th", {}, key);
    if (on) head.setAttribute("aria-sort", logDown ? "descending" : "ascending");
    return head;
  }));
}

function logChoose(qso) {
  logPicked = qso;
  [...$("log-rows").children].forEach((row, i) => { row.classList.toggle("picked", logQsos[i] === qso); row.setAttribute("aria-selected", logQsos[i] === qso); });
  for (const id of ["log-edit", "log-delete", "log-page"]) $(id).disabled = !qso;
}

async function logFind(more = false) {
  if (logState.current === null) return;
  const text = $("log-search").value;
  const found = await logApi({ do: "find", text, offset: more ? logQsos.length : 0, sort: logSort, down: logDown });
  logQsos = more ? [...logQsos, ...found.qsos] : found.qsos;
  $("log-total").textContent = text ? `${found.count} QSOs found` : `Total of ${found.count} QSOs in logbook`;
  $("log-more").hidden = logQsos.length >= found.count;
  logHeads();
  $("log-rows").replaceChildren(...logQsos.map((q) => {
    const row = rcEl("tr", {}, ...logColumns().map(([, field, text_]) => (field ? rcEl("td", { textContent: text_ ? text_(q) : q[field] }) : logUpMarks(q))));
    row.onclick = () => logChoose(q);
    row.ondblclick = () => logEdit(q);
    return row;
  }));
  logChoose(logQsos.find((q) => q.uid === logPicked?.uid) ?? null);
}

async function logAfter(state, text) {
  logShowBooks(state);
  $("log-done").textContent = $("log-said").textContent = text;
  await logFind();
  await logWorked();
}

function logEdit(qso) {
  const box = $("log-edit-qso"), form = box.querySelector("form");
  form.qso = qso;
  logForget(form);
  logPut(form, qso);
  box.querySelector(".log-problem").textContent = "";
  box.showModal();
}

async function logDelete(qso, key) {
  if (!confirm(`Delete the QSO with ${qso.callsign} of ${qso.start} UTC?`)) return;
  await run(key, async () => {
    const state = await logApi({ do: "remove", uid: qso.uid });
    if ($("log-edit-qso").open) $("log-edit-qso").close();
    await logAfter(state, `Deleted: ${qso.callsign}.`);
  });
}

// The FT8 page tells of a QSO that was logged; also when it did so by itself.
function logChanged(callsign) {
  $("log-done").textContent = $("log-said").textContent = `Logged: ${callsign}.`;
  if (!$("logbook").hidden) logApi({ do: "books" }).then((state) => logAfter(state, `Logged: ${callsign}.`)).catch(showError);
}

// "Log this QSO?": for ``qso``, null when there is none. Not modal: the radio may still be transmitting.
let logAsked = "", logByHand = false;
function logAsk(qso, byHand = false) {
  const box = $("log-qso"), form = box.querySelector("form"), key = qso ? JSON.stringify(qso) : "";
  if (!qso) {
    if (!logByHand && box.open) box.close();
    if (!logByHand) logAsked = "";
    return;
  }
  if (key === logAsked && box.open) return;
  logAsked = key;
  logByHand = byHand;
  form.reset();
  logForget(form);
  logPut(form, qso);
  if (!box.open) box.show();
  // The name and the rest from QRZ, when chosen in the settings of FT8 and there is a login. Without an answer the QSO can be logged all the same.
  logApi({ do: "books" }).then((state) => { logState = state; return digi?.qrz ? logLookUp(form) : null; }).catch(() => {});
}

// In pieces: the Pi takes 64 kB at a time.
async function logImport(file) {
  const bytes = await file.arrayBuffer();
  let text;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    text = new TextDecoder("windows-1252").decode(bytes);
  }
  const head = text.search(/<eoh>/i), records = text.slice(head < 0 ? 0 : head + 5).split(/<eor>/i), total = { added: 0, double: 0, refused: 0, why: [] };
  for (let i = 0; i < records.length;) {
    let part = "";
    do part += records[i++] + "<EOR>"; while (i < records.length && part.length + records[i].length < 18000);
    const done = await logApi({ do: "import", text: part });
    for (const key of ["added", "double", "refused"]) total[key] += done[key];
    total.why.push(...done.why);
    $("log-done").textContent = `Importing… ${Math.round(i / records.length * 100)} %`;
  }
  return total;
}

addEventListener("DOMContentLoaded", () => {
  const form = $("log-add"), f = form.elements, ask = $("log-qso").querySelector("form"), edit = $("log-edit-qso").querySelector("form");
  logForm(ask.querySelector(".log-fields"), ["callsign", "start", "end", "mhz", "mode", "sent", "received", "locator", "name", "qth", "power", "comment"]);
  const [qsoFields, theirs, mine] = edit.querySelectorAll(".log-fields");
  logForm(qsoFields, ["callsign", "start", "end", "mhz", "band", "mode", "sent", "received", "power", "comment"]);
  logForm(theirs, ["name", "qth", "locator", "country", "dxcc", "cqz", "ituz", "state", "qsl_via"]);
  logForm(mine, ["station", "operator", "my_locator"]);
  for (const one of [form, ask, edit]) logChoices(one);

  $("log-fold").onclick = () => run($("log-fold"), async () => {
    const open = $("log-panel").hidden;
    await logFold(open);
    if (open) {
      $("log-panel").scrollIntoView({ block: "nearest" });
      f.callsign.focus({ preventScroll: true });
    }
    else $("log-fold").blur(); // the space bar is PTT again
  });
  onSubmit(form, async () => {
    const qso = logTake(form);
    const state = await logApi({ do: "add", fields: qso });
    logWipe();
    await logAfter(state, `Logged: ${qso.callsign.toUpperCase()}.`);
    f.callsign.focus();
  });
  let typing = 0;
  for (const one of [form, ask, edit]) one.elements.callsign.addEventListener("input", () => logForget(one));
  f.callsign.oninput = () => {
    clearTimeout(typing);
    typing = setTimeout(() => logWorked().catch(showError), 250);
  };
  // Also when the same callsign was typed once more, which is no "change".
  f.callsign.onchange = f.callsign.onblur = () => {
    if (logState.qrz && form.looked !== f.callsign.value.trim().toUpperCase()) logLookUp(form).catch((error) => { $("log-about").textContent = error.message; });
  };
  f.locator.oninput = logAbout;
  f.mhz.addEventListener("input", () => { $("log-track").checked = false; logAbout(); });
  f.band.addEventListener("change", () => { $("log-track").checked = false; logAbout(); });
  f.mode.onchange = () => { $("log-track").checked = false; f.sent.value = f.received.value = logPlain(f.mode.value); };
  f.date.oninput = f.time.oninput = () => { $("log-track-time").checked = false; };
  $("log-track").onchange = () => logRig(true);
  $("log-wipe").onclick = () => { logWipe(); f.callsign.focus(); };
  $("log-qrz").onclick = () => run($("log-qrz"), () => logLookUp(form, true));

  $("log-choose").onchange = () => run($("log-choose"), async () => { logShowBooks(await logApi({ do: "choose", book: Number($("log-choose").value) })); logWipe(); await logFind(); });
  $("log-new").onclick = () => logBookForm(false);
  $("log-change").onclick = () => { if (logBook().server) run($("log-change"), logSetup); else logBookForm(true); };
  $("log-cancel").onclick = () => { $("log-book").hidden = true; };
  onSubmit($("log-book"), async () => {
    const fields = Object.fromEntries(new FormData($("log-book")));
    logShowBooks(await logApi(logChangingBook ? { do: "change", book: logState.current, fields } : { do: "create", fields }));
    $("log-book").hidden = true;
    logWipe();
    await logFind();
  });
  $("log-remove").onclick = () => {
    const book = logBook();
    // Only what cannot come back asks for more than a click.
    const lost = book.server ? 0 : book.qsos;
    const text = book.server
      ? `Take "${book.name}" off the list? On the server nothing is removed.${book.waiting ? ` But ${book.waiting} ${book.waiting === 1 ? "change" : "changes"} made here did not get there yet, and will be lost.` : ""}`
      : `This removes "${book.name}" ${lost ? `with ${lost} QSOs for good. Export it first if you want to keep them. Type the name of the logbook to go on:` : "from the list. It has no QSOs."}`;
    const name = lost ? prompt(text) : confirm(text) ? book.name : null;
    if (name === null) return;
    run($("log-remove"), async () => {
      const state = await logApi({ do: "remove-book", book: book.id, name });
      $("log-book").hidden = true;
      logShowBooks(state);
      $("log-done").textContent = `Removed from the list: ${book.name}.`;
      logWipe();
      await logFind();
    });
  };
  $("log-import").onchange = () => {
    const [file] = $("log-import").files;
    $("log-import").value = "";
    if (!file) return;
    run($("log-new"), async () => {
      const t = await logImport(file);
      await logAfter(await logApi({ do: "books" }), `Imported ${t.added} QSOs. Already there: ${t.double}. Not usable: ${t.refused}${t.why.length ? ` (${t.why.slice(0, 3).join("; ")})` : ""}.`);
    });
  };
  let searching = 0;
  $("log-search").oninput = () => { clearTimeout(searching); searching = setTimeout(() => logFind().catch(showError), 250); };
  $("log-reset").onclick = () => { $("log-search").value = ""; logSort = "start"; logDown = true; logFind().catch(showError); };
  $("log-more").onclick = () => run($("log-more"), () => logFind(true));
  $("log-edit").onclick = () => logEdit(logPicked);
  $("log-delete").onclick = () => logDelete(logPicked, $("log-delete"));
  $("log-page").onclick = () => open(`https://www.qrz.com/db/${encodeURIComponent(logPicked.callsign)}`, "_blank", "noopener");

  // A dialog shows its own problems: it lies over the page's message.
  const inside = (box, action) => async (event) => {
    event?.preventDefault();
    const problem = box.querySelector(".log-problem"), keys = [...box.querySelectorAll("button")];
    problem.textContent = "";
    for (const key of keys) key.disabled = true;
    try { await action(); } catch (error) { problem.textContent = error.message; } finally { for (const key of box.querySelectorAll("button")) key.disabled = Boolean(key.dataset.off); }
  };
  const editBox = $("log-edit-qso"), qrzBox = $("log-qrz-dialog"), login = qrzBox.querySelector("form");
  edit.onsubmit = inside(editBox, async () => {
    const qso = logTake(edit, edit.qso), state = await logApi({ do: "edit", uid: edit.qso.uid, fields: qso });
    editBox.close();
    await logAfter(state, `Changed: ${qso.callsign.toUpperCase()}.`);
  });
  edit.querySelector(".log-look").onclick = inside(editBox, async () => {
    if (!logState.qrz) throw new Error("Fill in your QRZ login first, under QRZ login.");
    await logLookUp(edit);
  });
  $("log-edit-delete").onclick = () => logDelete(edit.qso, $("log-edit-delete"));
  $("log-edit-cancel").onclick = () => editBox.close();
  $("log-sql").onclick = $("log-sql-first").onclick = logSqlOpen;
  const sqlBox = $("log-sql-dialog"), sql = $("log-sql-form"), server = () => logState.servers.find((s) => s.server === $("log-servers").value);
  const connect = async () => {
    const at = server();
    $("log-sql-books").replaceChildren(rcEl("p", { textContent: `Connecting to ${at.name}…` }));
    let books;
    try { ({ books } = await logApi({ do: "sql-find", server: at.server })); } finally { $("log-sql-books").replaceChildren(); }
    if (!books.length) throw new Error("This account sees no ShackAssistant logbooks on that server.");
    $("log-sql-books").replaceChildren(rcEl("h3", { textContent: `Logbooks on ${at.name}` }), ...books.map((b) => {
      const key = rcEl("button", { type: "button", textContent: b.contest ? "Contest" : "Open" }), used = logBook()?.server === `${at.server}/${b.database}`;
      if (b.contest) key.title = "ShackAssistant hands out the serial numbers of a contest: log in it from there";
      key.onclick = inside(sqlBox, async () => {
        $("log-sql-books").setAttribute("aria-busy", "true");
        try {
          logShowBooks(await logApi({ do: "sql-open", server: at.server, database: b.database }));
        } finally { $("log-sql-books").removeAttribute("aria-busy"); }
        sqlBox.close();
        $("log-book").hidden = true;
        logWipe();
        await logFind();
      });
      key.dataset.off = b.contest ? "1" : "";
      key.disabled = b.contest;
      return rcEl("div", { className: "log-sql-book" }, rcEl("b", { textContent: b.name }), rcEl("span", { textContent: `${used ? "in use · " : ""}${b.station || "no callsign"} · ${b.qsos} QSOs` }), key);
    }));
  };
  $("log-sql-connect").onclick = inside(sqlBox, () => { sql.hidden = true; return connect(); });
  $("log-servers").onchange = () => {
    sql.hidden = true;
    sqlBox.querySelector(".log-problem").textContent = "";
    $("log-sql-books").replaceChildren();
  };
  $("log-sql-new").onclick = () => logServerForm(null);
  $("log-sql-edit").onclick = () => logServerForm(server());
  $("log-sql-back").onclick = () => { sql.hidden = true; sqlBox.querySelector(".log-problem").textContent = ""; };
  sql.onsubmit = inside(sqlBox, async () => {
    const s = sql.elements, had = new Set(logState.servers.map((x) => x.server));
    const state = await logApi({ do: "sql-save", server: sql.server, name: s.name.value, host: s.host.value, port: s.port.value, user: s.user.value, password: s.password.value });
    s.password.value = "";
    logShowBooks(state);
    logServers(sql.server || state.servers.find((x) => !had.has(x.server))?.server);
    sql.hidden = true;
    await connect(); // saved all the same when this does not work
  });
  $("log-sql-forget").onclick = inside(sqlBox, async () => {
    const at = server(), books = logState.books.filter((b) => b.server.split("/")[0] === at.server), waiting = books.reduce((n, b) => n + b.waiting, 0);
    if (!confirm(`Remove ${at.name} and its login from the Pi?${books.length ? ` These logbooks leave the list too: ${books.map((b) => b.name).join(", ")}.` : ""} On the server nothing is removed.${waiting ? ` But ${waiting} ${waiting === 1 ? "change" : "changes"} made here did not get there yet, and will be lost.` : ""}`)) return;
    logShowBooks(await logApi({ do: "sql-forget", server: at.server }));
    sql.hidden = true;
    logServers();
    logWipe();
    await logFind();
    if (!logState.servers.length) logServerForm(null);
  });
  const setupBox = $("log-setup"), setup = setupBox.querySelector("form");
  setup.onsubmit = inside(setupBox, async () => {
    logShowBooks(await logApi({ do: "setup", book: setup.book, fields: logSetupChanged(setup) }));
    for (const input of setup.querySelectorAll("[data-secret]")) input.value = "";
    setupBox.close();
    $("log-done").textContent = "The setup was saved.";
  });
  for (const input of setup.querySelectorAll("[data-secret]")) {
    input.nextElementSibling.onclick = () => {
      input.value = "";
      input.dataset.secret = "gone";
      input.placeholder = "removed when you save";
      input.nextElementSibling.hidden = true;
    };
  }
  $("log-uploads").onclick = () => run($("log-uploads"), async () => {
    await logSetup();
    if (logBook().server) setup.elements.QRZUpload.closest("fieldset").scrollIntoView();
  });
  $("log-up-close").onclick = () => $("log-up-dialog").close();
  $("log-setup-cancel").onclick = () => setupBox.close();
  $("log-sql-cancel").onclick = () => sqlBox.close();
  $("log-qrz-login").onclick = logQrzLogin;
  login.onsubmit = inside(qrzBox, async () => {
    logState = await logApi({ do: "qrz-login", username: login.elements.username.value, password: login.elements.password.value });
    login.elements.password.value = "";
    qrzBox.close();
    $("log-done").textContent = "QRZ accepted the login.";
  });
  $("log-qrz-remove").onclick = inside(qrzBox, async () => {
    logState = await logApi({ do: "qrz-login", username: "", password: "" });
    qrzBox.close();
    $("log-done").textContent = "The QRZ login is removed.";
  });
  $("log-qrz-cancel").onclick = () => { login.elements.password.value = ""; qrzBox.close(); };

  onSubmit(ask, async () => {
    const qso = logTake(ask);
    if (!logByHand) return digiSend({ log: qso }); // the Pi answers with a state without it, and logAsk closes this
    await logApi({ do: "add", fields: qso });
    logChanged(qso.callsign.toUpperCase());
    logByHand = false;
    $("log-qso").close();
  });
  ask.querySelector(".log-look").onclick = (event) => run(event.currentTarget, () => logLookUp(ask, true));
  $("log-qso-no").onclick = () => {
    if (!logByHand) digiSend({ log: null });
    logByHand = false;
    $("log-qso").close();
  };
});

// The page fetches the file itself: Chrome's own downloads refuse the Pi's certificate, also after the operator
// accepted it for the page. This way a refusal is shown as well.
for (const link of document.querySelectorAll("#logbook a[download]")) {
  link.addEventListener("click", async (event) => {
    event.preventDefault();
    showError(null);
    try {
      const response = await fetch(link.href).catch(() => { throw new Error("The Pi does not answer."); });
      if (response.status === 401) show("login");
      if (!response.ok) throw new Error((await response.json()).error);
      const url = URL.createObjectURL(await response.blob());
      rcEl("a", { href: url, download: link.download }).click();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
    } catch (error) {
      showError(error);
    }
  });
}
