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
// More of a QSO, by ADIF's name; those in small letters only ShackAssistant's logbooks have. [label, kind, longest text]
const LOG_MORE = {
  FREQ_RX: ["Freq RX (MHz)", "mhz", 15], BAND_RX: ["Band RX", "band"],
  ARRL_SECT: ["ARRL Sect", "upper", 20], PROP_MODE: ["Propagation", "prop"], SAT_NAME: ["Satellite", "text", 40],
  CONTEST_ID: ["Contest", "text", 60], STX: ["Sent exchange", "text", 40], SRX: ["Rcvd exchange", "text", 40],
  my_location: ["Station location", "text", 80], MY_ARRL_SECT: ["My ARRL Sect", "upper", 20],
  POTA_REF: ["POTA", "upper", 200], WWFF_REF: ["WWFF", "upper", 200], SOTA_REF: ["SOTA", "upper", 200], IOTA: ["IOTA", "upper", 200],
  MY_POTA_REF: ["My POTA", "upper", 200], MY_WWFF_REF: ["My WWFF", "upper", 200], MY_SOTA_REF: ["My SOTA", "upper", 200], MY_IOTA: ["My IOTA", "upper", 200],
  QSL_SENT: ["QSL Sent", "flag"], QSLSDATE: ["Sent Date", "date"], QSL_SENT_VIA: ["Sent Via", "via"],
  QSL_RCVD: ["QSL Received", "flag"], QSLRDATE: ["Received Date", "date"], QSL_RCVD_VIA: ["Received Via", "via"],
  swl_received: ["SWL Received", "flag"], swl_received_date: ["Received Date", "date"], swl_callsign: ["SWL Callsign", "upper", 20],
  LOTW_QSL_SENT: ["LoTW Sent", "flag"], LOTW_QSLSDATE: ["Sent Date", "date"], LOTW_QSL_RCVD: ["LoTW Received", "flag"], LOTW_QSLRDATE: ["Received Date", "date"],
  EQSL_QSL_SENT: ["eQSL Sent", "flag"], EQSL_QSLSDATE: ["Sent Date", "date"], EQSL_QSL_RCVD: ["eQSL Received", "flag"], EQSL_QSLRDATE: ["Received Date", "date"],
  EQSL_AG: ["eQSL AG", "ag"], transmitter: ["Transmitter", "text", 40], station_name: ["Station", "text", 40], radio_nr: ["Radio", "text", 10],
};
const LOG_LISTS = {
  flag: { Y: "Yes", N: "No", R: "Requested", Q: "Queued", I: "Invalid", V: "Verified" }, ag: { Y: "Yes", N: "No", U: "Unknown" },
  via: { B: "Bureau", D: "Direct", E: "Electronic", M: "Manager" },
  prop: Object.fromEntries("AS AUE AUR BS ECH EME ES FAI F2 GWAVE INTERNET ION IRL LOS MS RPT RS SAT TEP TR".split(" ").map((p) => [p, p])),
};
// The date that goes with what was sent or received.
const LOG_DATES = { QSL_SENT: "QSLSDATE", QSL_RCVD: "QSLRDATE", swl_received: "swl_received_date", LOTW_QSL_SENT: "LOTW_QSLSDATE", LOTW_QSL_RCVD: "LOTW_QSLRDATE",
  EQSL_QSL_SENT: "EQSL_QSLSDATE", EQSL_QSL_RCVD: "EQSL_QSLRDATE" };
// The groups of Edit QSO and Bulk Edit, left and right, as in ShackAssistant. What follows ">" is in Bulk Edit only, what follows "<" in Edit QSO only.
const LOG_GROUPS = [[
  ["QSO", "<callsign <start <end mhz band mode sent received power FREQ_RX BAND_RX comment"],
  ["Worked station", "name qth locator country dxcc cqz ituz state ARRL_SECT"],
  ["Propagation and contest", "PROP_MODE SAT_NAME CONTEST_ID STX SRX >transmitter >station_name >radio_nr"],
  ["My station", "station operator my_locator my_location MY_ARRL_SECT"],
], [
  ["Parks and islands", "POTA_REF WWFF_REF SOTA_REF IOTA MY_POTA_REF MY_WWFF_REF MY_SOTA_REF MY_IOTA"],
  ["QSL card", "QSL_SENT QSLSDATE QSL_SENT_VIA qsl_via QSL_RCVD QSLRDATE QSL_RCVD_VIA"],
  ["SWL", "swl_received swl_received_date swl_callsign"],
  ["LoTW", "LOTW_QSL_SENT LOTW_QSLSDATE LOTW_QSL_RCVD LOTW_QSLRDATE"],
  ["eQSL", "EQSL_QSL_SENT EQSL_QSLSDATE EQSL_QSL_RCVD EQSL_QSLRDATE EQSL_AG"],
]];
const LOG_BROAD = ["callsign", "start", "end", "comment", "name", "qth"];
const LOG_COLUMNS = [ // heading, field to sort by, text. These are there until the operator chooses others.
  ["Date", "start", (q) => q.start.slice(0, 10)], ["Time", "start", (q) => q.start.slice(11)], ["Callsign", "callsign"], ["Name", "name"],
  ["Country", "country"], ["CQZ", "cqz"], ["ITUZ", "ituz"], ["Mode", "mode", (q) => logMode(q.mode, q.submode)], ["Band", "band"],
  ["Frequency", "freq", (q) => (q.freq ? (Number(q.freq) / 1e6).toFixed(3) : "")], ["Sent", "sent"], ["Received", "received"], ["Locator", "locator"],
  ["QTH", "qth"], ["Station Callsign", "station"], ["Operator Callsign", "operator"], ["QSL Via", "qsl_via"], ["Comment", "comment"],
];
const LOG_MORE_COLUMNS = [ // the others to choose from, the dates with what they belong to
  ["State", "state"], ["End Time", "end", (q) => q.end.slice(11)], ["Submode", "submode"], ["Power", "power"], ["DXCC", "dxcc"], ["Station Locator", "my_locator"],
  ...Object.entries(LOG_MORE).map(([tag, [label, kind]]) => {
    const of = Object.keys(LOG_DATES).find((one) => LOG_DATES[one] === tag) ?? { QSL_SENT_VIA: "QSL_SENT", QSL_RCVD_VIA: "QSL_RCVD" }[tag];
    return [of ? `${LOG_MORE[of][0]} ${kind === "via" ? "Via" : "Date"}` : label, tag, (q) => LOG_LISTS[kind]?.[q.more[tag]] ?? q.more[tag] ?? ""];
  }),
];
const LOG_ALL_COLUMNS = [...LOG_COLUMNS, ...LOG_MORE_COLUMNS], LOG_COLUMNS_KEY = "piscu-log-columns";
let logColumns = LOG_COLUMNS; // the ones that are shown, in this order; kept per browser, by their headings
try {
  const kept = (JSON.parse(localStorage.getItem(LOG_COLUMNS_KEY)) ?? []).map((title) => LOG_ALL_COLUMNS.find((c) => c[0] === title)).filter(Boolean);
  if (kept.length) logColumns = kept;
} catch { /* private mode, or not ours */ }
// What the operator chooses, as ADIF's mode and submode.
const LOG_MODES = {
  USB: ["SSB", "USB"], LSB: ["SSB", "LSB"], CW: ["CW", ""], FM: ["FM", ""], AM: ["AM", ""], RTTY: ["RTTY", ""], PSK31: ["PSK", "PSK31"],
  FT8: ["FT8", ""], FT4: ["MFSK", "FT4"], SSTV: ["SSTV", ""], "D-STAR": ["DIGITALVOICE", "DSTAR"], DMR: ["DIGITALVOICE", "DMR"], C4FM: ["DIGITALVOICE", "C4FM"],
};
const LOG_BANDS = [["160m", 1.8, 2], ["80m", 3.5, 4], ["60m", 5.06, 5.45], ["40m", 7, 7.3], ["30m", 10.1, 10.15], ["20m", 14, 14.35], ["17m", 18.068, 18.168],
  ["15m", 21, 21.45], ["12m", 24.89, 24.99], ["10m", 28, 29.7], ["6m", 50, 54], ["4m", 70, 71], ["2m", 144, 148], ["70cm", 420, 450], ["23cm", 1240, 1300], ["13cm", 2300, 2450], ["3cm", 10000, 10500]];
const logBand = (mhz) => LOG_BANDS.find(([, low, high]) => mhz >= low && mhz <= high)?.[0] ?? "";
const logMode = (mode, submode) => Object.keys(LOG_MODES).find((k) => LOG_MODES[k][0] === mode && LOG_MODES[k][1] === submode) ?? (submode || mode);
let logState = { books: [], current: null, qrz: "", servers: [], formats: [], link: { state: "" }, news: 0, uploads: [] };
const LOG_LACKS = ["end", "qth", "power"]; // no place for these in ShackAssistant's logbooks
let logChangingBook = false; // the logbook form changes one, instead of making one
let logMakeAt = null; // the server to make it on, null for here
let logQsos = [], logChosen = new Set(), logFrom = null; // the uids that are chosen, and where a row of them begins
let logSort = "start", logDown = true;

const logApi = (body) => api("logbook", body);
const logBook = () => logState.books.find((b) => b.id === logState.current);
const logNow = () => new Date().toISOString().slice(0, 19).replace("T", " ");
const logRadioOnly = (mode) => mode.startsWith("DATA-"); // what the radio is set to, not what was sent: no logbook knows it
const logPlain = (mode) => (["CW", "RTTY", "PSK31"].includes(mode) ? "599" : ["FT8", "FT4"].includes(mode) || logRadioOnly(mode) ? "" : "59");
const logMhz = (text) => Number(text.trim().replace(",", "."));

function logForm(place, names) {
  for (const name of names) {
    const [label, props] = LOG_FIELDS[name];
    const input = name === "mode" || name === "band" ? rcEl("select", { name }) : rcEl("input", { name, autocomplete: "off", spellcheck: false, ...props });
    place.append(rcEl("label", {}, `${label} `, input));
  }
}
function logMoreInput(name) {
  const [, kind, maxLength] = LOG_MORE[name];
  if (kind === "date") return rcEl("input", { name, type: "date" });
  if (kind in LOG_LISTS || kind === "band") {
    const list = LOG_LISTS[kind] ?? Object.fromEntries(LOG_BANDS.map(([band]) => [band, band]));
    return rcEl("select", { name }, new Option("", ""), ...Object.entries(list).map(([value, text]) => new Option(text, value)));
  }
  return rcEl("input", { name, autocomplete: "off", spellcheck: false, maxLength, className: kind === "upper" ? "upper" : "", inputMode: kind === "mhz" ? "decimal" : "text" });
}

// Draws the groups in Edit QSO, or in Bulk Edit with a tick at every field.
function logGroups(form, bulk) {
  form.querySelector(".log-halves").append(...LOG_GROUPS.map((half) => rcEl("div", {}, ...half.map(([title, names]) => {
    const fields = rcEl("div", { className: "log-fields" });
    for (const word of names.split(" ")) {
      const name = word.replace(/[<>]/, "");
      if (word.startsWith(bulk ? "<" : ">")) continue;
      const [label, props] = LOG_FIELDS[name] ?? LOG_MORE[name];
      const input = name in LOG_MORE ? logMoreInput(name) : rcEl(["mode", "band"].includes(name) ? "select" : "input", { name, ...(["mode", "band"].includes(name) ? {} : { autocomplete: "off", spellcheck: false, ...props }) });
      input.classList.toggle("upper", input.classList.contains("upper") || name === "qsl_via");
      let field;
      if (bulk) {
        const tick = rcEl("input", { type: "checkbox" });
        tick.dataset.field = name;
        input.setAttribute("aria-label", label);
        input.addEventListener("input", () => { tick.checked = true; });
        field = rcEl("div", {}, rcEl("label", {}, tick, label), input);
      } else field = rcEl("label", {}, label, input);
      field.classList.add("log-field");
      field.classList.toggle("log-wide", LOG_BROAD.includes(name) && !(bulk && name !== "comment"));
      field.dataset.field = name;
      fields.append(field);
    }
    return rcEl("fieldset", {}, rcEl("legend", { textContent: title }), fields);
  }))));
  for (const [name, date] of Object.entries(LOG_DATES)) {
    form.elements[name].addEventListener("change", () => {
      const field = form.elements[date], value = form.elements[name].value, was = field.value;
      if (value === "Y") field.value ||= new Date().toISOString().slice(0, 10);
      else if (value !== "V") field.value = "";
      if (bulk && (value === "Y" || value === "N" || field.value !== was)) field.dispatchEvent(new Event("input"));
    });
  }
}
// Only what this kind of logbook has.
function logFits(form) {
  const server = Boolean(logBook()?.server);
  for (const group of form.querySelectorAll(".log-halves fieldset")) {
    let some = false;
    for (const field of group.querySelectorAll(".log-field")) {
      const name = field.dataset.field;
      field.hidden = server ? LOG_LACKS.includes(name) : name in LOG_MORE && name === name.toLowerCase();
      some ||= !field.hidden;
    }
    group.hidden = !some;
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
      if (logRadioOnly(text)) throw new Error(`Choose the mode used: ${text} is no log mode.`);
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
  const [mode, submode] = data ? [{ USB: "DATA-U", LSB: "DATA-L", FM: "DATA-FM" }[key], ""] : LOG_MODES[key === "PSK" ? "PSK31" : key] ?? ["SSB", "USB"];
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
    if (by) throw new Error("Fill in your QRZ login first: under the gear, Logbook settings.");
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
let logSeen = null; // the QSOs with the stations that begin with what is filled in; "same": with that very station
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
  const same = logSeen?.filter((q) => q.same);
  if (logSeen && (same.length || !logSeen.length)) { // nothing yet while others begin like this
    const band = f.band.value, here = same.some((q) => q.band === band);
    spans.push(rcEl("span", { className: here ? "" : "new", textContent: !same.length ? "New station" : here ? `Worked before on ${band}` : `New on ${band || "this band"}` }));
  }
  $("log-about").replaceChildren(...spans);
}

// Runs along while the callsign is typed.
async function logWorked() {
  const call = $("log-add").elements.callsign.value.trim();
  const found = call.length > 1 ? (await logApi({ do: "before", callsign: call })).qsos : null;
  if ($("log-add").elements.callsign.value.trim() !== call) return;
  logSeen = found;
  $("log-before").replaceChildren(...(found ?? []).map((q) => rcEl("tr", { className: q.same ? "same" : "" }, ...[q.callsign, q.start.slice(0, 10), q.start.slice(11, 16), q.band, logMode(q.mode, q.submode)].map((textContent) => rcEl("td", { textContent })))));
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

// In the panel itself: the top of the page is out of sight there.
function logSay(text, bad = false) {
  $("log-said").textContent = text;
  $("log-said").classList.toggle("bad", bad);
}

// The panel is under the radio's controls, folded in until somebody wants to log.
const logFolded = () => $("radio").hidden || $("log-panel").hidden;

async function logFold(open) {
  $("log-panel").hidden = !open;
  $("log-fold").setAttribute("aria-expanded", open);
  if (!open) return;
  logSay("");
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
  $("log-name").textContent = book ? `${book.name} (${book.station})` : "";
  $("log-all").hidden = $("log-add").hidden = !book;
  $("log-none").hidden = Boolean(book);
  $("log-station").textContent = book?.station ?? "";
  $("log-operator").textContent = book ? book.operator || book.station : "";
  $("log-locator").textContent = book?.locator || "–";
  for (const box of ["log-edit-qso", "log-bulk"]) logFits($(box).querySelector("form"));
  for (const form of [$("log-add"), $("log-qso").querySelector("form")]) {
    for (const name of LOG_LACKS) if (form.elements[name]) form.elements[name].closest("label").hidden = Boolean(book?.server);
  }
  logShowLink();
  logShowUps();
  if (!book) logBookForm(false);
}

// One line for each service with something waiting or a problem.
function logShowUps() {
  $("log-ups").replaceChildren(...logState.uploads.filter((u) => u.waiting || u.refused || u.why).map((u) => {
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
    if (u.refused || (u.waiting && stuck)) key("Skip", "upload-skip", `Do not send ${parts.join(" and ")} to ${u.name}?`);
    const why = rcEl("a", { href: "#logs", textContent: "Log" });
    why.onclick = () => { logsLog = "uploads"; };
    line.append(why);
    return line;
  }));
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

// A dialog shows its own problems: it lies over the page's message.
const logInside = (box, action) => async (event) => {
  event?.preventDefault();
  const problem = box.querySelector(".log-problem");
  problem.textContent = "";
  for (const key of box.querySelectorAll("button")) key.disabled = true;
  try { await action(); } catch (error) { problem.textContent = error.message; } finally { for (const key of box.querySelectorAll("button")) key.disabled = Boolean(key.dataset.off); }
};

// Another logbook comes into use, by a request that answers with the new state.
async function logSwitch(body) {
  logChosen.clear();
  logShowBooks(await logApi(body));
  $("log-book").hidden = Boolean(logBook());
  logWipe();
  await logFind();
}

async function logRemove(book) {
  // Only what cannot come back asks for more than a click.
  const lost = book.server ? 0 : book.qsos;
  const text = book.server
    ? `Remove the copy of "${book.name}" from the Pi? On the server nothing is removed.${book.waiting ? ` But ${book.waiting} ${book.waiting === 1 ? "change" : "changes"} made here did not get there yet, and will be lost.` : ""}`
    : `This removes "${book.name}" ${lost ? `with ${lost} QSOs for good. Export it first if you want to keep them. Type the name of the logbook to go on:` : "from the Pi. It has no QSOs."}`;
  const name = lost ? prompt(text) : confirm(text) ? book.name : null;
  if (name === null) return;
  await logSwitch({ do: "remove-book", book: book.id, name });
  $("log-done").textContent = `Removed: ${book.name}.`;
}

// A row of a dialog: a logbook with what can be done with it.
function logBookRow(box, one, used, open, more) {
  const key = rcEl("button", { type: "button", textContent: one.contest ? "Contest" : "Open" });
  if (one.contest) key.title = "ShackAssistant hands out the serial numbers of a contest: log in it from there";
  key.dataset.off = one.contest ? "1" : "";
  key.disabled = Boolean(one.contest);
  key.onclick = logInside(box, async () => { await logSwitch(open); box.close(); });
  return rcEl("div", { className: "log-sql-book" }, rcEl("b", { textContent: one.name }),
    rcEl("span", { textContent: [used && "in use", one.note, one.station || "no callsign", `${one.qsos} QSOs`].filter(Boolean).join(" · ") }), key, ...(more ? [more] : []));
}

function logRemoveKey(box, book, after) {
  const key = rcEl("button", { type: "button", textContent: book.server ? "Remove copy" : "Remove" });
  if (book.server) key.title = "Only the copy on the Pi goes, the logbook stays on the server";
  key.onclick = logInside(box, async () => { await logRemove(book); if (logBook()) after(); else box.close(); });
  return key;
}

function logLoadDraw() {
  const box = $("log-load-dialog"), books = logState.books.filter((b) => !b.server);
  $("log-load-books").replaceChildren(...(books.length ? books.map((b) => logBookRow(box, b, b.id === logState.current, { do: "choose", book: b.id }, logRemoveKey(box, b, logLoadDraw)))
    : [rcEl("p", { textContent: "There is no logbook on this Pi yet." })]));
}

function logLoadOpen() {
  $("log-load-dialog").querySelector(".log-problem").textContent = "";
  logLoadDraw();
  $("log-load-dialog").showModal();
}

// The logbooks on all the servers, each under its server. Of those that were opened before the Pi has a copy: they open
// without the server too.
function logSqlDraw(part, at, found, problem) { // found is null while connecting, and when the server did not answer
  const box = $("log-sql-dialog"), kept = logState.books.filter((b) => b.server.split("/")[0] === at.server);
  const copy = (database) => kept.find((b) => b.server === `${at.server}/${database}`), again = () => logSqlDraw(part, at, found, problem);
  const rows = (found ?? []).map((b) => {
    const mine = copy(b.database);
    return logBookRow(box, b, mine && mine.id === logState.current, { do: "sql-open", server: at.server, database: b.database }, mine && logRemoveKey(box, mine, again));
  });
  const lost = kept.filter((b) => !found?.some((one) => copy(one.database) === b)).map((b) =>
    logBookRow(box, { ...b, note: found ? "not on the server any more" : "copy on the Pi" }, b.id === logState.current, { do: "choose", book: b.id }, logRemoveKey(box, b, again)));
  const make = rcEl("button", { type: "button", textContent: "New logbook…" });
  make.onclick = () => { box.close(); logBookForm(false, at); };
  make.setAttribute("aria-label", `New logbook on ${at.name}`);
  make.dataset.off = found ? "" : "1";
  make.disabled = !found;
  const said = problem ?? (!found ? "Connecting…" : !found.length ? "This account sees no logbooks there yet." : "");
  part.replaceChildren(
    rcEl("div", { className: "log-sql-head" }, rcEl("h3", { textContent: at.name }), rcEl("span", { textContent: `${at.user}@${at.host}${at.port === 3306 ? "" : `:${at.port}`}` }), make),
    ...(said ? [rcEl("p", { className: problem ? "log-problem" : "", textContent: said })] : []), ...rows, ...lost);
}

let logSqlAsked = 0; // the latest round: an older answer that comes later is not shown

function logSqlFind() {
  const mine = ++logSqlAsked;
  $("log-sql-dialog").querySelector(".log-problem").textContent = "";
  $("log-sql-books").replaceChildren(...(logState.servers.length ? logState.servers.map((at) => {
    const part = rcEl("section", { className: "log-sql-part" });
    logSqlDraw(part, at, null);
    logApi({ do: "sql-find", server: at.server }).then(({ books }) => [books], (error) => [null, error.message])
      .then(([books, problem]) => { if (mine === logSqlAsked) logSqlDraw(part, at, books, problem); });
    return part;
  }) : [rcEl("p", { textContent: "There is no server yet: add yours under Server settings." })]));
}

function logSqlOpen() {
  $("log-sql-again").hidden = !logState.servers.length;
  logSqlFind();
  $("log-sql-dialog").showModal();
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
      input.closest(".log-secret").lastElementChild.hidden = !value;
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

function logBookForm(change, server = null) {
  const book = logBook(), form = $("log-book");
  logMakeAt = server;
  logChangingBook = change;
  $("log-book-title").textContent = change ? "Station Setup" : server ? `New network logbook on ${server.name}` : book ? "New logbook" : "Make your first logbook";
  for (const name of ["name", "station", "locator", "operator"]) form.elements[name].value = change || name !== "name" ? book?.[name] ?? "" : "";
  $("log-first").hidden = Boolean(book || server);
  $("log-cancel").hidden = !book && !server;
  // One on a server needs a location too, and can start with our QSOs.
  $("log-place").hidden = $("log-shared").hidden = form.elements.location.disabled = !server;
  form.elements.locator.required = Boolean(server);
  $("log-take").hidden = !server || !book?.qsos || Boolean(book.server);
  form.elements.location.value = book?.location ?? "";
  form.elements.take.checked = false;
  $("log-take").querySelector("span").textContent = book ? `Take the ${book.qsos} QSOs of "${book.name}" along; that logbook stays as it is` : "";
  form.hidden = false;
  if (book || server) form.elements.name.focus();
}

function logHeads() {
  const all = rcEl("input", { type: "checkbox", title: "Choose all" });
  all.setAttribute("aria-label", "Choose all QSOs");
  all.onclick = () => { if (all.checked) logChooseAll().catch(showError); else logChoose([]); };
  $("log-heads").replaceChildren(rcEl("th", { className: "log-tick" }, all), ...logColumns.map(([title, field]) => {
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

// Customize Layout, as in ShackAssistant: which columns there are, and in what order.
function logLayout() {
  const box = $("log-layout"), [free, shown] = [$("log-layout-free"), $("log-layout-shown")];
  const fill = (columns) => {
    shown.replaceChildren(...columns.map(([title]) => new Option(title)));
    free.replaceChildren(...LOG_ALL_COLUMNS.filter((c) => !columns.includes(c)).map(([title]) => new Option(title)));
    keys();
  };
  const keys = () => {
    const at = [...shown.options].map((o) => o.selected), any = at.includes(true);
    $("log-layout-add").disabled = !free.selectedOptions.length;
    $("log-layout-take").disabled = !any;
    $("log-layout-up").disabled = !any || at[0];
    $("log-layout-down").disabled = !any || at.at(-1);
    $("log-layout-all").disabled = !free.options.length;
    $("log-layout-none").disabled = $("log-layout-apply").disabled = !shown.options.length;
  };
  const move = (from, to, which) => {
    for (const o of to.options) o.selected = false;
    to.append(...which);
    for (const o of which) o.selected = true;
    which.at(-1)?.scrollIntoView({ block: "nearest" });
    keys();
  };
  const shift = (down) => {
    const chosen = [...shown.selectedOptions];
    for (const o of down ? chosen.reverse() : chosen) if (down) o.nextSibling.after(o); else o.previousSibling.before(o);
    chosen[0].scrollIntoView({ block: "nearest" });
    keys();
  };
  free.onchange = shown.onchange = keys;
  $("log-layout-add").onclick = free.ondblclick = () => move(free, shown, [...free.selectedOptions]);
  $("log-layout-take").onclick = shown.ondblclick = () => move(shown, free, [...shown.selectedOptions]);
  $("log-layout-all").onclick = () => move(free, shown, [...free.options]);
  $("log-layout-none").onclick = () => move(shown, free, [...shown.options]);
  $("log-layout-up").onclick = () => shift(false);
  $("log-layout-down").onclick = () => shift(true);
  $("log-layout-reset").onclick = () => fill(LOG_COLUMNS);
  $("log-layout-cancel").onclick = () => box.close();
  $("log-layout-apply").onclick = () => {
    const titles = [...shown.options].map((o) => o.text);
    logColumns = titles.map((title) => LOG_ALL_COLUMNS.find((c) => c[0] === title));
    try {
      if (titles.join() === LOG_COLUMNS.map(([title]) => title).join()) localStorage.removeItem(LOG_COLUMNS_KEY);
      else localStorage.setItem(LOG_COLUMNS_KEY, JSON.stringify(titles));
    } catch { /* only for now */ }
    box.close();
    logRows();
  };
  fill(logColumns);
  box.showModal();
}

// Chooses these QSOs, and no others.
function logChoose(uids) {
  logChosen = new Set(uids);
  logDrawChosen();
}
function logDrawChosen() {
  const n = logChosen.size, all = $("log-heads").querySelector("input");
  [...$("log-rows").children].forEach((row, i) => {
    const on = logChosen.has(logQsos[i].uid);
    row.classList.toggle("picked", on);
    row.setAttribute("aria-selected", on);
    row.firstChild.firstChild.checked = on;
  });
  if (all) {
    all.checked = n > 0 && logQsos.every((q) => logChosen.has(q.uid));
    all.indeterminate = n > 0 && !all.checked;
  }
  $("log-chosen").textContent = n > 1 ? `${n} chosen` : "";
  $("log-edit").textContent = n > 1 ? `Bulk Edit (${n})` : "Edit QSO";
  $("log-delete").textContent = n > 1 ? `Delete ${n} QSOs` : "Delete QSO";
  for (const id of ["log-edit", "log-delete"]) $(id).disabled = !n;
  $("log-page").disabled = !logOne();
}
// The one that is chosen, if it is one.
const logOne = () => (logChosen.size === 1 ? logQsos.find((q) => logChosen.has(q.uid)) ?? null : null);
// All that the search leaves, also what is not in the page yet.
async function logChooseAll() {
  logChoose((await logApi({ do: "uids", text: $("log-search").value })).uids);
}
// As in Windows: Ctrl for one more or less, Shift for all from the one before.
function logClick(event, qso) {
  const uid = qso.uid, tick = event.target.closest(".log-tick"), from = logQsos.findIndex((q) => q.uid === logFrom), to = logQsos.indexOf(qso);
  if (event.shiftKey && from >= 0) {
    const row = logQsos.slice(Math.min(from, to), Math.max(from, to) + 1).map((q) => q.uid);
    logChoose(event.ctrlKey || event.metaKey || tick ? [...logChosen, ...row] : row);
    return;
  }
  logFrom = uid;
  if (!tick && !event.ctrlKey && !event.metaKey) return logChoose([uid]);
  if (!logChosen.delete(uid)) logChosen.add(uid);
  logDrawChosen();
}

async function logFind(more = false) {
  if (logState.current === null) return;
  const text = $("log-search").value;
  const found = await logApi({ do: "find", text, offset: more ? logQsos.length : 0, sort: logSort, down: logDown });
  logQsos = more ? [...logQsos, ...found.qsos] : found.qsos;
  $("log-total").textContent = text ? `${found.count} QSOs found` : `Total of ${found.count} QSOs in logbook`;
  $("log-more").hidden = logQsos.length >= found.count;
  logRows();
}
function logRows() {
  logHeads();
  $("log-rows").replaceChildren(...logQsos.map((q) => {
    const tick = rcEl("input", { type: "checkbox" });
    tick.setAttribute("aria-label", `${q.callsign}, ${q.start}`);
    const row = rcEl("tr", {}, rcEl("td", { className: "log-tick" }, tick), ...logColumns.map(([, field, text_]) => rcEl("td", { className: field === "comment" ? "log-long" : "", textContent: text_ ? text_(q) : q[field] })));
    row.onmousedown = (event) => { if (event.shiftKey) event.preventDefault(); }; // no text gets selected
    row.onclick = (event) => logClick(event, q);
    row.ondblclick = (event) => { if (!event.target.closest(".log-tick") && !event.ctrlKey && !event.shiftKey) logEdit(q); };
    return row;
  }));
  logDrawChosen();
}

async function logAfter(state, text) {
  logShowBooks(state);
  logSay($("log-done").textContent = text);
  await logFind();
  await logWorked();
}

function logEdit(qso) {
  const box = $("log-edit-qso"), form = box.querySelector("form");
  form.qso = qso;
  logForget(form);
  logPut(form, qso);
  for (const name of Object.keys(LOG_MORE)) {
    const input = form.elements[name], value = qso.more[name] ?? "";
    if (input?.tagName === "SELECT") logPick(input, value); // also a value that is not in the list
    else if (input) input.value = value;
  }
  form.was = logMoreNow(form);
  box.querySelector(".log-problem").textContent = "";
  box.showModal();
  box.scrollTop = 0;
}
const logMoreNow = (form) => Object.fromEntries(Object.keys(LOG_MORE).filter((name) => form.elements[name]).map((name) => [name, form.elements[name].value.trim()]));

// Asks the Pi to do something with many QSOs, in pieces of what it takes in one request.
async function logMany(uids, body) {
  let state;
  for (let i = 0; i < uids.length; i += 1000) {
    try { state = await logApi({ ...body, uids: uids.slice(i, i + 1000) }); } catch (error) {
      throw i ? new Error(`The first ${i} are done, the others not: ${error.message}`) : error;
    }
  }
  return state;
}

async function logDelete(uids, key) {
  const one = uids.length === 1 && logQsos.find((q) => q.uid === uids[0]);
  if (!confirm(one ? `Delete the QSO with ${one.callsign} of ${one.start} UTC?` : `Delete ${uids.length} QSOs? This cannot be undone.`)) return;
  await run(key, async () => {
    const state = await logMany(uids, { do: "remove" });
    if ($("log-edit-qso").open) $("log-edit-qso").close();
    logChosen.clear();
    await logAfter(state, `Deleted: ${one ? one.callsign : `${uids.length} QSOs`}.`);
  });
}

const logCount = (n) => (n === 1 ? "1 QSO" : `${n} QSOs`);

// ------------------------------------------------------- the right mouse button
let logFilling = false; // QRZ is being asked for a row of QSOs

function logBulk() {
  const box = $("log-bulk"), form = box.querySelector("form");
  form.reset();
  form.uids = [...logChosen];
  $("log-bulk-title").textContent = `Bulk Edit: ${logCount(form.uids.length)}`;
  box.querySelector(".log-problem").textContent = "";
  box.showModal();
  box.scrollTop = 0;
}

// A card came or went: as "Quick Confirm" in ShackAssistant. Without ``via`` it is taken back.
async function logConfirm(way, via) {
  const uids = [...logChosen], [flag, date, by] = way === "Sent" ? ["QSL_SENT", "QSLSDATE", "QSL_SENT_VIA"] : ["QSL_RCVD", "QSLRDATE", "QSL_RCVD_VIA"];
  if (uids.length > 10 && !confirm(`${via ? `Mark ${logCount(uids.length)} as QSL ${way}, ${LOG_LISTS.via[via]}` : `Clear QSL ${way} of ${logCount(uids.length)}`}? This cannot be undone.`)) return;
  const more = { [flag]: via ? "Y" : "N", [date]: via ? logNow().slice(0, 10) : "", [by]: via };
  await logAfter(await logMany(uids, { do: "edit", fields: { more } }), `QSL ${way} ${via ? `via ${LOG_LISTS.via[via]}` : "cleared"}: ${logCount(uids.length)}.`);
}

// Fills in what is known of the callsigns: "dxcc" from the Pi's own list, "name" and "station" from QRZ, a few at a time.
async function logFill(what, label) {
  const uids = [...logChosen], piece = what === "dxcc" ? 1000 : 5;
  if (uids.length > 10 && !confirm(`${label} of ${logCount(uids.length)}? This writes over what is there.`)) return;
  let filled = 0, i = 0;
  const stop = rcEl("button", { type: "button", textContent: "Stop", onclick: () => { logFilling = false; } });
  logFilling = true;
  try {
    for (; i < uids.length && logFilling; i += piece) {
      if (uids.length > piece) $("log-done").replaceChildren(`${label}: ${i} of ${uids.length}`, stop);
      filled += (await logApi({ do: "fill", what, uids: uids.slice(i, i + piece) })).filled;
    }
  } finally {
    logFilling = false;
    const done = Math.min(i, uids.length);
    await logAfter(await logApi({ do: "books" }), `${label}: ${filled} of ${done} updated.${done < uids.length ? ` Stopped, ${uids.length - done} not done.` : ""}`);
  }
}

async function logUpload(service, name) {
  const uids = [...logChosen];
  if (!confirm(`Send ${logCount(uids.length)} to ${name}?${uids.length > 12 ? ` They go one by one, in about ${Math.ceil(uids.length / 12)} minutes.` : ""}`)) return;
  await logAfter(await logMany(uids, { do: "upload", service }), `On the way to ${name}: ${logCount(uids.length)}.`);
}

function logSwl() {
  const box = $("log-swl"), form = box.querySelector("form");
  form.reset();
  form.uids = [...logChosen];
  form.elements.swl_received_date.value = logNow().slice(0, 10);
  box.querySelector(".log-problem").textContent = "";
  box.showModal();
}

// The menu as in ShackAssistant, with what the Pi can do: a heading, null for a line, or [text, action, off]; a list of these as the action is a menu of its own.
function logContextItems() {
  const one = logOne(), confirmed = (way) => [...Object.entries(LOG_LISTS.via).map(([via, text]) => [text, () => logConfirm(way, via)]), null, ["Clear", () => logConfirm(way, "")]];
  const ups = logState.uploads.filter((u) => u.on);
  const fill = (what, label) => [label, () => logFill(what, label), logFilling];
  return [
    ["Open QRZ Page", () => $("log-page").click(), !one],
    "QSO Confirmation", ["Quick Confirm Received", confirmed("Received")], ["Quick Confirm Sent", confirmed("Sent")],
    ...(logBook()?.server ? [["SWL Card Received…", logSwl]] : []),
    "Update QSO info", fill("dxcc", "Update DXCC Information"),
    ...(logState.qrz ? [fill("name", "Update Name with QRZ Lookup"), fill("station", "Update Station with QRZ Lookup")] : []),
    ...(ups.length ? ["Upload QSO(s)", ...ups.map((u) => [`Upload to ${u.name}`, () => logUpload(u.service, u.name)])] : []),
    "QSO(s) Handling", ["Edit QSO", () => logEdit(one), !one], ["Bulk Edit", logBulk], ["Export to ADIF…", () => logExportOpen([...logChosen])], null,
    [logChosen.size > 1 ? `Delete ${logChosen.size} QSOs` : "Delete QSO", () => $("log-delete").click()],
  ];
}
function logContextShut() {
  $("log-context").hidden = $("log-context-more").hidden = true;
}
// Puts a menu on the screen, at a point or else on its other side.
function logContextPut(menu, x, y, left = x) {
  menu.hidden = false;
  menu.scrollTop = 0;
  const { width, height } = menu.getBoundingClientRect();
  menu.style.left = `${Math.max(4, x + width > innerWidth - 4 ? left - width : x)}px`;
  menu.style.top = `${Math.max(4, Math.min(y, innerHeight - height - 4))}px`;
}
function logContextFill(menu, items) {
  menu.replaceChildren(...items.map((item) => {
    if (!item) return rcEl("hr");
    if (typeof item === "string") return rcEl("h3", { textContent: item });
    const [text, action, off] = item, button = rcEl("button", { type: "button", textContent: text, disabled: Boolean(off) }), more = $("log-context-more");
    button.setAttribute("role", "menuitem");
    const open = () => {
      const at = button.getBoundingClientRect();
      logContextFill(more, action);
      button.setAttribute("aria-expanded", "true");
      logContextPut(more, at.right - 2, at.top, at.left + 2);
    };
    if (Array.isArray(action)) {
      button.setAttribute("aria-haspopup", "menu");
      button.onclick = (event) => { open(); if (!event.detail) more.querySelector("button").focus(); };
    } else button.onclick = () => { logContextShut(); showError(null); Promise.resolve(action()).catch(showError); };
    if (menu !== more) button.onpointerenter = (event) => {
      if (event.pointerType !== "mouse") return;
      for (const other of menu.querySelectorAll("[aria-expanded]")) other.removeAttribute("aria-expanded");
      more.hidden = true;
      if (Array.isArray(action)) open();
    };
    return button;
  }));
}
function logContextStart() {
  const menu = $("log-context"), more = $("log-context-more"), table = $("log-rows").closest(".log-table");
  table.oncontextmenu = (event) => {
    const row = event.target.closest("#log-rows tr"), keyboard = !row && event.target === table;
    if (!row && !(keyboard && logChosen.size)) return;
    event.preventDefault();
    if (row) {
      const { uid } = logQsos[[...$("log-rows").children].indexOf(row)];
      if (!logChosen.has(uid)) { logFrom = uid; logChoose([uid]); }
    }
    logContextShut();
    logContextFill(menu, logContextItems());
    const at = table.getBoundingClientRect();
    logContextPut(menu, keyboard ? at.left + 40 : event.clientX, keyboard ? at.top + 40 : event.clientY);
    menu.querySelector("button:enabled").focus({ preventScroll: true });
  };
  for (const box of [menu, more]) {
    box.oncontextmenu = (event) => event.preventDefault();
    box.onkeydown = (event) => {
      const keys = [...box.querySelectorAll("button:enabled")], at = keys.indexOf(document.activeElement);
      const back = box === more && (event.key === "ArrowLeft" || event.key === "Escape");
      if (event.key === "ArrowDown" || event.key === "ArrowUp") keys[(at + (event.key === "ArrowDown" ? 1 : -1) + keys.length) % keys.length].focus();
      else if (event.key === "ArrowRight" && keys[at]?.hasAttribute("aria-haspopup")) keys[at].click();
      else if (back) { more.hidden = true; menu.querySelector("[aria-expanded]")?.focus(); menu.querySelector("[aria-expanded]")?.removeAttribute("aria-expanded"); }
      else if (event.key === "Escape") { logContextShut(); table.focus({ preventScroll: true }); }
      else return;
      event.preventDefault();
      event.stopPropagation();
    };
  }
  // Not with "scroll": the page also moves by itself, when a line above the list comes or goes.
  for (const what of ["pointerdown", "wheel", "touchmove"]) addEventListener(what, (event) => { if (!event.target.closest(".log-popup")) logContextShut(); }, { passive: true });
  for (const what of ["resize", "blur", "hashchange"]) addEventListener(what, logContextShut);
}

// The export of the whole logbook, or of the QSOs with these uids.
function logExportOpen(uids = null) {
  const box = $("log-export-dialog"), form = box.querySelector("form"), book = logBook(), was = form.elements.format?.value;
  form.uids = uids;
  $("log-export-what").textContent = book ? `${book.name}: ${logCount(uids ? uids.length : book.qsos)}` : "";
  $("log-export-formats").replaceChildren(...logState.formats.map((one, i) => rcEl("label", {},
    rcEl("input", { type: "radio", name: "format", value: one.format, checked: was ? one.format === was : !i }), one.title, rcEl("small", { textContent: one.about }))));
  box.querySelector(".log-problem").textContent = "";
  box.showModal();
}
async function logExportFile(format, uids) {
  if (!uids) return logApi({ do: "export", format });
  let whole;
  for (let i = 0; i < uids.length; i += 1000) {
    const part = await logApi({ do: "export", format, uids: uids.slice(i, i + 1000) });
    if (whole) whole.text += part.text.slice(part.text.indexOf("<EOH>\n") + 6);
    else whole = part;
  }
  return whole;
}

// What has a tick in Bulk Edit: the fields, and their names as the operator sees them.
function logBulkTake(form) {
  const fields = { more: {} }, labels = [];
  for (const tick of form.querySelectorAll("[type=checkbox]:checked")) {
    const name = tick.dataset.field, text = form.elements[name].value.trim();
    if (tick.closest("[hidden]")) continue;
    labels.push(tick.closest("fieldset").querySelector("legend").textContent === "QSL card" ? `QSL ${tick.parentNode.textContent.replace(/^QSL /, "")}` : tick.parentNode.textContent);
    if (name in LOG_MORE) fields.more[name] = text;
    else if (name === "mode") {
      if (!text) throw new Error("Choose a mode.");
      [fields.mode, fields.submode] = LOG_MODES[text];
    } else if (name === "mhz") {
      if (text && !(logMhz(text) > 0)) throw new Error("The frequency is in MHz, for example 14.250.");
      fields.freq = text ? String(Math.round(logMhz(text) * 1e6)) : "";
    } else fields[name] = text;
  }
  if (!labels.length) throw new Error("Nothing is ticked yet.");
  return [fields, labels];
}

// The FT8 page tells of a QSO that was logged; also when it did so by itself.
function logChanged(callsign) {
  logSay($("log-done").textContent = `Logged: ${callsign}.`);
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
  box.querySelector(".log-problem").textContent = "";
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
  const bulkBox = $("log-bulk"), bulk = bulkBox.querySelector("form");
  logGroups(edit, false);
  logGroups(bulk, true);
  for (const one of [form, ask, edit]) logChoices(one);
  bulk.elements.mode.append(...["", ...Object.keys(LOG_MODES)].map((m) => new Option(m)));
  bulk.elements.band.append(...["", ...LOG_BANDS.map(([name]) => name)].map((b) => new Option(b)));

  $("log-fold").onclick = () => run($("log-fold"), async () => {
    const open = $("log-panel").hidden;
    await logFold(open);
    if (open) {
      $("log-panel").scrollIntoView({ block: "nearest" });
      f.callsign.focus({ preventScroll: true });
    }
    else $("log-fold").blur(); // the space bar is PTT again
  });
  form.addEventListener("input", () => logSay(""));
  onSubmit(form, async () => {
    try {
      const qso = logTake(form);
      const state = await logApi({ do: "add", fields: qso });
      logWipe();
      await logAfter(state, `Logged: ${qso.callsign.toUpperCase()}.`);
      f.callsign.focus();
    } catch (error) { logSay(error.message, true); }
  });
  let typing = 0;
  for (const one of [form, ask, edit]) one.elements.callsign.addEventListener("input", () => logForget(one));
  f.callsign.oninput = () => {
    clearTimeout(typing);
    typing = setTimeout(() => logWorked().catch(showError), 100);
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

  $("log-new").onclick = () => logBookForm(false);
  $("log-change").onclick = () => { if (logBook().server) run($("log-change"), logSetup); else logBookForm(true); };
  $("log-cancel").onclick = () => { if (logBook()) $("log-book").hidden = true; else logBookForm(false); };
  onSubmit($("log-book"), async () => {
    const { take, ...fields } = Object.fromEntries(new FormData($("log-book")));
    logShowBooks(await logApi(logChangingBook ? { do: "change", book: logState.current, fields }
      : { do: "create", fields, server: logMakeAt?.server ?? "", take: Boolean(take) && !$("log-take").hidden }));
    $("log-book").hidden = true;
    logWipe();
    await logFind();
  });
  $("log-remove").onclick = () => run($("log-remove"), () => logRemove(logBook()));
  $("log-import").onchange = () => {
    const [file] = $("log-import").files;
    $("log-import").value = "";
    if (!file) return;
    run($("log-file"), async () => {
      const t = await logImport(file);
      await logAfter(await logApi({ do: "books" }), `Imported ${t.added} QSOs. Already there: ${t.double}. Not usable: ${t.refused}${t.why.length ? ` (${t.why.slice(0, 3).join("; ")})` : ""}.`);
    });
  };
  let searching = 0;
  $("log-search").oninput = () => { logChoose([]); clearTimeout(searching); searching = setTimeout(() => logFind().catch(showError), 250); };
  $("log-reset").onclick = () => { logChoose([]); $("log-search").value = ""; logSort = "start"; logDown = true; logFind().catch(showError); };
  $("log-layout-open").onclick = logLayout;
  $("log-more").onclick = () => run($("log-more"), () => logFind(true));
  $("log-edit").onclick = () => { if (logOne()) logEdit(logOne()); else logBulk(); };
  $("log-delete").onclick = () => logDelete([...logChosen], $("log-delete")).then(logDrawChosen);
  $("log-rows").closest(".log-table").onkeydown = (event) => {
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "a") return;
    event.preventDefault();
    logChooseAll().catch(showError);
  };
  $("log-page").onclick = () => open(`https://www.qrz.com/db/${encodeURIComponent(logOne().callsign)}`, "_blank", "noopener");

  const editBox = $("log-edit-qso");
  edit.onsubmit = logInside(editBox, async () => {
    const { uid, more: _, ...qso } = logTake(edit, edit.qso);
    const more = Object.fromEntries(Object.entries(logMoreNow(edit)).filter(([name, text]) => text !== edit.was[name]));
    const state = await logApi({ do: "edit", uids: [uid], fields: { ...qso, more } });
    editBox.close();
    await logAfter(state, `Changed: ${qso.callsign.toUpperCase()}.`);
  });
  edit.querySelector(".log-look").onclick = logInside(editBox, async () => {
    await logLookUp(edit, true);
  });
  $("log-edit-delete").onclick = () => logDelete([edit.qso.uid], $("log-edit-delete"));
  bulk.onsubmit = logInside(bulkBox, async () => {
    const [fields, labels] = logBulkTake(bulk), n = bulk.uids.length;
    if (!confirm(`Change ${labels.join(", ")} in ${logCount(n)}? This cannot be undone.`)) return;
    const state = await logMany(bulk.uids, { do: "edit", fields });
    bulkBox.close();
    await logAfter(state, `Changed: ${logCount(n)}.`);
  });
  const swlBox = $("log-swl"), swl = swlBox.querySelector("form");
  swl.onsubmit = logInside(swlBox, async () => {
    const more = { swl_received: "Y", swl_callsign: swl.elements.swl_callsign.value.trim(), swl_received_date: swl.elements.swl_received_date.value };
    const state = await logMany(swl.uids, { do: "edit", fields: { more } });
    swlBox.close();
    await logAfter(state, `SWL card of ${more.swl_callsign.toUpperCase()}: ${logCount(swl.uids.length)}.`);
  });
  $("log-swl-cancel").onclick = () => swlBox.close();
  logContextStart();
  $("log-bulk-cancel").onclick = () => bulkBox.close();
  $("log-edit-cancel").onclick = () => editBox.close();
  // The menu File: closes with a choice, a click elsewhere and Escape.
  const file = (open) => {
    const book = logBook();
    $("log-file-menu").hidden = !open;
    $("log-file").setAttribute("aria-expanded", String(open));
    $("log-remove").disabled = !book || Boolean(book.server);
    $("log-remove").title = book?.server ? "This one is on a server: its copy here can go under Network Logbook" : "";
  };
  $("log-file").onclick = () => file($("log-file-menu").hidden);
  addEventListener("click", (event) => { if (!event.target.closest(".log-menu") || event.target.closest("#log-file-menu :is(button, a)")) file(false); });
  addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || $("log-file-menu").hidden) return;
    file(false);
    $("log-file").focus();
  });
  const loadBox = $("log-load-dialog"), sqlBox = $("log-sql-dialog");
  $("log-load").onclick = logLoadOpen;
  $("log-load-new").onclick = () => { loadBox.close(); logBookForm(false); };
  $("log-load-cancel").onclick = () => loadBox.close();
  $("log-sql").onclick = $("log-sql-first").onclick = logSqlOpen;
  $("log-sql-again").onclick = logSqlFind;
  sqlBox.querySelector("a").onclick = () => sqlBox.close();
  const setupBox = $("log-setup"), setup = setupBox.querySelector("form");
  setup.onsubmit = logInside(setupBox, async () => {
    logShowBooks(await logApi({ do: "setup", book: setup.book, fields: logSetupChanged(setup) }));
    for (const input of setup.querySelectorAll("[data-secret]")) input.value = "";
    setupBox.close();
    $("log-done").textContent = "The setup was saved.";
  });
  for (const input of setup.querySelectorAll("[data-secret]")) {
    const remove = input.closest(".log-secret").lastElementChild;
    remove.onclick = () => {
      input.value = "";
      input.dataset.secret = "gone";
      input.placeholder = "removed when you save";
      remove.hidden = true;
    };
  }
  $("log-uploads").onclick = () => run($("log-uploads"), async () => {
    await logSetup();
    if (logBook().server) setup.elements.QRZUpload.closest("fieldset").scrollIntoView();
  });
  $("log-setup-cancel").onclick = () => setupBox.close();
  $("log-sql-cancel").onclick = () => sqlBox.close();

  const exportBox = $("log-export-dialog"), exportForm = exportBox.querySelector("form");
  $("log-export").onclick = () => logExportOpen();
  $("log-export-cancel").onclick = () => exportBox.close();
  // The page makes the file itself: Chrome's own downloads refuse the Pi's certificate, also after the operator accepted it.
  exportForm.onsubmit = logInside(exportBox, async () => {
    const { file, text } = await logExportFile(exportForm.elements.format.value, exportForm.uids);
    const url = URL.createObjectURL(new Blob([text], { type: "application/octet-stream" }));
    rcEl("a", { href: url, download: file }).click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    exportBox.close();
  });

  ask.onsubmit = logInside($("log-qso"), async () => {
    const qso = logTake(ask);
    if (!logByHand) return digiSend({ log: qso }); // the Pi answers with a state without it, and logAsk closes this
    await logApi({ do: "add", fields: qso });
    logChanged(qso.callsign.toUpperCase());
    logByHand = false;
    $("log-qso").close();
  });
  ask.querySelector(".log-look").onclick = logInside($("log-qso"), () => logLookUp(ask, true));
  $("log-qso-no").onclick = () => {
    if (!logByHand) digiSend({ log: null });
    logByHand = false;
    $("log-qso").close();
  };
});
