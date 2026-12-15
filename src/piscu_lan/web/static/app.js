"use strict";

const $ = (id) => document.getElementById(id);
const MODELS = ["FTDX10", "FTDX101D", "FTDX101MP", "FT-710"];
const BAUDS = [4800, 9600, 19200, 38400, 115200];
const PAGES = ["status", "scope", "settings", "update"];
// GPIO number to pin on the 40-pin header.
const HEADER = { 2: 3, 3: 5, 4: 7, 14: 8, 15: 10, 17: 11, 18: 12, 27: 13, 22: 15, 23: 16, 24: 18, 10: 19, 9: 21, 25: 22,
  11: 23, 8: 24, 7: 26, 5: 29, 6: 31, 12: 32, 13: 33, 19: 35, 16: 36, 26: 37, 20: 38, 21: 40 };
let settings = {};
let step = 0;
let timer = 0;
let last = null;

async function api(path, body) {
  const options = body === undefined ? {} :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  let response;
  try {
    response = await fetch("/api/" + path, options);
  } catch {
    throw new Error("The Pi does not answer.");
  }
  const data = await response.json();
  if (response.status === 401) show("login");
  if (!response.ok) throw new Error(data.error);
  return data;
}

function showError(error) {
  $("error").textContent = error ? error.message : "";
  $("error").hidden = !error;
  if (error) $("error").scrollIntoView({ block: "nearest" });
}

// Runs an action with its button disabled, and shows what went wrong.
async function run(button, action) {
  showError(null);
  button.disabled = true;
  try {
    await action();
  } catch (error) {
    showError(error);
  }
  button.disabled = false;
}

function onSubmit(form, action) {
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    run(form.querySelector("button:not([type=button])"), action);
  });
}

function show(id) {
  clearTimeout(timer);
  $("loading").hidden = true;
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== id;
  $("nav").hidden = !PAGES.includes(id);
  for (const link of document.querySelectorAll("nav a"))
    link.toggleAttribute("aria-current", link.hash === "#" + id);
}

function list(dl, rows) {
  dl.replaceChildren(...rows.flatMap(([name, value, kind]) => {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = name;
    dd.textContent = value;
    if (kind) dd.className = kind;
    return [dt, dd];
  }));
}

function fill(form) {
  for (const field of form.elements) {
    if (!(field.name in settings)) continue;
    if (field.type === "checkbox") field.checked = settings[field.name];
    else field.value = settings[field.name];
  }
}

function read(...forms) {
  const values = {};
  for (const form of forms)
    for (const field of form.elements)
      if (field.name) values[field.name] = field.type === "checkbox" ? field.checked :
        field.dataset.type === "int" ? Number(field.value) : field.value;
  return values;
}

function connection() {
  const rows = [
    ["Host", location.hostname],
    ["Port", settings.base_port],
    ["CAT, Audio, Scope", "auto"],
    ["User", settings.username],
    ["Password", "the one you chose"],
    ["Format", "PCM (16 kHz)"],
    ["Send / receive buffer", "200 ms / 100 ms"],
  ];
  for (const dl of document.querySelectorAll(".connection")) list(dl, rows);
}

// ---------------------------------------------------------------- wizard

const steps = [...document.querySelectorAll("#wizard [data-step]")];

function goTo(n) {
  step = n;
  steps.forEach((element, i) => { element.hidden = i !== n; });
  [...$("steps").children].forEach((li, i) => li.toggleAttribute("aria-current", i === n));
  const usb = $("w-model").value === "FT-710";
  $("wiring").hidden = usb;
  $("wiring-usb").hidden = !usb;
  scrollTo(0, 0);
}

function device(element, ok, text) {
  element.textContent = text;
  element.className = "device " + (ok ? "good" : "bad");
}

async function lookForDevices() {
  const found = await api("devices");
  device($("w-audio"), found.audio.ok, found.audio.ok ? "Audio interface found." : "Audio: " + found.audio.text + ".");
  device($("w-pio"), found.pio, found.pio ? "This Pi can read the scope." :
    "This Pi cannot read the scope yet: that needs a Raspberry Pi 5 with up-to-date software. On the Pi: sudo apt full-upgrade, then restart it.");
}

async function wizard() {
  settings = await api("settings");
  steps.slice(0, 3).forEach(fill);
  $("w-transmit").checked = $("w-scope").checked = true;
  const g = settings.gpio;
  $("wires").replaceChildren(...[
    ["Data (DATA2)", "pin 4", g], ["CS", "pin 6", g + 1], ["Clock", "pin 5", g + 2], ["Ground, no resistor", "pin 2", null],
  ].map(([signal, acc, gpio]) => {
    const tr = document.createElement("tr");
    for (const text of [signal, acc, gpio === null ? "pin 20 (GND)" : `pin ${HEADER[gpio]} (GPIO ${gpio})`])
      tr.insertCell().textContent = text;
    return tr;
  }));
  show("wizard");
  goTo(0);
  await lookForDevices();
}

$("find-radio").addEventListener("click", () => run($("find-radio"), async () => {
  device($("found"), true, "Looking…");
  try {
    const radio = await api("find-radio", {});
    $("w-baud").value = radio.baudrate;
    if (radio.model) $("w-model").value = radio.model;
    device($("found"), !!radio.model, radio.model ? `Found: ${radio.model} at ${radio.baudrate} baud.` :
      `A radio answers, but its type (ID ${radio.id}) is not supported.`);
  } catch (error) {
    device($("found"), false, error.message[0].toUpperCase() + error.message.slice(1) + ".");
  }
  await lookForDevices();
}));

onSubmit(steps[0], () => goTo(1));
onSubmit(steps[1], () => goTo(2));
onSubmit(steps[2], async () => {
  if ($("w-pass").value !== $("w-pass2").value) throw new Error("The two passwords are not the same.");
  await api("settings", read(...steps.slice(0, 3)));
  $("w-pass").value = $("w-pass2").value = "";
  settings = await api("settings");
  connection();
  goTo(3);
});
for (const button of document.querySelectorAll("[data-back]")) button.addEventListener("click", () => goTo(step - 1));

// ----------------------------------------------------------------- pages

async function refresh() {
  let s;
  try {
    s = await api("status");
    showError(null);
  } catch (error) {
    showError(error);
    if (!$("status").hidden) timer = setTimeout(refresh, 3000);
    return;
  }
  const seconds = last ? s.time - last.time : 0;
  const rate = (key) => seconds > 0 ? Math.max(0, (s[key] - last[key]) / seconds) : null;
  const audio = rate("audio_packets"), scope = rate("scope_frames");
  const flow = (value, text) => value === null ? ["…"] : value > 0 ? [text, "good"] : ["nothing received", "bad"];
  last = s;
  $("headline").textContent = !s.running ? "PiSCU-LAN is not running" : s.transmitting ? "Transmitting" :
    s.client ? `${s.client.user} is connected` : "Ready for a connection";
  $("problem").textContent = s.problem;
  $("problem").hidden = !s.problem;
  $("facts").hidden = !s.running;
  list($("facts"), [
    ["Radio (CAT port)", s.radio ? `${s.model}, port open` : `${s.model}, port not found`, s.radio ? "good" : "bad"],
    ["Client", s.client ? s.client.ip : "none"],
    ["Sound from the radio", ...flow(audio, "streaming")],
    ["Sound to the radio", s.transmit_on ? "on" : "off"],
    ["Scope", ...(s.scope_on ? flow(scope, `${(scope ?? 0).toFixed(0)} frames per second`) : ["off"])],
  ]);
  const log = $("log"), atEnd = log.scrollTop + log.clientHeight > log.scrollHeight - 30;
  log.textContent = s.log.join("\n");
  if (atEnd) log.scrollTop = log.scrollHeight;
  clearTimeout(timer);
  if (!$("status").hidden) timer = setTimeout(refresh, 2000);
}

// Colours of the waterfall, weak to strong: dark blue, blue, green, yellow, white.
const COLOURS = Array.from({ length: 256 }, (_, level) => {
  const stops = [[4, 20, 26], [10, 60, 130], [20, 160, 110], [245, 210, 70], [255, 255, 255]];
  const at = level / 255 * (stops.length - 1), i = Math.min(Math.floor(at), stops.length - 2);
  return stops[i].map((c, k) => c + (stops[i + 1][k] - c) * (at - i));
});
let lastFrame = "";

function drawScope(row) {
  // The radio's levels are upside down. Spread what is above the noise over the full range.
  const noise = 255 - [...row].sort((a, b) => a - b)[row.length >> 1];
  const levels = [...row].map((v) => Math.max(0, Math.min(255, (255 - v - noise + 12) * 1.6)));
  const top = $("spectrum"), g = top.getContext("2d");
  g.clearRect(0, 0, top.width, top.height);
  g.beginPath();
  g.moveTo(0, top.height);
  levels.forEach((v, x) => g.lineTo(x, top.height - 2 - v / 255 * (top.height - 12)));
  g.lineTo(top.width, top.height);
  g.fillStyle = "#14808f";
  g.fill();
  g.strokeStyle = "#a5ecf5";
  g.stroke();
  const fall = $("waterfall"), w = fall.getContext("2d");
  w.drawImage(fall, 0, 2);
  const line = w.createImageData(fall.width, 2);
  for (let i = 0; i < line.width * 2; i++) line.data.set([...COLOURS[Math.round(levels[i % line.width])], 255], i * 4);
  w.putImageData(line, 0, 0);
}

async function scope() {
  clearTimeout(timer);
  let wait = 100;
  try {
    if (document.hidden) {
      wait = 1000;
    } else {
      const response = await fetch("/api/scope");
      if (response.status === 401) return show("login");
      const row = new Uint8Array(await response.arrayBuffer());
      const frame = response.headers.get("X-Frame"), vfo = Number(response.headers.get("X-VFO"));
      $("no-scope").hidden = row.length > 0;
      $("vfo").textContent = vfo ? `${(vfo / 1e6).toFixed(6)} MHz` : "Scope";
      if (row.length && frame !== lastFrame) drawScope(row);
      lastFrame = frame;
      if (!row.length) wait = 1000;
      showError(null);
    }
  } catch {
    showError(new Error("The Pi does not answer."));
    wait = 3000;
  }
  if (!$("scope").hidden) timer = setTimeout(scope, wait);
}

async function update() {
  const text = $("update-text"), button = $("start-update");
  text.textContent = "Asking GitHub…";
  button.hidden = true;
  let u;
  try {
    u = await api("update");
  } catch (error) {
    text.textContent = "";
    throw error;
  }
  const same = u.installed === u.newest;
  text.textContent = same ? "You have the newest version." :
    `Installed: ${u.installed.slice(0, 7) || "unknown"}. Newest on GitHub: ${u.newest.slice(0, 7)}.` +
    (u.possible ? "" : " This copy was not installed with the installer, so it cannot update itself.");
  button.hidden = same || !u.possible;
}

async function openPage() {
  const hash = location.hash.slice(1);
  const page = PAGES.includes(hash) ? hash : "status";
  settings = await api("settings");
  show(page);
  if (page === "status") {
    last = null;
    connection();
    await refresh();
  } else if (page === "scope") {
    await scope();
  } else if (page === "settings") {
    $("saved").textContent = "";
    fill($("settings").querySelector("form"));
  } else {
    await update();
  }
}

onSubmit($("settings").querySelector("form"), async () => {
  $("saved").textContent = "";
  const values = read($("settings").querySelector("form"));
  // A new login logs other browsers out, so only send it when it changed.
  if (!values.password) delete values.password;
  if (values.username === settings.username) delete values.username;
  await api("settings", values);
  $("s-pass").value = "";
  settings = await api("settings");
  $("saved").textContent = "Saved.";
});

$("restart").addEventListener("click", () => run($("restart"), () => api("restart", {})));
$("start-update").addEventListener("click", () => run($("start-update"), async () => {
  await api("update", {});
  $("start-update").hidden = true;
  $("update-text").textContent = "Updating. This takes a few minutes; PiSCU-LAN restarts by itself. Then open this page again and log in.";
}));
$("logout").addEventListener("click", () => run($("logout"), async () => {
  await api("logout", {});
  await start();
}));

for (const section of [$("login"), $("code")]) {
  const form = section.querySelector("form");
  onSubmit(form, async () => {
    await api("login", read(form));
    form.reset();
    await start();
  });
}

async function start() {
  showError(null);
  const state = await api("state");
  if (!state.login) show(state.new ? "code" : "login");
  else if (state.new) await wizard();
  else await openPage();
}

for (const select of document.querySelectorAll("[data-models]")) select.append(...MODELS.map((m) => new Option(m)));
for (const select of document.querySelectorAll("[data-bauds]")) select.append(...BAUDS.map((b) => new Option(b)));
addEventListener("hashchange", () => start().catch(showError));
start().catch((error) => { $("loading").hidden = true; showError(error); });
