"use strict";

const $ = (id) => document.getElementById(id);
const MODELS = ["FTDX10", "FTDX101D", "FTDX101MP", "FT-710"];
const DX_MENU = [
  ["RADIO SETTING, MODE SSB, AM and FM: MOD SOURCE", "REAR"],
  ["RADIO SETTING, MODE SSB, AM and FM: REAR SELECT", "USB"],
  ["OPERATION SETTING, GENERAL: CAT-1 RATE", "38400bps"],
  ["OPERATION SETTING, GENERAL: CAT TIME OUT TIMER", "10msec"],
  ["OPERATION SETTING, GENERAL: CAT RTS", "ON"],
  ["OPERATION SETTING, TX GENERAL: VOX SELECT", "DATA"],
  ["OPERATION SETTING, GENERAL: TX TIME OUT TIMER", "1 to 30 min"],
];
const FT710_MENU = [
  ["RADIO SETTING, MODE SSB, AM and FM: MOD SOURCE", "AUTO or USB"],
  ["RADIO SETTING, MODE SSB, AM and FM: USB MOD GAIN", "95"],
  ["OPERATION SETTING, GENERAL: CAT-1 RATE", "38400bps"],
  ["OPERATION SETTING, GENERAL: CAT-1 TIME OUT TIMER", "10msec"],
  ["OPERATION SETTING, TX GENERAL: VOX SELECT", "USB"],
  ["OPERATION SETTING, GENERAL: TX TIME OUT TIMER", "1 to 30 min"],
  ["OPERATION SETTING, GENERAL: SCU-LAN10", "ON"],
];
const BAUDS = [4800, 9600, 19200, 38400];
const PAGES = ["home", "radio", "digi", "logbook", "logs", "servers", "status", "settings", "network", "certificate", "time", "bluetooth", "plugins", "users", "update"];
const CONFIG = ["settings", "network", "certificate", "time", "bluetooth", "plugins", "users", "update"]; // the pages under Configuration
// The 40-pin header, the same on every Pi with one, as in Raspberry Pi's documentation.
const PINOUT = [null, "3V3", "5V", "GPIO 2", "5V", "GPIO 3", "GND", "GPIO 4", "GPIO 14", "GND", "GPIO 15",
  "GPIO 17", "GPIO 18", "GPIO 27", "GND", "GPIO 22", "GPIO 23", "3V3", "GPIO 24", "GPIO 10", "GND", "GPIO 9", "GPIO 25",
  "GPIO 11", "GPIO 8", "GND", "GPIO 7", "GPIO 0", "GPIO 1", "GPIO 5", "GND", "GPIO 6", "GPIO 12", "GPIO 13", "GND",
  "GPIO 19", "GPIO 16", "GPIO 26", "GPIO 20", "GND", "GPIO 21"];
const PAD_COLOURS = { "3V3": "#e08a00", "5V": "#c62828", GND: "#263238" };
// These pages share the link with the radio: going from one to the other keeps control, the sound and FT8 going.
const RIG_PAGES = ["radio", "digi", "logbook", "logs", "servers"];
const rigShown = () => RIG_PAGES.some((id) => !$(id).hidden);
let hasDigi = false; // FT8 / FT4 is switched on, and this Pi can do it
let hasLog = false; // the logbook is switched on
let hasRig = false; // rig control is switched on
const offeredHere = (id) => id === "radio" ? hasRig : id === "digi" ? hasDigi : id === "logbook" || id === "servers" ? hasLog : true;
// Shows what belongs to rig control, FT8 / FT4 and the logbook only when they are on. The menu itself is done by show().
function featuresShow(radio, digi, log) {
  [hasRig, hasDigi, hasLog] = [radio, digi, log];
  for (const tile of document.querySelectorAll(".tile")) tile.hidden = !offeredHere(tile.hash.slice(1));
  document.querySelector('#gear-menu a[href="#servers"]').hidden = $("log-fold").hidden = !log;
  for (const link of document.querySelectorAll("#nav > a")) link.hidden = !$("home").hidden || !offeredHere(link.hash.slice(1));
  $("rc").classList.toggle("no-log", !log); // its tab on a phone
  if (!log) $("log-panel").hidden = true;
}
let settings = {};
let step = 0;
let timer = 0;
let last = null;
let socket = null; // the open web socket of the page shown, if any

// A web socket to this Pi, on the same address as the page (also through an SSH tunnel).
function openSocket(path) {
  closeSocket();
  socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${path}`);
  socket.binaryType = "arraybuffer";
  return socket;
}

function closeSocket() {
  if (!socket) return;
  socket.onclose = socket.onmessage = socket.onerror = null;
  socket.close();
  socket = null;
}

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
  if (response.status === 401 && path !== "network/confirm") show("login");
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

// An eye in a password field, to see what you type. What the Pi has saved it never sends, so that cannot be shown.
const EYE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12c2.5-4.5 6-6.5 10-6.5s7.5 2 10 6.5c-2.5 4.5-6 6.5-10 6.5S4.5 16.5 2 12z"/><circle cx="12" cy="12" r="3"/><path class="slash" d="M4 20L20 4"/></svg>';
function passwordShow(input, on) {
  const key = input.nextElementSibling;
  input.type = on ? "text" : "password";
  key.setAttribute("aria-pressed", String(on));
  key.title = on ? "Hide password" : "Show password";
}
// Puts the eye in it; returns what goes in the page in place of the input.
function passwordField(input) {
  const box = document.createElement("span"), key = document.createElement("button");
  box.className = "password";
  key.type = "button";
  key.className = "eye";
  key.innerHTML = EYE;
  key.setAttribute("aria-label", "Show password");
  key.onclick = () => passwordShow(input, input.type === "password");
  input.spellcheck = false; // what shows as text goes to no spelling service
  input.autocapitalize = "none";
  input.replaceWith(box);
  box.append(input, key);
  passwordShow(input, false);
  return box;
}
function passwordsHide(root = document) {
  for (const input of root.querySelectorAll(".password > input")) passwordShow(input, false);
}
for (const input of document.querySelectorAll('input[type="password"]')) passwordField(input);
for (const name of ["submit", "reset", "close"]) addEventListener(name, (event) => passwordsHide(event.target), true);

// On a phone the menu folds into one key; choosing a page folds it again.
function openMenu(open) {
  document.querySelector("header").classList.toggle("open", open);
  $("menu").setAttribute("aria-expanded", String(open));
}
$("menu").addEventListener("click", () => openMenu(!document.querySelector("header").classList.contains("open")));

// Status, Configuration and Log out are behind the gear, away from the pages that are used while operating.
function openGear(open) {
  $("gear-menu").hidden = !open;
  $("gear").setAttribute("aria-expanded", String(open));
}
$("gear").addEventListener("click", () => openGear($("gear-menu").hidden));
addEventListener("click", (event) => { if (!event.target.closest(".gear")) openGear(false); });
addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || $("gear-menu").hidden) return;
  openGear(false);
  $("gear").focus();
});

// Every page but the RIG_PAGES ends rig control, so that is asked first: "stay", "tab" or "go".
const hashPage = () => (location.hash === "#scope" ? "radio" : location.hash.slice(1));
const hasControl = () => rigShown() && Boolean(rig?.control);

function askLeave(what, go, tab) {
  const box = $("leave");
  if (box.open) return Promise.resolve("stay");
  $("leave-text").textContent = `${what} ends rig control: the scope, the sound and FT8 or FT4 stop.` +
    (tab ? " In a new tab it goes on." : "");
  $("leave-go").textContent = go;
  $("leave-tab").hidden = !tab;
  box.returnValue = "stay";
  box.showModal();
  return new Promise((done) => box.addEventListener("close", () => done(box.returnValue), { once: true }));
}

let leaving = false; // the operator said yes

async function mayOpen() {
  if (leaving || !hasControl() || RIG_PAGES.includes(hashPage())) {
    leaving = false;
    return true;
  }
  const to = location.hash || "#home", here = RIG_PAGES.find((id) => !$(id).hidden);
  history.replaceState(null, "", `#${here}`);
  openGear(false);
  const link = [...document.querySelectorAll("nav a")].find((a) => a.hash === to);
  const choice = await askLeave(`Opening ${link?.textContent ?? "that page"}`, "Stop control and open", true);
  if (choice === "tab") open(to, "_blank", "noopener");
  if (choice === "go") {
    leaving = true;
    location.hash = to; // comes back here
  }
  return false;
}

// On a computer a page always fits in the window. What can have any height (a list, a map) gets what is left over, --room;
// when the rest is still too high the page becomes smaller as a whole. On Rig control the scope gives way first. FT8 / FT4 has a
// layout of its own; the pages Network and Plugins, the logbook and the antenna switches have their real size and scroll, and on a phone or tablet a page scrolls as usual.
const FIT = matchMedia("(min-width: 761px) and (pointer: fine)"), FIT_LEAST = 0.5, FIT_WIDTHS = [1300, 1500, 1600, 2000];
const FIT_TALL = ["logbook", "genius", "meister"]; // these never become smaller, but their lists still take the height that is left
// What is drawn because of fit() can change the size of the page, which comes back here: that must never go on for ever.
const FIT_AGAIN = 6; // times in a second
const fitTimes = [];
const fitWatch = new ResizeObserver(() => {
  const now = performance.now();
  while (fitTimes.length && now - fitTimes[0] > 1000) fitTimes.shift();
  if (fitTimes.length >= FIT_AGAIN) return;
  fitTimes.push(now);
  fit();
});
let fitPage = null, fitSaid = "";
function fit() {
  const page = document.querySelector("main > section:not([hidden])"), main = document.querySelector("main");
  if (page !== fitPage) {
    fitWatch.disconnect();
    if (page) fitWatch.observe(page);
    fitPage = page;
  }
  if (!page) return;
  const own = ["digi", "network", "plugins"].includes(page.id), on = FIT.matches && !own;
  main.classList.toggle("fit", on);
  const put = (zoom, room) => {
    page.style.zoom = zoom === 1 ? "" : zoom;
    page.style.setProperty("--room", `${room}px`);
    page.style.setProperty("--own-size", 1 / zoom); // for a dialog in it
    for (const width of FIT_WIDTHS) page.classList.toggle(`w${width}`, innerWidth / zoom >= width);
  };
  let wide = false;
  const fits = () => document.body.getBoundingClientRect().height <= innerHeight + 0.5 && (wide || document.documentElement.scrollWidth <= innerWidth);
  // The largest of 0 to steps with which it fits; 0 when none does.
  const most = (steps, set) => {
    let low = 0, high = steps + 1;
    while (high - low > 1) {
      const middle = (low + high) >> 1;
      set(middle);
      if (fits()) low = middle; else high = middle;
    }
    set(low);
    return low;
  };
  if (page.id === "radio") {
    put(1, 0);
    fitRadio(page, on, fits, most);
  } else if (!on) {
    put(1, innerHeight * 0.55);
  } else {
    let zoom = 1;
    put(1, 0);
    const tall = FIT_TALL.includes(page.id) || (page.id === "wizard" && !$("plugins-both").closest("[hidden]"));
    if (!tall && !fits()) {
      // What sticks out at the side however small the page is, does not come from the page: then only the height counts.
      put(FIT_LEAST, 0);
      wide = document.documentElement.scrollWidth > innerWidth;
      zoom = FIT_LEAST + most(50, (n) => put(FIT_LEAST + n / 100, 0)) / 100;
    }
    most(Math.ceil(innerHeight / zoom / 4), (n) => put(zoom, n * 4));
  }
  const said = [page.id, innerWidth, innerHeight, page.clientWidth, page.style.zoom, page.style.getPropertyValue("--room")].join();
  if (said === fitSaid) return; // nothing to draw again
  fitSaid = said;
  dispatchEvent(new Event("fitted"));
}
addEventListener("resize", fit);

const SCOPE_LEAST = 0.4, SCOPE_FULL = 0.42; // of the standard height, and of a full screen
let scopeFit = 1; // the part of the chosen height for which there is room
function fitRadio(page, on, fits, most) {
  const scopes = $("scopes"), keys = $("rc");
  const scope = (part) => scopes.style.setProperty("--scope-fit", scopeFit = part);
  scope(1);
  scopes.classList.remove("sized");
  keys.style.zoom = "";
  if (!on) return;
  if (document.fullscreenElement === page) { // the scope takes what the keys leave: make those larger
    const larger = (n) => { keys.style.zoom = 1 + n / 50; };
    scopes.classList.toggle("sized", Boolean(scopeFull));
    if (scopeFull) { // as high as it was dragged; the keys take the rest, and when that is not enough the page scrolls
      scopes.style.setProperty("--scope-full", `${scopeFull * 100}vh`);
      let low = -15, high = 26;
      while (high - low > 1) {
        const middle = (low + high) >> 1;
        larger(middle);
        if (page.scrollHeight > page.clientHeight || page.scrollWidth > page.clientWidth) high = middle; else low = middle;
      }
      return larger(low);
    }
    let low = 0;
    for (let n = 1; n <= 25; n++) { // up to half as large again
      larger(n);
      if (scopes.offsetHeight < innerHeight * SCOPE_FULL || page.scrollHeight > page.clientHeight || page.scrollWidth > page.clientWidth) break;
      low = n;
    }
    return larger(low);
  }
  if (fits()) return;
  const least = Math.min(1, SCOPE_LEAST / scopeSize);
  most(50, (n) => scope(least + (1 - least) * n / 50));
  // Not for the panel to log a QSO: with that one open the page scrolls.
  if (!fits() && $("log-panel").hidden) most(40, (n) => { page.style.zoom = 0.6 + n / 100; });
}

function show(id) {
  passwordsHide();
  openMenu(false);
  openGear(false);
  if (document.fullscreenElement && id !== "radio") document.exitFullscreen().catch(() => {});
  if (id !== "radio") pttUp();
  if (!rigShown() || !RIG_PAGES.includes(id)) {
    scopeOn = false; // closeSocket below ends its stream
    clearTimeout(timer);
    closeSocket();
    closeRig();
    digiClose();
    soundStop();
  }
  if (RIG_PAGES.includes(id)) $(id).append($("rc-swr")); // the SWR warning shows on each of them
  $("loading").hidden = true;
  for (const section of document.querySelectorAll("main > section")) section.hidden = section.id !== id;
  $("nav").hidden = !PAGES.includes(id);
  // On the home page you first choose with a tile: the bar shows only Log out there.
  for (const link of document.querySelectorAll("#nav > a")) link.hidden = id === "home" || !offeredHere(link.hash.slice(1));
  $("subnav").hidden = !CONFIG.includes(id);
  $("gear").toggleAttribute("aria-current", ["status", "logs", "servers"].includes(id) || CONFIG.includes(id));
  for (const link of document.querySelectorAll("nav a"))
    link.toggleAttribute("aria-current", link.dataset.group === "config" ? CONFIG.includes(id) : link.hash === "#" + id);
  fit();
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
  const ports = [settings.cat_port, settings.audio_port, settings.scope_port];
  const auto = ports.every((port, i) => port === settings.base_port + 1 + i);
  const rows = [
    ["Host", location.hostname],
    ["Port", settings.base_port],
    ["CAT, Audio, Scope", auto ? "auto" : ports.join(", ")],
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
  showMenu();
  scrollTo(0, 0);
}

function rows(body, lines) {
  body.replaceChildren(...lines.map((cells) => {
    const tr = document.createElement("tr");
    for (const text of cells) tr.insertCell().textContent = text;
    return tr;
  }));
}

const showMenu = () => rows($("menu"), $("w-model").value === "FT-710" ? FT710_MENU : DX_MENU);
$("w-model").addEventListener("change", showMenu);

function device(element, ok, text) {
  element.textContent = text;
  element.className = "device " + (ok ? "good" : "bad");
}

// The header with the pins of the wiring table marked.
function drawHeader(place, wiring) {
  const used = {};
  for (const [signal, acc, pi] of wiring) {
    const pin = /^pin (\d+)/.exec(pi);
    if (pin) used[pin[1]] = `${signal.split(/[ ,(]/)[0]} ← ACC ${acc.replace("pin ", "")}`;
  }
  const row = 22, mid = 280, svg = [`<svg viewBox="0 0 560 ${20 * row + 8}" role="img" aria-label="40-pin header">`];
  svg.push(`<rect x="${mid - 24}" y="2" width="48" height="${20 * row + 4}" rx="4" fill="#1b1b1b"/>`);
  for (let pin = 1; pin <= 40; pin++) {
    const left = pin % 2 === 1, y = 4 + row * ((pin - 1) >> 1) + row / 2, x = mid + (left ? -11 : 11);
    const name = PINOUT[pin], use = used[pin];
    const colour = use ? "#0a8f5a" : PAD_COLOURS[name] ?? "#4f7f6a";
    const side = left ? `x="${mid - 28}" text-anchor="end"` : `x="${mid + 28}"`;
    const far = left ? `x="${mid - 100}" text-anchor="end"` : `x="${mid + 100}"`;
    svg.push(`<g class="${use ? "used" : ""}">`,
      `<circle class="pad" cx="${x}" cy="${y}" r="9" fill="${colour}"/>`,
      `<text class="num" x="${x}" y="${y}">${pin}</text>`,
      `<text class="name" ${side} y="${y}">${name}</text>`,
      use ? `<text class="use" ${far} y="${y}">${use}</text>` : "", "</g>");
  }
  place.innerHTML = svg.join("") + "</svg>";
}

let hardware = null; // what /api/devices said


async function lookForDevices() {
  hardware = await api("devices");
  device($("w-audio"), hardware.audio.ok, hardware.audio.ok ? "Audio interface found." : "Audio: " + hardware.audio.text + ".");
  device($("w-pio"), hardware.scope.ok, hardware.scope.text);
  const how = { pcm: "with its audio port (PCM)", pio: "with its PIO" }[hardware.board_method];
  $("w-hardware").textContent = !hardware.board ? "This computer is not a Raspberry Pi: it cannot read the scope from the ACC socket." :
    how ? `This is a ${hardware.board}. It reads the scope of the FTDX10 and FTDX101 ${how}.` :
    `This is a ${hardware.board}. It cannot read the scope from the ACC socket.`;
  rows($("wires"), hardware.wiring);
  drawHeader($("w-header"), hardware.wiring);
  $("w-pcm").hidden = hardware.scope.method !== "pcm";
}

async function wizard() {
  settings = await api("settings");
  steps.slice(0, 3).forEach(fill);
  $("w-transmit").checked = $("w-scope").checked = true;
  certWizard = true;
  $("cert-wizard").append($("cert"));
  showCertificate(await api("certificate"));
  $("w-cert-name").hidden = !certNow.possible; // without HTTPS there is no such step
  show("wizard");
  goTo(0);
  await lookForDevices();
}

$("find-radio").addEventListener("click", () => run($("find-radio"), async () => {
  device($("found"), true, "Looking…");
  try {
    const radio = await api("find-radio", {});
    if (radio.model) $("w-model").value = radio.model;
    $("w-baud").value = radio.baudrate;
    showMenu();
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
  $("plugins-wizard").append($("plugins-both"));
  $("network-wizard").append($("network-panel"));
  goTo(3);
  await pluginsShow();
});
$("plugins-next").addEventListener("click", () => run($("plugins-next"), async () => {
  goTo(4);
  await network();
}));
// The certificate comes after the network: it is made for the address that the Pi has there.
$("network-next").addEventListener("click", () => {
  showError(null);
  const hotspot = Boolean(net?.hotspot?.active);
  $("w-cert-hotspot").hidden = !hotspot;
  $("cert-wizard").hidden = hotspot;
  goTo(certNow.possible ? 5 : 6);
});
$("w-cert-next").addEventListener("click", () => { showError(null); goTo(6); });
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
  const ip = [s.addresses.length > 1 ? "IP addresses" : "IP address", ipLines(s)];
  list($("facts"), !s.running ? [ip] : [
    ["Radio (CAT port)", s.radio ? `${s.model}, port open` : `${s.model}, port not found`, s.radio ? "good" : "bad"],
    ["Client", s.client ? s.client.ip : "none"],
    ip,
    ["Sound from the radio", ...flow(audio, "streaming")],
    ["Sound to the radio", s.transmit_on ? "on" : "off"],
    ["Scope", ...(s.scope_on ? flow(scope, `${(scope ?? 0).toFixed(0)} frames per second`) : ["off"])],
    ["HTTPS certificate", s.https ? `SHA-256 ${s.https}` : "none: plain HTTP only"],
  ]);
  list($("heat"), heatLines(s));
  const log = $("log"), atEnd = log.scrollTop + log.clientHeight > log.scrollHeight - 30;
  log.textContent = s.log.join("\n");
  if (atEnd) log.scrollTop = log.scrollHeight;
  clearTimeout(timer);
  if (!$("status").hidden) timer = setTimeout(refresh, 2000);
}

// The temperatures in the Pi, and the fans: that of the HAT, which PiSCU-LAN drives, and one on the Pi's own connector.
function heatLines({ pi, hat }) {
  const lines = pi.temperatures.map(([name, t]) => [name, `${t.toFixed(1)} °C`, name !== "Processor" ? "" : t >= 80 ? "bad" : "good"]); // from 80 on a Pi slows itself down
  if (!lines.length) lines.push(["Processor", "not known"]);
  if (hat?.fan) {
    const turning = hat.fan_speed > 0, speed = hat.fan === "pwm" ? `on, ${Math.round(hat.fan_speed * 100)}%` : "on";
    lines.push(["Fan of the HAT", !turning ? `off, starts at ${hat.fan_start} °C` : hat.rpm ? `${speed}, ${hat.rpm} turns a minute` : `${speed}, but no turns are measured: is there a fan?`, turning && hat.rpm ? "good" : ""]);
  } else {
    lines.push(["Fan of the HAT", "not in use"]);
  }
  if (pi.own_fan !== null) lines.push(["Fan of the Pi", pi.own_fan ? `on, ${pi.own_fan} turns a minute` : "off", pi.own_fan ? "good" : ""]);
  return lines;
}

// Colours of the waterfall, weak to strong: dark blue, blue, green, yellow, white.
const COLOURS = Array.from({ length: 256 }, (_, level) => {
  const stops = [[4, 20, 26], [10, 60, 130], [20, 160, 110], [245, 210, 70], [255, 255, 255]];
  const at = level / 255 * (stops.length - 1), i = Math.min(Math.floor(at), stops.length - 2);
  return stops[i].map((c, k) => c + (stops[i + 1][k] - c) * (at - i));
});
// The scopes: MAIN (or the only receiver) and SUB, each with its canvases and what it shows now.
const scopePanes = ["", "-sub"].map((id, rx) => ({
  rx, frame: $("scope-frame" + id), spectrum: $("spectrum" + id), axis: $("axis" + id), waterfall: $("waterfall" + id),
  range: { low: 0, high: 0 }, lastFrame: "", lastAxis: "", // range: for tuning by a click on the spectrum
}));

// Labels under the spectrum, in MHz: the smallest step of 1, 2 or 5 that gives at most 8.
function drawAxis(pane, low, high) {
  const axis = pane.axis, key = `${low}-${high}`;
  axis.hidden = !high;
  if (!high || key === pane.lastAxis) return;
  pane.lastAxis = key;
  const span = high - low;
  let i = 0, step = 100;
  while (span / step > 8) step = [1, 2, 5][++i % 3] * 10 ** (2 + Math.floor(i / 3));
  const places = step < 1000 ? 4 : 3;
  axis.replaceChildren();
  for (let hz = Math.ceil(low / step) * step; hz <= high; hz += step) {
    const at = (hz - low) / span * 100;
    if (at < 4 || at > 96) continue; // half a label would stick out
    const label = document.createElement("span");
    label.style.left = `${at}%`;
    label.textContent = (hz / 1e6).toFixed(places);
    axis.append(label);
  }
}

// The passband window in the Filter frame, as on the radio: the audio spectrum the frame carries
// (200 points over 0..4000 Hz, point 0 is DC) and the filter over it in red, always whole. ``centre``: the
// filter's audio frequency, from the radio's filter centre and VFO (it holds the shift); 0 if not known.
const AUDIO_TOP = 4000;
function drawAudio(af, centre) {
  const box = $("rc-passband");
  if (!box) return;
  box.hidden = !(af && af.length > 1);
  if (box.hidden) return;
  const c = box.querySelector("canvas"), g = c.getContext("2d"), w = c.width, h = c.height;
  const [mode] = rcMode(), width = rcFilterWidth(), sideband = mode === "LSB" || mode === "USB";
  if (mode === "CW") centre = rcPitch(centre); // in CW the filter lies around the pitch, as KP gives it
  if (!centre && sideband) centre = 1500 + (rv("shift", rcRx()) || 0);
  const rtty = mode === "RTTY" && width ? rcRtty(width) : null;
  if (rtty) centre = rtty.middle;
  const filter = !centre || !width ? null : rtty ? rtty.filter : sideband ? rcFilterAudio(centre, width) : rcAudioEdges(centre, width);
  // A fixed scale, as on the radio: 0 is the middle of the filter without the shift (1500 Hz of audio,
  // more for a filter wider than 3000 Hz; the pitch in CW), 3.5 kHz on both sides. The filter moves over
  // it with the shift; the scale only moves when the width or the mode changes it.
  const mid = rtty ? (rtty.mark + rtty.space) / 2 : !sideband ? (filter ? (filter[0] + filter[1]) / 2 : centre || 700)
    : width ? rcAudioEdges(1500, width).reduce((a, b) => a + b) / 2 : 1500;
  const from = mid - 3500, to = mid + 3500;
  const x = (hz) => (hz - from) / (to - from) * w;
  const points = [...af].slice(1), noise = 255 - [...points].sort((a, b) => a - b)[points.length >> 1];
  const level = (v) => Math.max(0, Math.min(255, (255 - v - noise + 12) * 1.6));
  g.clearRect(0, 0, w, h);
  // The roofing filter in grey, behind the rest, around the middle without the shift (the shift
  // moves only the DSP filter): a trapezium like the DSP filter's, its sides at the same angle. A
  // 12 kHz roofing filter is wider than the window.
  const roofing = rcRoofingHz();
  const narrowest = Math.min(filter ? filter[1] - filter[0] : Infinity, roofing || Infinity);
  const slope = Math.min(8, (x(narrowest) - x(0)) / 6);
  if (roofing && centre) {
    const a = x(mid - roofing / 2), b = x(mid + roofing / 2);
    g.beginPath();
    g.moveTo(a, h - 16);
    g.lineTo(a + slope, 6);
    g.lineTo(b - slope, 6);
    g.lineTo(b, h - 16);
    g.fillStyle = "#ffffff26";
    g.fill();
  }
  g.beginPath();
  g.moveTo(x(20), h - 16);
  points.forEach((v, i) => g.lineTo(x((i + 1) * 20), h - 16 - level(v) / 255 * (h - 30)));
  g.lineTo(x(AUDIO_TOP), h - 16);
  g.fillStyle = "#8a9a9e";
  g.fill();
  if (filter) {
    const a = x(filter[0]), b = x(filter[1]);
    g.beginPath();
    g.moveTo(0, h - 16);
    g.lineTo(a, h - 16);
    g.lineTo(a + slope, 6);
    g.lineTo(b - slope, 6);
    g.lineTo(b, h - 16);
    g.lineTo(w, h - 16);
    g.strokeStyle = "#e5392b";
    g.lineWidth = 2;
    g.stroke();
    g.lineWidth = 1;
  }
  // In CW the pitch, as the radio marks it with P.
  if (mode === "CW" && centre) {
    g.fillStyle = "#f0a030";
    g.fillRect(Math.round(x(centre)), 0, 1, h - 15);
    g.font = "bold 9px ui-monospace, monospace";
    g.textAlign = "center";
    g.fillText("P", x(centre), 9);
  }
  // In RTTY the mark and the space, as the radio marks them with M and S.
  if (rtty) {
    g.fillStyle = "#f0a030";
    g.font = "bold 9px ui-monospace, monospace";
    g.textAlign = "center";
    for (const [hz, name] of [[rtty.mark, "M"], [rtty.space, "S"]]) {
      g.fillRect(Math.round(x(hz)), 11, 1, h - 26);
      g.fillText(name, x(hz), 9);
    }
  }
  // The scale: a tick every 500 Hz, numbers every 1000 Hz from the middle, as the radio shows them.
  g.fillStyle = "#ffffff99";
  g.fillRect(0, h - 15, w, 1);
  g.font = "9px ui-monospace, monospace";
  g.textAlign = "center";
  for (let hz = from + 500; hz < to; hz += 500) {
    const big = (hz - mid) % 1000 === 0;
    g.fillRect(Math.round(x(hz)), h - 15, 1, big ? 5 : 3);
    if (big) g.fillText(hz === mid ? "0" : (Math.abs(hz - mid) / 1000).toFixed(1), x(hz), h - 2);
  }
  const roofName = roofing ? (roofing >= 1000 ? `${roofing / 1000} kHz` : `${roofing} Hz`) : "";
  const shift = rtty ? rv("shift", rcRx()) || 0 : sideband && centre ? centre - 1500 : 0;
  box.querySelector("span").textContent = [width ? `WIDTH ${width} Hz` : "", shift ? `SHIFT ${shift > 0 ? "+" : ""}${shift} Hz` : "",
    roofName ? `ROOFING ${roofName}` : ""].filter(Boolean).join("   ");
}

// The width of the roofing filter in use, in Hz, from its name ("3 kHz", "500 Hz"); 0 if not known.
function rcRoofingHz() {
  const code = rv("roofing", rcRx()), found = (rig.model.roofings || []).find(([, c]) => c === code);
  const m = found && /([\d.]+)\s*(k?)Hz/.exec(found[0]);
  return m ? Number(m[1]) * (m[2] ? 1000 : 1) : 0;
}

// The width of the receive filter in Hz; 0 where the mode has no width table.
function rcFilterWidth() {
  const [mode, data] = rcMode(), widths = rcWidths();
  if (!widths.length) return 0;
  return widths[rv("width", rcRx())] || (data ? 3000 : { LSB: 2400, USB: 2400, CW: 500, RTTY: 500 }[mode] || 0);
}

// RTTY in audio Hz: the VFO is the mark (M) at 2125 Hz, the space (S) lies 170 Hz above it, and the filter
// between them, moved by the shift. The same in RTTY-L and RTTY-U: RTTY-L turns the band around, so that
// there the space lies below the mark on the band only. The radio's default mark tone and shift are taken.
function rcRtty(width) {
  const mark = 2125, space = mark + 170, middle = (mark + space) / 2 + (rv("shift", rcRx()) || 0);
  return { mark, space, middle, filter: [middle - width / 2, middle + width / 2] };
}

// The receive filter: the radio's own filter centre, and the width set on the panel ("default":
// the radio's own default, which depends on the roofing filter: taken as 2400 Hz in SSB, 3000 Hz in
// DATA and 500 Hz in CW). [from, to] in Hz, or null.
// The CW pitch in Hz: the radio's KEY PITCH (KP), else ``guess``, else 700 Hz.
function rcPitch(guess) {
  return rv("pitch") || guess || 700;
}

function rcPassband(centre, vfo) {
  if (!centre || !rig) return null;
  const width = rcFilterWidth();
  if (!width) return null;
  const [mode] = rcMode(), sideband = mode === "LSB" || mode === "USB";
  if (mode === "RTTY" && vfo) {
    const [lo, hi] = rcRtty(width).filter;
    return String(rv("mode", rcRx())) === "6" ? [vfo - (hi - 2125), vfo - (lo - 2125)] : [vfo + lo - 2125, vfo + hi - 2125];
  }
  if (mode === "CW" && vfo && Math.abs(centre - vfo) <= 5000) {
    // The filter around the pitch, as the passband window draws it. A signal on the VFO gives the pitch:
    // audio a is the VFO + (a - pitch) in CW-U, the VFO - (a - pitch) in CW-L.
    const pitch = rcPitch(), [lo, hi] = rcAudioEdges(pitch, width);
    return String(rv("mode", rcRx())) === "7" ? [vfo - (hi - pitch), vfo - (lo - pitch)] : [vfo + lo - pitch, vfo + hi - pitch];
  }
  if (!sideband || !vfo || Math.abs(centre - vfo) > 5000) return [centre - width / 2, centre + width / 2];
  // In audio, as the passband window draws it; then back to the band, on the side of the sideband.
  const [lo, hi] = rcFilterAudio(Math.abs(centre - vfo), width), up = centre >= vfo;
  return up ? [vfo + lo, vfo + hi] : [vfo - hi, vfo - lo];
}

// The filter's edges in audio Hz. The radio gives 1500 Hz (plus the shift) as the centre at every
// width, but a filter cannot pass below 0 Hz: the audio spectrum shows that a 4000 Hz filter passes
// up to 4000 Hz, so a filter that would start below 0 Hz starts at 0 Hz and keeps its width.
function rcAudioEdges(centre, width) {
  const lo = centre - width / 2;
  return lo < 0 ? [0, width] : [lo, lo + width];
}

// A sideband filter in audio Hz, from the radio's centre (1500 Hz plus the shift): the filter without
// the shift, moved by the shift as a whole, as the radio's own window shows it.
function rcFilterAudio(centre, width) {
  const shift = centre - 1500, [lo, hi] = rcAudioEdges(1500, width);
  return [lo + shift, hi + shift];
}

// In CENTER the radio centres its picture on the filter, shift included, so the picture moves when the
// shift does. Keep it still: back to the picture without the shift, with blank points where the radio
// sent none. With the radio's menu SCOPE CTR on the carrier the picture stands still by itself.
// Returns [row, low, high].
function rcStillPicture(row, vfo, low, high, mode, filter) {
  const [rxMode] = rcMode();
  if (mode !== "CENTER" || !filter || !vfo || !row.length || high <= low || (rxMode !== "LSB" && rxMode !== "USB"))
    return [row, low, high];
  if (Math.abs((low + high) / 2 - filter) > 200) return [row, low, high]; // centred on the carrier
  const shift = Math.abs(filter - vfo) - 1500;
  if (!shift || Math.abs(shift) > 2000) return [row, low, high];
  const moved = filter > vfo ? shift : -shift; // Hz the picture moved by
  const k = Math.round(moved / ((high - low) / row.length));
  const still = new Uint8Array(row.length).fill(255); // 255: nothing (the levels are upside down)
  for (let i = 0; i < row.length; i++) if (i - k >= 0 && i - k < row.length) still[i] = row[i - k];
  return [still, low - moved, high - moved];
}

function drawScope(pane, row, vfo, low, high, passband) {
  // The radio's levels are upside down. Spread what is above the noise over the full range.
  const noise = 255 - [...row].sort((a, b) => a - b)[row.length >> 1];
  const levels = [...row].map((v) => Math.max(0, Math.min(255, (255 - v - noise + 12) * 1.6)));
  const top = pane.spectrum, g = top.getContext("2d"), fall = pane.waterfall;
  if (top.width !== row.length) top.width = fall.width = row.length; // 792 with a known range, else 850
  g.clearRect(0, 0, top.width, top.height);
  if (high && passband && passband[1] > low && passband[0] < high) { // the receive filter, in grey
    const x = (hz) => Math.max(0, Math.min(top.width, (hz - low) / (high - low) * (top.width - 1)));
    g.fillStyle = "#ffffff2e";
    g.fillRect(x(passband[0]), 0, Math.max(1, x(passband[1]) - x(passband[0])), top.height);
  }
  g.beginPath();
  g.moveTo(0, top.height);
  levels.forEach((v, x) => g.lineTo(x, top.height - 2 - v / 255 * (top.height - 12)));
  g.lineTo(top.width, top.height);
  g.fillStyle = "#14808f";
  g.fill();
  g.strokeStyle = "#a5ecf5";
  g.stroke();
  if (high && vfo >= low && vfo <= high) { // where the radio is tuned
    const x = Math.round((vfo - low) / (high - low) * (top.width - 1)) + 0.5;
    g.beginPath();
    g.moveTo(x, 0);
    g.lineTo(x, top.height);
    g.strokeStyle = "#f2594b";
    g.stroke();
  }
  const w = fall.getContext("2d");
  w.drawImage(fall, 0, 2);
  const line = w.createImageData(fall.width, 2);
  for (let i = 0; i < line.width * 2; i++) line.data.set([...COLOURS[Math.round(levels[i % line.width])], 255], i * 4);
  w.putImageData(line, 0, 0);
}

const spanName = (hz) => (hz >= 1e6 ? `${hz / 1e6} MHz` : `${hz / 1e3} kHz`);

const SCOPE_MODES = ["", "CENTER", "CURSOR", "FIX"];
const SCOPE_HEAD = 24; // frame, VFO, low, high (4 bytes each, big-endian), mode, audio points, receiver, 1 spare, filter centre

// The scope streams only while the panel has control: Start control starts it (and the sound),
// Stop control ends both.
let scopeOn = false;
const scopeShown = () => scopeOn && rigShown();

function scopeRun(on) {
  if (on === scopeOn) return;
  scopeOn = on;
  if (on) {
    $("no-scope").textContent = "Waiting for scope data…";
    scopeSocket();
  } else {
    closeSocket();
    clearTimeout(timer);
    scopeBlank();
    if (sound) soundStop(); // the sound too: only while you have control
  }
}

function scopeBlank() {
  if ($("rc-passband")) $("rc-passband").hidden = true;
  for (const pane of scopePanes) {
    pane.lastFrame = "";
    pane.range = { low: 0, high: 0 };
    drawAxis(pane, 0, 0);
    for (const canvas of [pane.spectrum, pane.waterfall]) canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
  }
  $("no-scope").textContent = "Start control to show the scope.";
  $("no-scope").hidden = false;
}

function showScope(row, frame, vfo, low, high, mode, filter, af, rx = 0) {
  const pane = scopePanes[rx], fresh = row.length > 0 && frame !== pane.lastFrame;
  pane.lastFrame = frame;
  $("no-scope").hidden = row.length > 0;
  if ($("radio").hidden) return; // drawn again when it is shown
  // The filter window shows the receiver the keys act on, whichever scopes are shown.
  if (fresh && rx === rcRx()) drawAudio(af, filter && vfo ? Math.abs(filter - vfo) : 0);
  rcFor(rx, () => {
    [row, low, high] = rcStillPicture(row, vfo, low, high, mode, filter);
    pane.range = { low, high };
    if (pane.frame.hidden) return;
    drawAxis(pane, low, high);
    if (fresh) drawScope(pane, row, vfo, low, high, rcPassband(filter, vfo));
  });
}

// Which scopes of an FTDX101 are shown: "main", "sub" or "dual"; kept in this browser.
let rcScopes = "dual";
try { rcScopes = localStorage.getItem("rc-scopes") || "dual"; } catch { /* no storage: both */ }

function rcScopeView(view) {
  rcScopes = view;
  try { localStorage.setItem("rc-scopes", view); } catch { /* not kept */ }
  rcScopeLayout();
  rcShow();
}

function rcScopeLayout() {
  const two = rig.model.two_rx, shown = !two ? [true, false] : [rcScopes !== "sub", rcScopes !== "main"];
  scopePanes.forEach((pane, rx) => {
    if (pane.frame.hidden && shown[rx]) pane.waterfall.getContext("2d").clearRect(0, 0, pane.waterfall.width, pane.waterfall.height);
    pane.frame.hidden = !shown[rx];
  });
  $("scopes").classList.toggle("dual", shown[0] && shown[1]);
}

// The span and mode of one scope; ``rx`` undefined for a radio with one receiver.
function rcScopeKeys(span, mode, rx) {
  const at = rx ? 1 : undefined; // MAIN's settings have no number in their name
  span.replaceChildren(...RC_SPANS.map((hz, i) => rcEl("option", { value: i, textContent: spanName(hz) })));
  span.onchange = () => rcSend({ set: "span", value: Number(span.value), rx: rx ?? 0 });
  mode.onclick = () => rcSend({ set: "scope_mode", value: ((rv("scope_mode", at) ?? 0) + 1) % 3, rx: rx ?? 0 });
  rigViews.push(() => {
    const width = rv("span", at);
    if (width !== undefined && document.activeElement !== span) span.value = width;
    mode.textContent = ["CENTER", "CURSOR", "FIX"][rv("scope_mode", at) ?? 0];
    span.disabled = mode.disabled = rcBusy();
  });
}

// The bar above the scope; on an FTDX101 each scope has a head of its own: the receiver (press it to
// work on that one), its span, its mode and its frequency.
function rcScopeBar() {
  const two = rig.model.two_rx;
  $("rc-span-label").hidden = $("rc-smode").hidden = two;
  $("rc-view").hidden = !two;
  $("rc-view").replaceChildren();
  for (const { frame } of scopePanes) {
    frame.querySelector(".scope-head").hidden = !two;
    frame.querySelector(".scope-head").replaceChildren();
  }
  if (!two) {
    rcScopeKeys($("rc-span"), $("rc-smode"));
  } else {
    for (const view of ["main", "sub", "dual"]) {
      const key = rcEl("button", { type: "button", className: "rc-key", textContent: view === "dual" ? "BOTH" : view.toUpperCase() });
      key.onclick = () => rcScopeView(view);
      rigViews.push(() => { key.classList.toggle("on", rcScopes === view); key.setAttribute("aria-pressed", rcScopes === view); });
      $("rc-view").append(key);
    }
    $("rc-view").prepend(rcEl("span", { textContent: "Scope" }));
    for (const { rx, frame } of scopePanes) {
      const name = rx ? "SUB" : "MAIN", span = rcEl("select"), hz = rcEl("output");
      const mode = rcEl("button", { type: "button", className: "rc-key" });
      span.setAttribute("aria-label", `Span of ${name}`);
      rcScopeKeys(span, mode, rx);
      rigViews.push(() => { hz.textContent = rcHz(rcFreq(rx)); });
      frame.querySelector(".scope-head").append(
        rcKey(name, () => rcSend({ set: "vfo", value: rx }), () => (rig.values.vfo === 1 ? 1 : 0) === rx), span, mode, hz);
    }
  }
  rcScopeLayout();
}

// The Pi pushes each new frame over a web socket; without one the page asks ten times a second.
function scopeSocket() {
  const ws = openSocket("/api/ws/scope");
  let opened = false;
  ws.onopen = () => { opened = true; showError(null); };
  ws.onmessage = (event) => {
    const v = new DataView(event.data), audio = v.byteLength >= SCOPE_HEAD ? v.getUint8(17) : 0;
    const row = new Uint8Array(event.data, SCOPE_HEAD, Math.max(0, v.byteLength - SCOPE_HEAD - audio));
    const af = new Uint8Array(event.data, v.byteLength - audio, audio);
    showScope(row, String(v.getUint32(0)), v.getUint32(4), v.getUint32(8), v.getUint32(12), SCOPE_MODES[v.getUint8(16)] || "", v.byteLength >= SCOPE_HEAD ? v.getUint32(20) : 0, af,
      v.byteLength >= SCOPE_HEAD ? v.getUint8(18) : 0);
  };
  ws.onclose = (event) => {
    socket = null;
    if (!scopeShown()) return;
    if (event.code === 4001) return show("login");
    if (opened) { // it worked: try again soon
      showError(new Error("The Pi does not answer."));
      timer = setTimeout(scopeSocket, 2000);
    } else {
      scope(); // no web socket here: ask instead
    }
  };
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
      const header = (name) => Number(response.headers.get(name)) || 0;
      const frame = response.headers.get("X-Frame"), vfo = header("X-VFO");
      const low = header("X-Low"), high = header("X-High"), mode = response.headers.get("X-Mode");
      showScope(row, frame, vfo, low, high, mode, header("X-Filter"), null, header("X-RX"));
      if (!row.length) wait = 1000;
      showError(null);
    }
  } catch {
    showError(new Error("The Pi does not answer."));
    wait = 3000;
  }
  if (scopeShown()) timer = setTimeout(scope, wait);
}

// --------------------------------------------------------------- radio panel
// The layout of ShackAssistant's Radio Control window: scope on top, then two rows of frames.
// The Pi sends the radio's state over a web socket; every key sends one request back.

let rigSocket = null;
let rigTimer = 0;
let rig = null; // { model, values, user }
let rigViews = []; // each shows one part of the state
const rigHeld = new WeakMap(); // control -> until when the radio's value must not overwrite what is being set
const RC_MODE_OF = {
  1: ["LSB", 0], 2: ["USB", 0], 3: ["CW", 0], 4: ["FM", 0], 5: ["AM", 0], 6: ["RTTY", 0], 7: ["CW", 0], 8: ["LSB", 1],
  9: ["RTTY", 0], A: ["FM", 1], B: ["FM", 0], C: ["USB", 1], D: ["AM", 0], E: ["PSK", 0], F: ["FM", 1],
};
const RC_STEPS = [1, 10, 50, 100, 500, 1000, 2500, 5000, 10000];
const RC_SPANS = [1e3, 2e3, 5e3, 1e4, 2e4, 5e4, 1e5, 2e5, 5e5, 1e6]; // SS05 index 0..9, the whole width
const RC_AGC = ["OFF", "FAST", "MID", "SLOW", "AUTO", "AUTO-F", "AUTO-M", "AUTO-S"];
const RC_ALC_TOP = 28; // RM4 at the top of the radio's ALC zone (measured on the FTDX10)

function closeRig() {
  $("rc-ask").close();
  document.title = pageTitle;
  clearTimeout(rigTimer);
  if (!rigSocket) return;
  rigSocket.onclose = rigSocket.onmessage = null;
  rigSocket.close();
  rigSocket = null;
}

function rigConnect() {
  closeRig();
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws/rig`);
  rigSocket = ws;
  ws.onmessage = (event) => {
    const m = JSON.parse(event.data);
    if (m.type === "hello") {
      rig = { model: m.model, values: m.values, user: m.user, control: m.control, swr: m.swr, asking: m.asking };
      rcBuild();
    } else if (m.type === "state" && rig) {
      Object.assign(rig.values, m.values);
      rig.user = m.user;
      rig.control = m.control;
      rig.swr = m.swr;
      rig.asking = m.asking;
    } else if (m.type === "error") {
      showError(new Error(m.text));
      clearTimeout(rcErrorTimer);
      rcErrorTimer = setTimeout(() => showError(null), 5000);
    }
    rcShow();
  };
  ws.onclose = (event) => {
    rigSocket = null;
    if (!rigShown()) return;
    if (event.code === 4001) return show("login");
    showError(new Error("The Pi does not answer."));
    rigTimer = setTimeout(rigConnect, 2000);
  };
}
let rcErrorTimer = 0;

function rcSend(request) {
  if (rigSocket && rigSocket.readyState === WebSocket.OPEN) rigSocket.send(JSON.stringify(request));
}

const rv = (name, rx) => rig.values[rx === undefined ? name : name + rx];
let rcAs = null; // drawing the scope of this receiver, whichever the keys act on
const rcRx = () => (rig.model.two_rx ? rcAs ?? (rig.values.vfo === 1 ? 1 : 0) : 0); // the receiver the keys act on
function rcFor(rx, draw) {
  rcAs = rx;
  try { draw(); } finally { rcAs = null; }
}
const rcSub = () => (rcRx() ? 1 : undefined); // for settings with a "1" in their name for SUB only (span1, tone1)
const rcMode = (rx = rcRx()) => RC_MODE_OF[rv("mode", rx)] || ["USB", 0];
const rcBusy = () => !rig.control || rig.user !== ""; // the keys work only after "Start control"
function rcDead(name) {
  const [mode, data] = rcMode();
  return (rig.model.dead[data && (mode === "LSB" || mode === "USB") ? "DATA" : mode] || []).includes(name);
}
function rcFreq(rx = rcRx()) { // the frequency of the VFO the keys act on
  const b = rig.model.two_rx ? rx === 1 : rig.values.vfo === 1;
  return rv(b ? "freq_b" : "freq_a");
}
const rcHeld = (control) => (rigHeld.get(control) || 0) > Date.now();
const rcHold = (control) => rigHeld.set(control, Date.now() + 1500);

function rcEl(tag, props = {}, ...children) {
  const e = Object.assign(document.createElement(tag), props);
  e.append(...children);
  return e;
}

function rcFrame(title, ...children) {
  return rcEl("fieldset", {}, rcEl("legend", { textContent: title }), ...children);
}

// A key. ``on`` says when it is lit, ``off`` when it is greyed (besides while another program has the radio).
function rcKey(label, click, on, off) {
  const b = rcEl("button", { type: "button", className: "rc-key", textContent: label });
  b.onclick = click;
  rigViews.push(() => {
    if (on) b.classList.toggle("on", Boolean(on()));
    b.disabled = rcBusy() || Boolean(off && off());
  });
  return b;
}

// A key that switches a setting on and off: ``name`` with ``rx`` per receiver (or none for the whole radio).
function rcToggle(label, name, rx, dead = name) {
  const at = () => (rx === "cur" ? rcRx() : rx);
  return rcKey(label, () => rcSend({ set: name, value: rv(name, at()) ? 0 : 1, rx: at() ?? 0 }),
    () => rv(name, at()), () => rcDead(dead));
}

// A key that steps through ``labels``; it shows the radio's value.
function rcCycle(prefix, name, labels, next, rx = "cur") {
  const at = () => (rx === "cur" ? rcRx() : rx === "sub" ? rcSub() : rx);
  const b = rcKey(prefix, () => rcSend({ set: name, value: next(rv(name, at()) ?? 0), rx: at() ?? 0 }),
    () => (rv(name, at()) ?? 0) > 0, () => rcDead(name));
  rigViews.push(() => { b.textContent = `${prefix} ${labels[rv(name, at()) ?? 0] ?? ""}`.trim(); });
  return b;
}

// A slider; sends while it moves, at most every 120 ms. ``shown`` turns the value into its label;
// with ``reset`` a small key after it puts back that value.
function rcSlider(label, name, rx, min, max, opts = {}) {
  const at = () => (rx === "cur" ? rcRx() : rx);
  const input = rcEl("input", { type: "range", min, max, step: opts.step || 1 });
  input.setAttribute("aria-label", label);
  const out = rcEl("output");
  let wait = 0, pending = false;
  const send = () => {
    rcHold(input);
    if (wait) { pending = true; return; }
    rcSend({ set: name, value: Number(input.value), rx: at() ?? 0, ...(opts.extra || {}) });
    wait = setTimeout(() => { wait = 0; if (pending) { pending = false; send(); } }, 120);
  };
  input.oninput = () => { out.textContent = (opts.shown || String)(Number(input.value)); send(); };
  rigViews.push(() => {
    const value = rv(name, at());
    if (opts.range) [input.min, input.max] = opts.range();
    if (value !== undefined && !rcHeld(input)) input.value = opts.from ? opts.from(value) : value;
    if (!rcHeld(input)) out.textContent = value === undefined ? "–" : (opts.shown || String)(Number(input.value));
    input.disabled = rcBusy() || rcDead(opts.dead || name) || Boolean(opts.off && opts.off());
  });
  const wrap = rcEl("div", { className: opts.vertical ? "rc-slider" : "rc-hslider" });
  if (opts.vertical) wrap.append(out, input, rcEl("span", { textContent: label }));
  else wrap.append(rcEl("span", { textContent: label }), input, out);
  if (opts.reset !== undefined && !opts.vertical) {
    const back = rcEl("button", { type: "button", className: "rc-reset", textContent: "↺", title: `${label}: back to ${(opts.shown || String)(opts.reset)}` });
    back.setAttribute("aria-label", back.title);
    back.onclick = () => rcSend({ set: name, value: opts.reset, rx: at() ?? 0, ...(opts.extra || {}) });
    rigViews.push(() => { back.disabled = input.disabled || Number(input.value) === opts.reset; });
    wrap.classList.add("rc-resettable");
    wrap.append(back);
  }
  return wrap;
}

// 14.074.000 for 14074000 Hz.
function rcHz(hz) {
  if (!hz) return "–.–––.–––";
  const s = String(hz).padStart(7, "0");
  return `${s.slice(0, -6)}.${s.slice(-6, -3)}.${s.slice(-3)}`;
}

// What is typed into a frequency field: MHz below 100, kHz below 100 000, else Hz. Dots between groups are fine.
function rcParse(text) {
  const t = text.trim().replace(",", ".");
  if (/^\d+\.\d{3}\.\d{1,3}$/.test(t)) return Number(t.replaceAll(".", "").padEnd(t.split(".")[0].length + 6, "0"));
  const n = Number(t);
  if (!Number.isFinite(n) || n <= 0) return null;
  return Math.round(n < 100 ? n * 1e6 : n < 1e5 ? n * 1e3 : n);
}

const rcStep = () => Number($("rc-step").value) || 100;

function rcTune(hz, vfo, rx) {
  if (!hz || rcBusy()) return;
  rcSend({ set: "freq", value: Math.round(hz), ...(vfo ? { vfo } : {}), rx: rx ?? rcRx() });
}

// The wheel steps from where the last turn went, not from the frequency the radio last reported:
// that comes a moment later, and every notch in between would step from the same place again.
// Notches that come quickly are sent together.
let rcWheel = { key: "", hz: 0, at: 0, timer: 0 };
function rcWheelTune(event, key, from, vfo, rx) {
  event.preventDefault();
  if (!from || rcBusy() || !event.deltaY) return;
  const now = performance.now(), step = rcStep();
  const base = rcWheel.key === key && now - rcWheel.at < 800 ? rcWheel.hz : Math.round(from / step) * step;
  Object.assign(rcWheel, { key, hz: base + Math.sign(-event.deltaY) * step, at: now });
  if (!rcWheel.timer) rcWheel.timer = setTimeout(() => { rcWheel.timer = 0; rcTune(rcWheel.hz, vfo, rx); }, 80);
}

// One VFO: its name, its frequency (type it, or turn the wheel over it), and the S meter.
function rcVfo(label, key, vfo, rx, selected) {
  const field = rcEl("input", { className: "rc-freq", inputMode: "decimal", enterKeyHint: "go", autocomplete: "off" });
  let typed = false;
  const tune = () => { if (typed) rcTune(rcParse(field.value), vfo, rx); typed = false; };
  field.setAttribute("aria-label", `${label} frequency`);
  field.onfocus = () => { typed = false; field.select(); };
  field.oninput = () => { typed = true; };
  field.onkeydown = (event) => {
    if (event.key === "Enter") { tune(); field.blur(); }
    if (event.key === "Escape") { typed = false; field.blur(); }
  };
  // The number keys of a phone can lack Enter, as on an iPhone: there, leaving the field tunes too. Not when only the
  // app is left: the field then stays the active one.
  field.onblur = () => { if (document.activeElement !== field && matchMedia("(pointer: coarse)").matches) tune(); };
  field.onwheel = (event) => rcWheelTune(event, key, rv(key), vfo, rx);
  rigViews.push(() => {
    if (document.activeElement !== field) field.value = rcHz(rv(key));
    field.classList.toggle("other", !selected());
    field.disabled = rcBusy();
  });
  return [rcEl("span", { className: "name", textContent: label }), field];
}

// A segmented meter bar: ``value`` 0..1 of the scale, red from ``red``.
function rcBar(colour, red = 1) {
  const bar = rcEl("div", { className: "rc-bar" });
  bar.style.setProperty("--col", colour);
  bar.style.setProperty("--red", `${red * 100}%`);
  return bar;
}
function rcSetBar(bar, part, red = 1) {
  const p = Math.max(0, Math.min(1, part || 0));
  bar.style.setProperty("--pos", `${p * 100}%`);
  bar.classList.toggle("over", p > red);
}

function rcSMeter(rx) {
  const bar = rcBar("#00c8a0", 0.5), out = rcEl("output");
  rigViews.push(() => {
    const s = rv("s", rx) ?? 0; // 0..255, S9 at about 128
    rcSetBar(bar, s / 255, 0.5);
    out.textContent = s <= 128 ? `S${Math.round(s / 128 * 9)}` : `S9+${Math.round((s - 128) / 127 * 60)}`;
  });
  return rcEl("div", { className: "rc-meter" }, rcEl("b", { textContent: "S" }), bar, out);
}

// The SWR meter's reading as SWR, between the points of the model's calibration.
function rcSwr(v) {
  const points = rig.model.swr_points, i = points.findIndex(([at]) => at >= v);
  if (i < 0) return `>${points.at(-1)[1].toFixed(0)}`;
  if (!i) return points[0][1].toFixed(1);
  const [[v0, s0], [v1, s1]] = [points[i - 1], points[i]];
  return (s0 + (v - v0) / (v1 - v0) * (s1 - s0)).toFixed(1);
}

// The SWR warning. Not a modal dialog: that would take the PTT key out of the operator's hand.
let swrRead = false; // OK pressed on "stopped"
function rcSwrShow() {
  const box = $("rc-swr"), w = rig.swr, bar = $("rc-swr-bar");
  if (!w || !w.stopped) swrRead = false;
  const show = Boolean(w) && !(w.stopped && swrRead);
  const counting = show && w.left !== null;
  if (counting) {
    if (bar.hidden) { // full first, then it runs down
      bar.hidden = false;
      bar.firstElementChild.style.width = `${w.left / w.of * 100}%`;
      void bar.offsetWidth;
    }
    bar.firstElementChild.style.width = `${Math.max(0, w.left - 1) / w.of * 100}%`; // a second ahead: the transition takes one
  } else bar.hidden = true;
  $("rc-swr-left").hidden = !counting;
  $("rc-swr-ok").hidden = !(show && w.stopped);
  if (show) {
    const set = (id, text) => { if ($(id).textContent !== text) $(id).textContent = text; };
    set("rc-swr-title", w.stopped ? "⚠ Transmission stopped: high SWR" : "⚠ High SWR");
    set("rc-swr-value", rcSwr(w.value));
    set("rc-swr-left", counting ? `${w.left} s` : "");
    set("rc-swr-text", w.stopped ? `The SWR stayed too high for ${w.of} seconds. Check the antenna, the tuner and the band before you transmit again.` :
      counting ? "Release PTT. If you keep it pressed, the transmission is stopped when the bar is empty." :
      "Stop transmitting now. The radio is keyed at the radio itself, so it cannot be stopped from here.");
  }
  box.hidden = !show;
}
$("rc-swr-ok").onclick = () => { swrRead = true; rcSwrShow(); };

function rcMeters() {
  const rows = [
    ["PWR", "po", "#4696f5", 1, (v) => `${Math.round(v / 255 * rig.model.max_power)} W`],
    ["ALC", "alc", "#3ccd6e", 120 / 255, (v) => `${Math.round(v / RC_ALC_TOP * 100)} %`, 255 / 120 * RC_ALC_TOP],
    ["SWR", "swr", "#ebbe3c", rig.model.swr_limit / 255, rcSwr],
    ["COMP", "comp", "#b478f0", 0.6, (v) => `${Math.round(v / 255 * 30)} dB`],
    ["ID", "id", "#f08c46", 0.8, (v) => `${Math.round(v / 255 * 25)} A`],
    ["VD", "vd", "#5ac8d2", 1, (v) => (rig.model.volts ? `${(v / 255 * 17.5).toFixed(1)} V` : `${Math.round(v / 255 * 100)} %`)],
  ];
  return rcFrame("Meters", ...rows.map(([label, key, colour, red, shown, scale = 255]) => {
    const bar = rcBar(colour, red), out = rcEl("output");
    rigViews.push(() => {
      const v = rv(key);
      rcSetBar(bar, (v ?? 0) / scale, red);
      bar.classList.toggle("dim", !rv("tx") && key !== "vd" && key !== "id");
      out.textContent = v === undefined ? "–" : shown(v);
    });
    return rcEl("div", { className: "rc-meter" }, rcEl("b", { textContent: label }), bar, out);
  }));
}

function rcBands(rx, title) {
  const grid = rcEl("div", { className: "rc-grid" });
  grid.style.gridTemplateColumns = "repeat(4, minmax(0, 1fr))";
  for (const [name, , low, high] of rig.model.bands)
    grid.append(rcKey(name.replace("m", ""), () => rcSend({ set: "band", value: name, rx }), () => {
      const hz = rcFreq(rx);
      return hz >= low && hz <= high;
    }));
  return title ? [rcEl("div", { className: "rc-sub", textContent: title }), grid] : [grid];
}

// The keys of the radio's own MODE menu, in its order, with their MD codes.
const RC_MODE_KEYS = [
  ["LSB", "1"], ["USB", "2"], ["CW-L", "7"], ["CW-U", "3"], ["AM", "5"], ["AM-N", "D"], ["FM", "4"], ["FM-N", "B"],
  ["DATA-L", "8"], ["DATA-U", "C"], ["DATA-FM", "A"], ["D-FM-N", "F"], ["RTTY-L", "6"], ["RTTY-U", "9"], ["PSK", "E"],
];

function rcModes() {
  const grid = rcEl("div", { className: "rc-grid rc-modes" });
  grid.style.gridTemplateColumns = "repeat(4, minmax(0, 1fr))";
  for (const [name, code] of RC_MODE_KEYS)
    grid.append(rcKey(name, () => rcSend({ set: "mode", value: name, rx: rcRx() }), () => String(rv("mode", rcRx())) === code));
  return rcFrame("Mode", grid);
}

function rcVfos() {
  const m = rig.model, grid = rcEl("div", { className: "rc-vfo" });
  const keys = rcEl("div", { className: "rc-grid" });
  if (m.two_rx) {
    grid.append(...rcVfo("MAIN", "freq_a", "a", 0, () => rig.values.vfo !== 1), rcEl("span"), rcSMeter(0));
    grid.append(...rcVfo("SUB", "freq_b", "b", 1, () => rig.values.vfo === 1), rcEl("span"), rcSMeter(1));
    keys.style.gridTemplateColumns = "repeat(6, minmax(0, 1fr))";
    keys.append(
      rcKey("MAIN", () => rcSend({ set: "vfo", value: 0 }), () => rig.values.vfo !== 1),
      rcKey("SUB", () => rcSend({ set: "vfo", value: 1 }), () => rig.values.vfo === 1),
      rcKey("DUAL", () => rcSend({ set: "dual", value: rig.values.dual ? rcRx() : 2 }), () => rig.values.dual),
      rcKey("M=S", () => rcSend({ set: "a_to_b" })),
      rcKey("M⇄S", () => rcSend({ set: "swap" })),
      rcKey("SPLIT", () => rcSend({ set: "split", value: rig.values.split ? 0 : 1 }), () => rig.values.split));
  } else {
    grid.append(...rcVfo("VFO A", "freq_a", "a", 0, () => rig.values.vfo !== 1));
    grid.append(...rcVfo("VFO B", "freq_b", "b", 0, () => rig.values.vfo === 1), rcEl("span"), rcSMeter(0));
    keys.style.gridTemplateColumns = "repeat(4, minmax(0, 1fr))";
    keys.append(
      rcKey("A/B", () => rcSend({ set: "vfo", value: rig.values.vfo === 1 ? 0 : 1 }), () => rig.values.vfo === 1),
      rcKey("A=B", () => rcSend({ set: "a_to_b" })),
      rcKey("A⇄B", () => rcSend({ set: "swap" })),
      rcKey("SPLIT", () => rcSend({ set: "split", value: rig.values.split ? 0 : 1 }), () => rig.values.split));
  }
  const frame = rcFrame("VFO", grid, keys);
  keys.classList.add("rc-vfo-keys");
  rcVfoFrame = frame;
  frame.style.flex = "2 1 340px";
  return frame;
}

function rcReceive() {
  const m = rig.model, rxs = m.two_rx ? [0, 1] : [0];
  const sliders = rcEl("div", { className: "rc-sliders" });
  for (const rx of rxs) {
    const tag = m.two_rx ? (rx ? " S" : " M") : "";
    sliders.append(
      rcSlider("AF" + tag, "af", rx, 0, 255, { vertical: true, shown: rcPct255 }),
      rcSlider("RF" + tag, "rf", rx, 0, 255, { vertical: true, shown: rcPct255 }),
      rcSlider("SQL" + tag, "sql", rx, 0, 100, { vertical: true, shown: rcPct }));
  }
  const keys = rcEl("div", { className: "rc-grid" });
  keys.style.gridTemplateColumns = "repeat(2, minmax(0, 1fr))";
  const agc = rcCycle("AGC", "agc", RC_AGC, (v) => (v >= 4 ? 1 : v + 1));
  agc.style.gridColumn = "1 / -1"; // a row of its own: "AGC AUTO-M" does not fit in a third
  keys.append(agc, rcToggle("NB", "nb", "cur"), rcToggle("NR", "nr", "cur"));
  const frame = rcFrame("Receive", sliders, keys);
  frame.style.flex = m.two_rx ? "2 1 300px" : "1 1 170px";
  return frame;
}

function rcRf() {
  const m = rig.model, keys = [
    rcCycle("", "preamp", ["P.AMP", "AMP1", "AMP2"], (v) => (v + 1) % 3),
    rcCycle("ATT", "att", ["OFF", "6dB", "12dB", "18dB"], (v) => (v + 1) % 4),
    rcKey("IP+", () => rcSend({ set: "preamp", value: 0, rx: rcRx() }), () => rv("preamp", rcRx()) === 0),
    // Switching the tuner on, and a tune, ask first: an external tuner or amplifier may not be set for it.
    rcKey("TUNER", async () => {
      const on = !rv("tuner");
      if (on && !await rcWarn("This switches the radio's internal tuner on. Its next tune transmits a carrier.",
        "Switch the tuner on")) return;
      rcSend({ set: "tuner", value: on ? 1 : 0, rx: 0 });
    }, () => rv("tuner"), () => rcDead("tuner")),
    // A tune transmits a few seconds; the radio stops it by itself, a second press stops it sooner.
    rcKey("TUNE", async () => {
      if (rv("tuner") !== 2 && !await rcWarn("TUNE makes the radio transmit a carrier for a few seconds while the internal tuner tunes.",
        "Transmit and tune")) return;
      rcSend({ set: "tune" });
    }, () => rv("tuner") === 2),
  ];
  if (m.antennas) keys.push(rcCycle("ANT", "ant", ["", "1", "2", "3"], (v) => (v % m.antennas) + 1, "sub"));
  const frame = rcFrame("RF", ...keys);
  frame.style.flex = "0 0 92px";
  return frame;
}

// Levels as the radio's own display shows them.
const rcPct = (v) => `${v} %`;
const rcPct255 = (v) => `${Math.round(v / 255 * 100)} %`;
const RC_BPF = ["50-3050 Hz", "100-2900", "200-2800", "300-2700", "400-2600"];
const RC_EQ_BASE = [0, 0, 600, 1400]; // band 1..3: the first step is 100, 700 and 1500 Hz
let rcEqView = null; // "eq" or "peq": which EQ the EQ SET window shows; null = the one that works now

// A key that opens a small window under it (MIC SET, EQ SET, VOX SET), as in ShackAssistant.
function rcPop(label, ...children) {
  const box = rcEl("details", { className: "rc-pop" });
  const key = rcEl("summary", { className: "rc-key", textContent: `${label} ▾` });
  box.append(key, rcEl("div", {}, ...children));
  box.addEventListener("toggle", () => { if (box.open) rcPlace(box); });
  rigViews.push(() => { key.classList.toggle("busy", rcBusy()); });
  return box;
}

// An open window goes where the page has room: under its key, or above it when there is more room
// there, and moved sideways to stay inside the window; when neither side has room, it scrolls.
function rcPlace(box) {
  const pop = box.lastElementChild;
  pop.style.top = pop.style.bottom = pop.style.left = pop.style.maxHeight = pop.style.overflowY = "";
  if (getComputedStyle(pop).position !== "absolute") return; // a phone: in line with the page
  pop.style.left = "0";
  const margin = 8, key = box.getBoundingClientRect(), { height, width } = pop.getBoundingClientRect(), zoom = box.currentCSSZoom ?? 1;
  const below = rcViewBottom() - key.bottom - margin, above = key.top - margin;
  if (height > below && above > below) {
    pop.style.top = "auto";
    pop.style.bottom = "100%";
  }
  const room = Math.max(above, below);
  if (height > room) {
    pop.style.maxHeight = `${Math.max(room, 120) / zoom}px`;
    pop.style.overflowY = "auto";
  }
  const right = key.left + width - (document.documentElement.clientWidth - margin);
  const shift = right > 0 ? Math.min(right, key.left - margin) : 0;
  pop.style.left = `${-shift / zoom}px`;
}

// The bottom of the page that can be seen: a browser window taller than the screen hides its lower
// part behind the taskbar, though the page still counts it as in view.
function rcViewBottom() {
  if (!outerHeight || !screen.availHeight || document.fullscreenElement || matchMedia("(display-mode: fullscreen)").matches) return innerHeight;
  const hidden = screenY + outerHeight - ((screen.availTop ?? 0) + screen.availHeight);
  return innerHeight - Math.min(Math.max(hidden, 0), innerHeight / 2);
}

addEventListener("resize", () => { for (const box of document.querySelectorAll("#rc details.rc-pop[open]")) rcPlace(box); });

// One of the radio's TX audio menus as a slider.
function rcMenuSlider(label, key, shown, off) {
  const [low, high] = rig.model.tx_menus[key];
  return rcSlider(label, key, undefined, low, high, { extra: { set: "menu", key }, shown, off });
}

// Choices as a row of keys, the one the radio has lit.
function rcChoices(label, labels, value, choose, off) {
  const row = rcEl("div", { className: "rc-choices" });
  row.append(rcEl("span", { textContent: label }));
  const keys = rcEl("div", { className: "rc-grid" });
  keys.style.gridTemplateColumns = `repeat(${labels.length > 4 ? 3 : labels.length}, minmax(0, 1fr))`;
  labels.forEach((text, i) => keys.append(rcKey(text, () => choose(i), () => value() === i, off)));
  row.append(keys);
  return row;
}

// The TX BPF menu of the mode the radio is in; none in CW, FM and RTTY.
function rcBpfKey() {
  const [mode, data] = rcMode();
  if (mode === "PSK" || data) return "bpf_data";
  return mode === "LSB" || mode === "USB" ? "bpf_ssb" : mode === "AM" ? "bpf_am" : null;
}

// Where the modulation comes from as one choice: 0 MIC, 1 REAR (the DATA jack), 2 USB, 3 AUTO. The FT-710
// has it in one menu (0 MIC, 1 USB, 2 REAR, 3 AUTO), the others in two: MOD SOURCE and REAR SELECT.
const rcOneModMenu = () => !rig.model.tx_menus.mod_rear;
function rcInput(data) {
  const src = rv(data ? "data_src" : "mod_src"), rear = rv(data ? "data_rear" : "mod_rear");
  if (src === undefined) return undefined;
  return rcOneModMenu() ? [0, 2, 1, 3][src] : src === 0 ? 0 : (rear ?? 0) + 1;
}

function rcMicSet() {
  // The SSB settings act in LSB/USB, the DATA ones in DATA-L/U and PSK.
  const notSsb = () => rcBpfKey() !== "bpf_ssb", notData = () => rcBpfKey() !== "bpf_data";
  const inputs = ["MIC", "REAR", "USB", ...(rcOneModMenu() ? ["AUTO"] : [])], menus = rig.model.tx_menus;
  return rcPop("MIC SET",
    rcChoices("MOD", inputs, () => rcInput(false), (v) => rcSend({ set: "mod_input", value: v }), notSsb),
    rcChoices("DATA MOD", inputs, () => rcInput(true), (v) => rcSend({ set: "mod_input", value: v, data: true }), notData),
    rcSlider("MIC gain", "mic", undefined, 0, 100, { shown: rcPct }),
    rcMenuSlider("SSB rear", "mod_gain", rcPct, notSsb),
    ...(menus.mod_usb_gain ? [rcMenuSlider("SSB USB", "mod_usb_gain", rcPct, notSsb)] : []),
    rcMenuSlider("DATA rear", "data_gain", rcPct, notData),
    ...(menus.data_usb_gain ? [rcMenuSlider("DATA USB", "data_usb_gain", rcPct, notData)] : []),
    rcChoices("TX BPF", RC_BPF, () => (rcBpfKey() ? rv(rcBpfKey()) : -1),
      (v) => rcSend({ set: "menu", key: rcBpfKey(), value: v }), () => !rcBpfKey()),
    ...(menus.proc_type ? [rcChoices("PROC type", ["COMP", "AMC"], () => rv("proc_type"),
      (v) => rcSend({ set: "menu", key: "proc_type", value: v }), () => rcDead("proc"))] : []),
    rcSlider("AMC level", "amc", undefined, 1, 100, { shown: rcPct }),
    rcChoices("AMC release", ["FAST", "MID", "SLOW"], () => rv("amc_release"), (v) => rcSend({ set: "menu", key: "amc_release", value: v }),
      () => rcDead("amc")),
    rcEl("p", { className: "rc-note", textContent: "TX BPF is the passband of the mode the radio is in (SSB, AM or DATA); none in CW, FM and RTTY." }));
}

function rcEqSet() {
  const which = () => rcEqView ?? (rv("proc") ? "peq" : "eq");
  const views = {};
  for (const eq of ["eq", "peq"]) {
    const view = rcEl("div", { className: "rc-eq" });
    for (const band of [1, 2, 3]) {
      view.append(rcEl("b", { textContent: `Band ${band}` }),
        rcMenuSlider("Freq", `${eq}${band}_f`, (v) => (v <= 0 ? "OFF" : `${RC_EQ_BASE[band] + v * 100} Hz`)),
        rcMenuSlider("Level", `${eq}${band}_l`, (v) => `${v > 0 ? "+" : ""}${v} dB`),
        rcMenuSlider("Width", `${eq}${band}_w`, (v) => `BW ${v}`));
    }
    views[eq] = view;
  }
  const pick = rcChoices("Show", ["MIC EQ", "PROC EQ"], () => (which() === "eq" ? 0 : 1),
    (v) => { rcEqView = v ? "peq" : "eq"; rcShow(); });
  rigViews.push(() => {
    views.eq.hidden = which() !== "eq";
    views.peq.hidden = which() !== "peq";
    for (const b of pick.querySelectorAll("button")) b.disabled = false; // only the view: works without control too
  });
  return rcPop("EQ SET", pick, views.eq, views.peq,
    rcEl("p", { className: "rc-note", textContent: "The mic EQ works with PROC off (switch it on with EQ), the processor EQ with PROC on." }));
}

// One window open at a time; a click elsewhere closes it.
document.addEventListener("click", (event) => {
  for (const box of document.querySelectorAll("#rc details.rc-pop[open]"))
    if (!box.contains(event.target) || (event.target.closest("summary") && event.target.closest("details") !== box)) box.open = false;
});

function rcVoxSet() {
  return rcPop("VOX SET", // nothing to set where the radio has no VOX (CW, RTTY)
    rcSlider("VOX gain", "vox_gain", undefined, 0, 100, { shown: rcPct, off: () => rcDead("vox") }),
    rcSlider("Anti-VOX", "anti_vox", undefined, 1, 100, { shown: rcPct, off: () => rcDead("vox") }));
}

function rcTransmit() {
  const m = rig.model, parts = [
    rcSlider("Power", "power", undefined, 5, m.max_power, { shown: (v) => `${v} W` }),
    rcSlider("MIC", "mic", undefined, 0, 100, { shown: rcPct }),
  ];
  const keys = rcEl("div", { className: "rc-grid" });
  keys.style.gridTemplateColumns = "repeat(4, minmax(0, 1fr))";
  keys.append(rcToggle("VOX", "vox"), rcToggle("PROC", "proc"), rcToggle("MONI", "moni"), rcToggle("EQ", "eq"));
  parts.push(
    rcSlider("PROC lvl", "proc_level", undefined, m.proc_low, 100, { shown: rcPct, off: () => !rv("proc") || rcDead("proc") }),
    rcSlider("MONI lvl", "moni_level", undefined, 0, 100, { shown: rcPct, off: () => !rv("moni") }));
  const sets = rcEl("div", { className: "rc-grid rc-sets" });
  sets.style.gridTemplateColumns = "repeat(3, minmax(0, 1fr))";
  sets.append(rcMicSet(), rcEqSet(), rcVoxSet());
  const frame = rcFrame("Transmit", ...parts, keys, sets);
  frame.style.flex = "2 1 260px";
  return frame;
}

function rcWidths() {
  const [mode, data] = rcMode();
  if (mode === "CW" || mode === "RTTY") return rig.model.widths.cw; // RTTY has the CW column of SH
  if (mode !== "LSB" && mode !== "USB") return [];
  return data ? rig.model.widths.data || [] : rig.model.widths.ssb;
}

function rcFilter() {
  const m = rig.model, parts = [
    rcSlider("Width", "width", "cur", 0, 23, {
      range: () => [0, Math.max(0, rcWidths().length - 1)],
      shown: (i) => (rcWidths()[i] ? `${rcWidths()[i]} Hz` : "default"), off: () => !rcWidths().length, reset: 0,
    }),
    rcSlider("Shift", "shift", "cur", -1200, 1200, { step: 20, shown: (v) => `${v > 0 ? "+" : ""}${v} Hz`, reset: 0 }),
    rcSlider("Notch", "notch_hz", "cur", 1, 320, { shown: (v) => `${v * 10} Hz`, reset: 150, off: () => !rv("notch", rcRx()) }),
    rcSlider("Pitch", "pitch", undefined, 300, 1050, {
      step: 10, shown: (v) => `${v} Hz`, reset: 700, off: () => rcMode()[0] !== "CW", // the key pitch is for CW only
    }),
  ];
  const keys = rcEl("div", { className: "rc-grid" });
  keys.style.gridTemplateColumns = "repeat(3, minmax(0, 1fr))";
  keys.append(rcToggle("AN", "dnf", "cur"), rcToggle("MN", "notch", "cur"));
  if (m.roofings.length) {
    const select = rcEl("select", {}, ...m.roofings.map(([name, code]) => rcEl("option", { value: code, textContent: name })));
    select.setAttribute("aria-label", "Roofing filter");
    select.onchange = () => rcSend({ set: "roofing", value: Number(select.value), rx: rcRx() });
    rigViews.push(() => {
      const code = rv("roofing", rcRx());
      if (code !== undefined && document.activeElement !== select) select.value = code;
      select.disabled = rcBusy() || rcDead("roofing");
    });
    keys.append(select);
  }
  // The passband window: filled by drawAudio from the scope frames, hidden without them.
  const passband = rcEl("div", { id: "rc-passband", hidden: true },
    rcEl("canvas", { width: 400, height: 80 }), rcEl("span", {}));
  passband.querySelector("canvas").setAttribute("aria-label", "Audio spectrum and receive filter");
  const frame = rcFrame("Filter", passband, ...parts, keys);
  frame.style.flex = "2 1 260px";
  return frame;
}

function rcClarifier() {
  const input = rcEl("input", { type: "number", min: -9990, max: 9990, step: 10, value: 0 });
  input.setAttribute("aria-label", "Clarifier offset in Hz");
  input.onchange = () => rcSend({ set: "clar", value: Number(input.value) || 0 });
  rigViews.push(() => {
    if (document.activeElement !== input && rv("clar") !== undefined) input.value = rv("clar");
    input.disabled = rcBusy();
  });
  const frame = rcFrame("RIT/XIT", rcToggle("RIT", "rit"), rcToggle("XIT", "xit"),
    rcKey("CLR", () => rcSend({ set: "clar", value: 0 })), rcEl("label", { className: "rc-number" }, input, "Hz"));
  frame.style.flex = "0 0 110px";
  return frame;
}

function rcTone() {
  const notFm = () => rcMode()[0] !== "FM";
  const grid = (items) => {
    const g = rcEl("div", { className: "rc-grid" }, ...items);
    g.style.gridTemplateColumns = `repeat(${items.length}, minmax(0, 1fr))`;
    return g;
  };
  const choice = (label, name, value) =>
    rcKey(label, () => rcSend({ set: name, value, rx: rcRx() }), () => rv(name, rcSub()) === value, notFm);
  const select = rcEl("select", {}, ...rig.model.tones.map((t, i) => rcEl("option", { value: i, textContent: `${t.toFixed(1)} Hz` })));
  select.setAttribute("aria-label", "CTCSS tone");
  select.onchange = () => rcSend({ set: "tone", value: Number(select.value), rx: rcRx() });
  rigViews.push(() => {
    const tone = rv("tone", rcSub());
    if (tone !== undefined && document.activeElement !== select) select.value = tone;
    select.disabled = rcBusy() || notFm();
  });
  const frame = rcFrame("Duplex / Tone",
    grid([choice("SIMP", "duplex", 0), choice("DUP-", "duplex", 1), choice("DUP+", "duplex", 2)]),
    grid([choice("OFF", "tone_mode", 0), choice("TONE", "tone_mode", 2), choice("TSQL", "tone_mode", 1)]), select);
  frame.style.flex = "1 1 170px";
  return frame;
}

function rcPtt() {
  const rx = rcEl("span", { className: "rx", textContent: "RX" }), tx = rcEl("span", { className: "tx", textContent: "TX" });
  rigViews.push(() => { rx.classList.toggle("on", !rv("tx")); tx.classList.toggle("on", Boolean(rv("tx"))); });
  const ptt = rcEl("button", { type: "button", id: "rc-ptt-key", textContent: "PTT",
    title: "Hold to transmit (or hold the space bar). Needs Start control, and transmit audio on." });
  ptt.addEventListener("pointerdown", (event) => { ptt.setPointerCapture(event.pointerId); pttDown(); });
  for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) ptt.addEventListener(name, pttUp);
  ptt.addEventListener("contextmenu", (event) => event.preventDefault());
  rigViews.push(() => { ptt.disabled = !rig.control; soundShow(); });
  return rcEl("div", { className: "rc-ptt" }, rcEl("div", { className: "rc-rxtx" }, rx, tx), ptt);
}

const RC_TABS = { scope: "Scope", band: "Band", rx: "RX", filter: "Filter", tx: "TX", meters: "Meters", amp: "Amp", log: "Log" };
const RC_TAB_FRAMES = { scope: [], band: ["VFO keys", "Band", "Mode"], rx: ["RF", "Receive"], filter: ["Filter", "RIT/XIT"], tx: ["Transmit", "Duplex / Tone"], meters: ["Meters"], amp: [], log: [] };
const RC_PHONE = matchMedia("(max-width: 760px)"); // as in the CSS: here everything but the VFO is a tab
let rcTabNow = "scope", rcVfoFrame = null;

function rcTab(tab) {
  rcTabNow = tab;
  $("rc").dataset.tab = $("radio").dataset.tab = tab;
  for (const b of $("rc").querySelectorAll(".rc-tabs button")) b.setAttribute("aria-selected", b.dataset.tab === tab);
  if (RC_PHONE.matches) ampRoomOpen();
}

// On a phone the log panel is open when its tab is chosen; elsewhere LOG QSO opens it.
function rcTabPick(tab) {
  rcTab(tab);
  if ($("log-panel").hidden === (tab === "log")) logFold(tab === "log").catch(showError);
  if (tab === "log") $("rc").querySelector(".rc-tabs").scrollIntoView({ block: "start" }); // as much of the form as fits
  else (document.fullscreenElement ?? document.scrollingElement).scrollTo(0, 0);
}
function rcTabLog() {
  if (RC_PHONE.matches && !$("log-panel").hidden) rcTab("log");
  else rcTab(rcTabNow === "log" ? "scope" : rcTabNow);
}
// On a phone the volume is with the other sound on the RX tab, and the keys of the VFOs are on the Band tab.
const rcVolume = $("rc-volume").parentElement;
function rcPhone() {
  if (RC_PHONE.matches) $("rc-volume-phone").append(rcVolume);
  else $("rc-sound").after(rcVolume);
  ampRoomOpen();
  if (!rig?.model) return;
  rcKeysPlace();
  rcTabLog();
}
function rcKeysPlace() {
  const keys = $("rc").querySelector(".rc-vfo-keys");
  if (keys) (RC_PHONE.matches ? $("rc").querySelector(".rc-vfo-phone") : rcVfoFrame).append(keys);
}
RC_PHONE.addEventListener("change", rcPhone);
addEventListener("DOMContentLoaded", rcPhone);

// The bar under the scope: drag it, or use the arrow keys, for a higher or lower scope; twice on it is the standard
// height. Kept in this browser, as a part of the standard height, which differs between a phone and a computer.
const SCOPE_LOW = 0.5, SCOPE_HIGH = 4;
let scopeSize = 1;
let scopeFull = 0; // in full screen: its part of the height; 0 is what the keys leave
const scopeIsFull = () => document.fullscreenElement === $("radio");
function scopeFullSet(part, keep = true) {
  scopeFull = part ? Math.min(0.85, Math.max(0.2, part)) : 0;
  fit();
  $("scope-grip").setAttribute("aria-valuenow", Math.round($("scopes").offsetHeight / innerHeight * 100));
  if (keep) try { localStorage.setItem("rc-scope-full", scopeFull); } catch { /* not kept */ }
}
function scopeSizeSet(size, keep = true) {
  scopeSize = Math.min(SCOPE_HIGH, Math.max(SCOPE_LOW, Number(size) || 1));
  $("scopes").style.setProperty("--scope", scopeSize);
  fit();
  $("scope-grip").setAttribute("aria-valuenow", Math.round(scopeSize * 100));
  if (keep) try { localStorage.setItem("rc-scope-size", scopeSize); } catch { /* not kept */ }
}
addEventListener("DOMContentLoaded", () => {
  const grip = $("scope-grip");
  let from = null; // { y, size, height }: where the drag began, and the height that goes with a size of 1
  try { scopeSizeSet(localStorage.getItem("rc-scope-size"), false); } catch { /* no storage: the standard height */ }
  try { scopeFull = Number(localStorage.getItem("rc-scope-full")) || 0; } catch { /* what the keys leave */ }
  grip.onpointerdown = (event) => {
    if (event.button) return;
    if (scopeIsFull()) {
      from = { y: event.clientY, part: $("scopes").offsetHeight / innerHeight };
      return grip.setPointerCapture(event.pointerId);
    }
    const seen = scopeSize * scopeFit; // begin at the height that it has now
    $("scopes").style.setProperty("--scope-fit", scopeFit = 1);
    scopeSizeSet(seen, false);
    const shown = [...$("scopes").children].filter((frame) => !frame.hidden);
    const rows = new Set(shown.map((frame) => frame.offsetTop)).size; // MAIN and SUB can be above each other
    const height = [...shown[0].querySelectorAll("canvas")].reduce((sum, canvas) => sum + canvas.offsetHeight, 0);
    from = { y: event.pageY, size: scopeSize, height: rows * height / scopeSize };
    grip.setPointerCapture(event.pointerId);
  };
  grip.onpointermove = (event) => {
    if (from?.part) scopeFullSet(from.part + (event.clientY - from.y) / innerHeight, false);
    else if (from) scopeSizeSet(from.size + (event.pageY - from.y) / from.height, false);
  };
  grip.onpointerup = grip.onpointercancel = () => {
    if (from?.part) { if (scopeFull) scopeFullSet(scopeFull); } else if (from) scopeSizeSet(scopeSize);
    from = null;
  };
  grip.ondblclick = () => (scopeIsFull() ? scopeFullSet(0) : scopeSizeSet(1));
  grip.onkeydown = (event) => {
    const step = { ArrowDown: 0.1, ArrowUp: -0.1 }[event.key];
    if (!step) return;
    event.preventDefault();
    if (scopeIsFull()) scopeFullSet($("scopes").offsetHeight / innerHeight + step / 3);
    else scopeSizeSet(scopeSize + step);
  };
});

function rcBuild() {
  const m = rig.model;
  rigViews = [];
  const band = m.two_rx ? rcFrame("Band", ...rcBands(0, "MAIN"), ...rcBands(1, "SUB")) : rcFrame("Band", ...rcBands(0));
  band.style.flex = "1 1 190px";
  const modes = rcModes();
  modes.style.flex = "1 1 230px";
  const meters = rcMeters();
  meters.style.flex = "2 1 260px";
  meters.classList.add("rc-meters");
  // On a phone the VFO stays on top and the other groups are tabs (CSS); the PTT sits at the bottom.
  const phoneKeys = rcFrame("VFO keys");
  phoneKeys.classList.add("rc-vfo-phone");
  const tabs = rcEl("div", { className: "rc-tabs", role: "tablist" });
  for (const [tab, label] of Object.entries(RC_TABS)) {
    const b = rcEl("button", { type: "button", role: "tab", textContent: label });
    b.onclick = () => rcTabPick(tab);
    b.dataset.tab = tab;
    tabs.append(b);
  }
  $("rc").replaceChildren(
    tabs,
    rcEl("div", { className: "rc-row" }, phoneKeys, band, modes, rcVfos(), meters),
    rcEl("div", { className: "rc-row" }, rcRf(), rcReceive(), rcTransmit(), rcFilter(), rcClarifier(), rcTone(), rcPtt()));
  for (const frame of $("rc").querySelectorAll("fieldset")) {
    const title = frame.querySelector("legend").textContent;
    frame.dataset.tab = Object.keys(RC_TABS).find((tab) => RC_TAB_FRAMES[tab].includes(title)) ?? "";
  }
  rcKeysPlace();
  rcTabLog();
  rcScopeBar();
  const step = $("rc-step");
  if (!step.options.length) {
    step.append(...RC_STEPS.map((hz) => rcEl("option", { value: hz, textContent: hz >= 1000 ? `${hz / 1000} kHz` : `${hz} Hz` })));
    step.value = 100;
  }
}

function rcShow() {
  if (!rig) return;
  const control = rig.control, off = rig.user === "off";
  $("rc").classList.toggle("busy", !control);
  scopeRun(Boolean(control));
  for (const canvas of scopePanes.flatMap((pane) => [pane.spectrum, pane.waterfall]))
    canvas.title = control ? "Click to tune, drag or scroll to step" : "";
  const start = $("rc-start"), power = $("rc-power"), status = $("rc-status");
  start.textContent = control ? "Stop control" : "Start control";
  start.classList.toggle("on", Boolean(control));
  start.disabled = off;
  power.classList.toggle("on", rv("power_on") === 1);
  power.disabled = !control;
  status.classList.toggle("warn", off || Boolean(!control && rig.user));
  status.textContent = off ? "PiSCU-LAN is not running. Complete the settings first." :
    control ? `Controlled by ${control}. When another program wants to connect, you are asked first.` :
    rig.user ? `In use by ${rig.user}: PiSCU-LAN now only works as an SCU-LAN10. Rig control, the sound here and FT8/FT4 are off. Start control ends that connection.` :
    "View only. Start control to operate the radio.";
  for (const key of [$("rc-sound"), $("digi-sound")]) key.disabled = Boolean(rig.user);
  if (rig.user && sound) soundStop();
  rcAsk();
  for (const view of rigViews) view();
  rcSwrShow();
  digiRig();
  logRig();
}

// Somebody wants to connect while the browser has the radio. Neither key has the focus: the space bar is also PTT.
const pageTitle = document.title;
function rcAsk() {
  const box = $("rc-ask"), asking = rig.asking;
  document.title = asking ? `(!) ${asking.who} wants to connect` : pageTitle;
  if (!asking) { if (box.open) box.close(); return; }
  $("rc-ask-text").textContent = `${asking.who} wants to connect to the radio.`;
  $("rc-ask-left").textContent = `Without an answer the connection is accepted in ${asking.left} s.`;
  if (!box.open) box.showModal();
}
for (const [id, value] of [["rc-ask-yes", 1], ["rc-ask-no", 0]])
  $(id).onclick = () => { if (rig?.asking) rcSend({ set: "connection", who: rig.asking.who, value }); $("rc-ask").close(); };
$("rc-ask").oncancel = (event) => event.preventDefault();

$("rc-start").onclick = () => {
  if (!rig) return;
  if (rig.control) { pttUp(); return rcSend({ set: "control", value: 0 }); }
  if (rig.user && !confirm(`This closes the connection of ${rig.user}. Start control?`)) return;
  rcSend({ set: "control", value: 1 });
  if (!sound) soundStart().ctx.resume(); // you hear the radio at once; the click lets the page play sound
};
$("rc-power").onclick = () => {
  if (!rig || !rig.control) return;
  const on = rv("power_on") === 1;
  if (on && !confirm("Switch the radio off?")) return;
  rcSend({ set: "radio_power", value: on ? 0 : 1 });
};

// The band a scope shows, as the scope packets give it; without one, in CENTER: the VFO in the middle of the span.
function scopeRange(pane) {
  const { low, high } = pane.range, at = pane.rx ? 1 : undefined;
  const span = RC_SPANS[rv("span", at)], f = rcFreq(pane.rx);
  return !high && !rv("scope_mode", at) && span && f ? [f - span / 2, f + span / 2] : [low, high];
}

// A finger that swipes sideways over the scope tunes, and so does dragging with the mouse, as far as it moves over the
// picture. In CENTER the picture goes along with it; in CURSOR and FIX it stands still, and the red line goes along.
// Up and down scrolls the page.
let swipe = null; // { id, x, from, scale (hz per pixel), hz, sent, timer, moved }
let swipeLast = { rx: 0, hz: 0, at: 0 }; // the next swipe goes on from here: the radio tells its frequency a moment later
function swipeTune(pane) {
  if (swipe.hz !== swipe.sent) rcTune(swipe.hz, undefined, pane.rx);
  swipe.sent = swipe.hz;
}
function swipeStart(event, pane) {
  if (event.isPrimary) swipe = null;
  if (event.button || !event.isPrimary || !rig || rcBusy()) return;
  const [low, high] = scopeRange(pane), last = swipeLast.rx === pane.rx && performance.now() - swipeLast.at < 800;
  const from = last ? swipeLast.hz : rcFreq(pane.rx);
  if (!high || !from) return;
  const still = rv("scope_mode", pane.rx ? 1 : undefined);
  swipe = { id: event.pointerId, x: event.clientX, from, hz: from, sent: from, timer: 0, moved: false,
    scale: (high - low) / event.currentTarget.getBoundingClientRect().width * (still ? 1 : -1) };
}
function swipeMove(event, pane) {
  if (swipe?.id !== event.pointerId) return;
  if (!swipe.moved) {
    const went = event.clientX - swipe.x, slack = event.pointerType === "mouse" ? 4 : 10;
    if (Math.abs(went) < slack) return; // still a click or a tap
    swipe.moved = true;
    event.currentTarget.setPointerCapture(event.pointerId); // the mouse may leave the scope
    event.currentTarget.classList.add("dragged");
    swipe.x += Math.sign(went) * slack; // no jump
  }
  swipe.hz = Math.round((swipe.from + (event.clientX - swipe.x) * swipe.scale) / rcStep()) * rcStep();
  const mine = swipe;
  swipe.timer ||= setTimeout(() => { mine.timer = 0; if (swipe === mine) swipeTune(pane); }, 80);
}
function swipeEnd(event, pane) {
  if (swipe?.id !== event.pointerId) return;
  clearTimeout(swipe.timer);
  event.currentTarget.classList.remove("dragged");
  if (swipe.moved) {
    swipeTune(pane);
    swipeLast = { rx: pane.rx, hz: swipe.hz, at: performance.now() };
  }
  swipe.id = null; // "moved" stays for the click that can follow
}

// Click the spectrum or waterfall to tune that receiver there, turn the wheel over it to step.
for (const pane of scopePanes) for (const canvas of [pane.spectrum, pane.waterfall]) {
  canvas.addEventListener("click", (event) => {
    if ($("radio").hidden || !rig || swipe?.moved) return;
    const [low, high] = scopeRange(pane);
    if (!high) return;
    const box = event.currentTarget.getBoundingClientRect();
    const hz = low + (event.clientX - box.left) / box.width * (high - low);
    rcTune(Math.round(hz / rcStep()) * rcStep(), undefined, pane.rx);
  });
  canvas.addEventListener("pointerdown", (event) => swipeStart(event, pane));
  canvas.addEventListener("pointermove", (event) => swipeMove(event, pane));
  for (const name of ["pointerup", "pointercancel"]) canvas.addEventListener(name, (event) => swipeEnd(event, pane));
  canvas.addEventListener("wheel", (event) => {
    if ($("radio").hidden || !rig) return;
    rcWheelTune(event, `scope${pane.rx}`, rcFreq(pane.rx), undefined, pane.rx);
  }, { passive: false });
}

// --------------------------------------------------------------- sound and PTT
// RX: 20 ms of 16 kHz S16LE mono per message, played as buffers lined up one after the other
// (this works without HTTPS too). The context has that same rate: with another one the browser converts every buffer on
// its own, which gives a click at each of the 50 seams per second. TX: the microphone through microphone.js, only while PTT is held;
// the key is repeated every 250 ms, and the Pi unkeys when it stops coming (a dead man's switch).

const SOUND_RATE = 16000;
const SOUND_AHEAD = 0.12; // s of sound buffered on (re)start
const SOUND_MAX_AHEAD = 0.4; // further ahead than this: the clocks drifted, leave out sound until SOUND_AHEAD is left
let sound = null; // { ws, ctx, gain, next (in samples), late, mic, ptt }

function soundStart() {
  if (sound) return sound;
  const ctx = new AudioContext({ sampleRate: SOUND_RATE });
  const gain = ctx.createGain();
  gain.gain.value = Number($("rc-volume").value) / 100;
  gain.connect(ctx.destination);
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/api/ws/audio`);
  ws.binaryType = "arraybuffer";
  sound = { ws, ctx, gain, next: 0, late: false, mic: null, held: false, keyed: false, repeat: 0 };
  ws.onmessage = (event) => {
    if (typeof event.data !== "string") return soundPlay(new Int16Array(event.data));
    const m = JSON.parse(event.data);
    if (m.type === "ptt") {
      sound.keyed = m.on;
      if (m.on) showError(null);
    }
    if (m.type === "error") {
      showError(new Error(m.text));
      clearTimeout(rcErrorTimer);
      rcErrorTimer = setTimeout(() => showError(null), 5000);
      pttUp();
    }
    soundShow();
  };
  ws.onclose = (event) => {
    if (sound && sound.ws === ws) soundStop();
    if (event.code === 4001) show("login");
  };
  soundShow();
  return sound;
}

function soundStop() {
  if (!sound) return;
  pttUp();
  const s = sound;
  sound = null;
  s.ws.onclose = s.ws.onmessage = null;
  s.ws.close();
  if (s.mic) {
    s.mic.stream.getTracks().forEach((t) => t.stop());
    s.mic.ctx.close();
  }
  s.ctx.close();
  soundShow();
  micShow();
}

function soundPlay(samples) {
  const { ctx } = sound, now = Math.ceil(ctx.currentTime * SOUND_RATE);
  const ahead = (sound.next - now) / SOUND_RATE;
  sound.late = ahead > (sound.late ? SOUND_AHEAD : SOUND_MAX_AHEAD);
  if (sound.late) return;
  if (ahead < 0.02) sound.next = now + SOUND_AHEAD * SOUND_RATE;
  const buffer = ctx.createBuffer(1, samples.length, SOUND_RATE);
  const out = buffer.getChannelData(0);
  for (let i = 0; i < samples.length; i++) out[i] = samples[i] / 32768;
  const source = ctx.createBufferSource();
  source.buffer = buffer;
  source.connect(sound.gain);
  source.start(sound.next / SOUND_RATE);
  sound.next += samples.length;
}

function soundShow() {
  for (const key of [$("rc-sound"), $("digi-sound")]) {
    key.classList.toggle("on", Boolean(sound));
    key.textContent = sound ? "SOUND ON" : "SOUND";
  }
  const ptt = $("rc-ptt-key");
  if (ptt) {
    ptt.classList.toggle("held", Boolean(sound && sound.held));
    ptt.classList.toggle("keyed", Boolean(sound && sound.keyed));
  }
}

// Microphone settings, per browser: which microphone, gain, and the browser's own processing
// (off by default: echo cancelling and the like spoil speech over the radio).
const MIC_DEFAULTS = { device: "", gain: 100, ns: false, ec: false, agc: false };
let micSettings = { ...MIC_DEFAULTS };
try { micSettings = { ...MIC_DEFAULTS, ...JSON.parse(localStorage.getItem("piscu-mic") ?? "{}") }; } catch { /* defaults */ }

function micSave() {
  try { localStorage.setItem("piscu-mic", JSON.stringify(micSettings)); } catch { /* only for this page */ }
}

// The microphone, opened on the first PTT (or TEST).
async function micOpen() {
  if (sound.mic) return sound.mic;
  if (!window.isSecureContext || !navigator.mediaDevices)
    throw new Error("Transmitting needs the microphone, and the browser only gives it on https:// or localhost.");
  const audio = { echoCancellation: micSettings.ec, noiseSuppression: micSettings.ns, autoGainControl: micSettings.agc, channelCount: 1 };
  if (micSettings.device) audio.deviceId = { exact: micSettings.device };
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio });
  } catch (error) {
    if (error.name !== "OverconstrainedError" || !micSettings.device) throw error;
    delete audio.deviceId; // that microphone is gone: the default one
    stream = await navigator.mediaDevices.getUserMedia({ audio });
  }
  const ctx = new AudioContext(); // the microphone's own rate; microphone.js makes 16 kHz of it
  ctx.resume(); // Safari may start it paused
  await ctx.audioWorklet.addModule("microphone.js");
  const node = new AudioWorkletNode(ctx, "microphone");
  const gain = ctx.createGain();
  gain.gain.value = micSettings.gain / 100;
  const meter = ctx.createAnalyser();
  meter.fftSize = 1024;
  const silent = ctx.createGain();
  silent.gain.value = 0;
  const source = ctx.createMediaStreamSource(stream);
  source.connect(gain);
  gain.connect(node).connect(silent).connect(ctx.destination);
  gain.connect(meter);
  node.port.onmessage = (event) => {
    if (sound && sound.held && sound.keyed && sound.ws.readyState === WebSocket.OPEN) sound.ws.send(event.data);
  };
  sound.mic = { ctx, stream, node, gain, meter, source };
  micDevices();
  micMeter();
  return sound.mic;
}

function micClose() {
  if (!sound || !sound.mic) return;
  const { ctx, stream, source, node } = sound.mic;
  stream.getTracks().forEach((t) => t.stop());
  source.disconnect();
  node.port.onmessage = null;
  node.disconnect();
  ctx.close();
  sound.mic = null;
}

// Another microphone or processing: open it again (also in the middle of a transmission).
async function micReopen() {
  if (!sound || !sound.mic) return;
  micClose();
  try {
    await micOpen();
  } catch (error) {
    showError(error);
  }
}

// The list of microphones; the browser gives their names once it has been allowed to use one.
async function micDevices() {
  if (!navigator.mediaDevices) return;
  const pick = $("mic-device");
  let inputs = [];
  try {
    inputs = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === "audioinput" && d.deviceId !== "default");
  } catch { /* none */ }
  pick.replaceChildren(new Option("Browser default", ""), ...inputs.map((d, i) => new Option(d.label || `Microphone ${i + 1}`, d.deviceId)));
  if (micSettings.device && !inputs.some((d) => d.deviceId === micSettings.device))
    pick.append(new Option("The chosen microphone (not found)", micSettings.device));
  pick.value = micSettings.device;
}

// The level after the gain, as peak dBFS, while the settings show.
function micMeter() {
  const bar = $("mic-meter"), out = $("mic-peak");
  if ($("rc-mic-panel").hidden || $("radio").hidden || !sound || !sound.mic) {
    bar.style.width = "0%";
    out.textContent = sound && sound.mic ? out.textContent : "–";
    return;
  }
  if (micMeter.busy) return;
  micMeter.busy = true;
  const data = new Float32Array(sound.mic.meter.fftSize);
  let hold = -60, held = 0;
  const step = () => {
    if ($("rc-mic-panel").hidden || $("radio").hidden || !sound || !sound.mic) {
      micMeter.busy = false;
      bar.style.width = "0%";
      out.textContent = "–";
      return;
    }
    sound.mic.meter.getFloatTimeDomainData(data);
    let peak = 0;
    for (const v of data) peak = Math.max(peak, Math.abs(v));
    const db = peak > 0 ? Math.max(-60, 20 * Math.log10(peak)) : -60;
    if (db >= hold || ++held > 20) { hold = db; held = 0; } // the peak holds 1 s
    bar.style.width = `${(db + 60) / 60 * 100}%`;
    bar.className = db > -3 ? "over" : db > -12 ? "good" : "";
    out.textContent = hold <= -60 ? "−∞ dBFS" : `${hold.toFixed(0).replace("-", "−")} dBFS`;
    setTimeout(step, 50);
  };
  step();
}

function micShow() {
  $("mic-gain").value = micSettings.gain;
  $("mic-gain-out").textContent = `${micSettings.gain} %`;
  $("mic-ns").checked = micSettings.ns;
  $("mic-ec").checked = micSettings.ec;
  $("mic-agc").checked = micSettings.agc;
  $("mic-test").classList.toggle("on", Boolean(sound && sound.mic));
  $("mic-test").textContent = sound && sound.mic ? "TEST ON" : "TEST";
}

$("rc-mic").onclick = () => {
  const panel = $("rc-mic-panel");
  panel.hidden = !panel.hidden;
  $("rc-mic").setAttribute("aria-expanded", !panel.hidden);
  $("rc-mic").classList.toggle("on", !panel.hidden);
  if (!panel.hidden) { micShow(); micDevices(); micMeter(); }
};
$("mic-device").onchange = () => { micSettings.device = $("mic-device").value; micSave(); micReopen(); };
$("mic-gain").oninput = () => {
  micSettings.gain = Number($("mic-gain").value);
  micSave();
  $("mic-gain-out").textContent = `${micSettings.gain} %`;
  if (sound && sound.mic) sound.mic.gain.gain.value = micSettings.gain / 100;
};
for (const [id, key] of [["mic-ns", "ns"], ["mic-ec", "ec"], ["mic-agc", "agc"]])
  $(id).onchange = () => { micSettings[key] = $(id).checked; micSave(); micReopen(); };
$("mic-test").onclick = async () => {
  if (sound && sound.mic && !sound.held) {
    micClose();
    return micShow();
  }
  const s = soundStart();
  try {
    if (s.ctx.state === "suspended") await s.ctx.resume();
    await micOpen();
  } catch (error) {
    showError(error.name === "NotAllowedError" ? new Error("The browser was not allowed to use the microphone.") : error);
  }
  micShow();
};
navigator.mediaDevices?.addEventListener?.("devicechange", () => { if (!$("rc-mic-panel").hidden) micDevices(); });

function pttSend(on) {
  if (sound && sound.ws.readyState === WebSocket.OPEN) sound.ws.send(JSON.stringify({ ptt: on ? 1 : 0 }));
}

async function pttDown() {
  if (!rig || !rig.control || (sound && sound.held)) return;
  const s = soundStart();
  s.held = true;
  soundShow();
  try {
    if (s.ctx.state === "suspended") await s.ctx.resume();
    await micOpen();
  } catch (error) {
    s.held = false;
    soundShow();
    return showError(error.name === "NotAllowedError" ? new Error("The browser was not allowed to use the microphone.") : error);
  }
  if (!s.held || sound !== s) return; // released while the microphone opened
  const send = () => (s.ws.readyState === WebSocket.OPEN ? pttSend(true) : setTimeout(send, 50));
  send();
  s.repeat = setInterval(() => pttSend(true), 250);
}

function pttUp() {
  if (!sound || !sound.held) return;
  sound.held = false;
  clearInterval(sound.repeat);
  pttSend(false);
  soundShow();
}

// The warning before the tuner transmits: true only when the operator chose to go on.
function rcWarn(text, go) {
  const box = $("rc-warn");
  if (box.open) return Promise.resolve(false); // one question at a time
  $("rc-warn-text").textContent = text;
  $("rc-warn-go").textContent = go;
  box.returnValue = "cancel";
  box.showModal();
  return new Promise((done) => box.addEventListener("close", () => done(box.returnValue === "go"), { once: true }));
}

// Full screen: the radio panel alone. Browsers without it for a page (the iPhone) get no key.
if (document.fullscreenEnabled) {
  const full = $("rc-full");
  full.hidden = false;
  full.onclick = () => (document.fullscreenElement ? document.exitFullscreen() : $("radio").requestFullscreen()).catch(() => {});
  document.addEventListener("fullscreenchange", () => {
    const on = document.fullscreenElement === $("radio");
    full.querySelector("span").textContent = on ? " Exit full screen" : " Full screen"; // on a phone only the sign
    full.classList.toggle("on", on);
    fit();
  });
}

$("rc-sound").onclick = $("digi-sound").onclick = () => {
  if (sound) return soundStop();
  soundStart().ctx.resume();
};
// One volume, on both pages.
for (const [here, there] of [["rc-volume", "digi-volume"], ["digi-volume", "rc-volume"]]) {
  $(here).oninput = () => {
    $(there).value = $(here).value;
    if (sound) sound.gain.gain.value = Number($(here).value) / 100;
  };
}
// Let go of the key whenever there is doubt.
for (const name of ["blur", "pagehide"]) addEventListener(name, pttUp);
document.addEventListener("visibilitychange", () => { if (document.hidden) pttUp(); });
// The space bar is PTT on the radio page, unless something you type in has focus, or a key of the panel to log with.
const typing = (el) => el && (el.closest(".log") || el.tagName === "INPUT" && el.type !== "range" || el.tagName === "SELECT" || el.tagName === "TEXTAREA");
addEventListener("keydown", (event) => {
  if (event.code !== "Space" || $("radio").hidden || typing(document.activeElement)) return;
  event.preventDefault();
  if (!event.repeat) pttDown();
});
addEventListener("keyup", (event) => {
  if (event.code !== "Space" || $("radio").hidden) return;
  if (!typing(document.activeElement)) event.preventDefault();
  pttUp();
});

// --------------------------------------------------------------- network

const OTHER = "\n"; // in the list of networks: type the name
let net = {};
let found = [];
let confirmTimer = 0;

for (const place of document.querySelectorAll(".ip")) {
  place.append($("ip-fields").content.cloneNode(true));
  const method = place.querySelector("[name=method]");
  method.addEventListener("change", () => showFixed(place));
}

function showFixed(place) {
  const fixed = place.querySelector("fieldset");
  fixed.hidden = fixed.disabled = place.querySelector("[name=method]").value === "auto";
}

// Shows a profile's settings. With DHCP the fields get the address it has now, ready to make it fixed.
function fillIp(place, profile, type) {
  const now = net.devices.find((d) => d.type === type && d.address && !d.hotspot);
  const source = profile.address ? profile : now ? { ...now, dns: now.gateway } : { netmask: "255.255.255.0" };
  for (const name of ["address", "netmask", "gateway", "dns"]) place.querySelector(`[name=${name}]`).value = source[name] || "";
  place.querySelector("[name=method]").value = profile.method || "auto";
  showFixed(place);
}

function readIp(place) {
  const values = {};
  for (const field of place.querySelectorAll("select, input")) values[field.name] = field.value.trim();
  return values;
}

async function saveIp(uuid, place) {
  const values = readIp(place);
  const answer = await api("network/ip", { uuid, ...values });
  if (!answer.confirm) return network();
  const port = location.port ? ":" + location.port : "";
  const url = `http://${values.method === "manual" ? values.address : net.hostname + ".local"}${port}/`;
  showConfirm(answer.confirm, url);
}

function showConfirm(seconds, url) {
  clearTimeout(confirmTimer);
  const box = $("confirm"), text = $("confirm-text");
  if (url !== undefined) box.dataset.url = url;
  if (!seconds) {
    if (!box.hidden) {
      box.hidden = true;
      showError(new Error("The change was not confirmed or did not work, so the old network settings are back."));
      if (!$("network").hidden) network().catch(showError);
    }
    return;
  }
  text.textContent = `The network settings were changed. Keep them? Without an answer the old settings come back in ${seconds} seconds.`;
  if (box.dataset.url && new URL(box.dataset.url).host !== location.host) {
    const link = document.createElement("a");
    link.href = link.textContent = box.dataset.url;
    text.append(" If this page stops working, open ", link, ", log in and confirm there.");
  }
  box.hidden = false;
  const until = Date.now() + seconds * 1000;
  confirmTimer = setTimeout(async () => {
    let left = Math.max(0, Math.round((until - Date.now()) / 1000));
    try {
      left = (await api("network/confirm")).confirm;
    } catch { /* the address may be changing right now */ }
    showConfirm(left);
  }, 3000);
}

$("keep").addEventListener("click", () => run($("keep"), async () => {
  await api("network/keep", {});
  clearTimeout(confirmTimer);
  $("confirm").hidden = true;
  if (!$("network-panel").closest("section").hidden) await network();
}));

const STATES = { connected: "connected", connecting: "connecting…", disconnected: "not connected", unavailable: "not connected", unmanaged: "not managed" };

function button(text, label, action) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "plain";
  b.textContent = text;
  b.setAttribute("aria-label", label);
  b.addEventListener("click", () => run(b, action));
  return b;
}

function item(name, ...buttons) {
  const li = document.createElement("li"), row = document.createElement("div"), span = document.createElement("span");
  row.className = "row";
  span.textContent = name;
  row.append(span, ...buttons);
  li.append(row);
  return li;
}

function wifiItem(profile, i) {
  const move = (by) => async () => {
    const uuids = net.wifi.map((p) => p.uuid);
    uuids.splice(i + by, 0, ...uuids.splice(i, 1));
    await api("wifi/order", { uuids });
    await network();
  };
  const up = button("↑", `Move ${profile.ssid} up`, move(-1)), down = button("↓", `Move ${profile.ssid} down`, move(1));
  up.disabled = i === 0;
  down.disabled = i === net.wifi.length - 1;
  const form = document.createElement("form"), place = document.createElement("div"), save = document.createElement("button");
  const address = button("IP address", `IP address for ${profile.ssid}`, async () => { form.hidden = !form.hidden; });
  const forget = button("Forget", `Forget ${profile.ssid}`, async () => {
    if (!confirm(`Forget the network ${profile.ssid}?`)) return;
    await api("wifi/forget", { uuid: profile.uuid });
    await network();
  });
  const li = item(profile.ssid + (profile.device ? " (in use)" : "") + (profile.method === "manual" ? `, ${profile.address}` : ""),
    up, down, address, forget);
  place.append($("ip-fields").content.cloneNode(true));
  place.querySelector("[name=method]").addEventListener("change", () => showFixed(place));
  fillIp(place, profile, "wifi");
  save.textContent = "Save address";
  form.hidden = true;
  form.append(place, save);
  onSubmit(form, () => saveIp(profile.uuid, place));
  li.append(form);
  return li;
}

async function network() {
  net = await api("network");
  $("net-missing").hidden = net.available;
  $("net-ok").hidden = !net.available;
  $("joining").hidden = true;
  showHotspot();
  if (!net.available) return;
  list($("net-devices"), net.devices.map((d) => {
    const state = STATES[d.state.split(" ")[0]] || d.state;
    return [d.hotspot ? "Wi-Fi hotspot" : d.type === "wifi" ? "Wi-Fi" : `Cable (${d.name})`, d.address ? `${state}, ${d.address}` : state, d.address ? "good" : ""];
  }));
  fillIp($("wired").querySelector(".ip"), net.wired, "ethernet");
  const hasWifi = net.devices.some((d) => d.type === "wifi"), onWifi = net.devices.some((d) => d.type === "wifi" && d.address && !d.hotspot);
  $("country").replaceChildren(new Option("Choose…", ""), ...net.countries.map(([code, name]) => new Option(name, code)));
  $("country").value = net.country;
  $("no-wifi").hidden = net.wifi.length > 0;
  $("wifi-hint").hidden = net.wifi.length < 2;
  $("wifi-list").replaceChildren(...net.wifi.map(wifiItem));
  $("wifi-connect").checked = hasWifi && !onWifi;
  $("connect-hint").hidden = !onWifi;
  fillIp($("wifi-add").querySelector(".ip"), {}, "wifi");
  showNetworks();
  if (net.confirm) showConfirm(net.confirm);
}

function showHotspot() {
  const spot = net.hotspot;
  $("on-hotspot").hidden = !spot.active;
  $("dhcp-fine").hidden = spot.active;
  $("hotspot-now").textContent = $("hotspot-name").textContent = spot.ssid;
  $("hotspot-error").textContent = spot.error;
  $("hotspot-error").hidden = !spot.error;
  $("hotspot-on").checked = spot.on;
  $("hotspot-url").textContent = `http://${spot.address}`;
}

$("hotspot-on").addEventListener("change", () => run($("hotspot-on"), async () => {
  const on = $("hotspot-on").checked;
  try {
    if (!on && net.hotspot.active && !confirm("The hotspot goes away now. Without another network this page stops working. Go on?"))
      throw new Error("The hotspot stays on.");
    await api("hotspot", { on });
    net.hotspot.on = on;
  } catch (error) {
    $("hotspot-on").checked = !on;
    throw error;
  }
}));

// The hotspot goes away, and this page with it.
function showJoining(ssid) {
  const port = location.port ? ":" + location.port : "";
  $("joining-ssid").textContent = $("joining-ssid2").textContent = ssid;
  $("joining-link").href = $("joining-link").textContent = `${location.protocol}//${net.hostname}.local${port}/`;
  $("joining-back").textContent = `If it does not work, the hotspot ${net.hotspot.ssid} comes back within two minutes. ` +
    "Join it again and open this page: it says what went wrong.";
  $("on-hotspot").hidden = $("net-ok").hidden = true;
  $("joining").hidden = false;
  $("joining").scrollIntoView({ block: "nearest" });
}

function showNetworks() {
  $("ssid-list").replaceChildren(
    ...found.map((n) => new Option(`${n.ssid} (${n.signal}%${n.security ? "" : ", open"})`, n.ssid)), new Option("Another name…", OTHER));
  showOther();
}

function showOther() {
  const other = $("ssid-list").value === OTHER;
  $("ssid-other").hidden = $("ssid-hidden").hidden = !other;
  $("ssid").required = other;
}

$("ssid-list").addEventListener("change", showOther);
$("scan").addEventListener("click", () => run($("scan"), async () => {
  $("wifi-done").textContent = "";
  $("scan").textContent = "Searching…";
  try {
    found = (await api("wifi/scan")).networks;
  } finally {
    $("scan").textContent = "Search for networks";
  }
  showNetworks();
  if (!found.length) throw new Error("No Wi-Fi networks found. Is the country set?");
}));

onSubmit($("wired"), () => saveIp(net.wired.uuid, $("wired").querySelector(".ip")));
onSubmit($("country-form"), async () => {
  await api("wifi/country", { country: $("country").value });
  await new Promise((done) => setTimeout(done, 4000)); // systemd does it
  await network();
});
onSubmit($("wifi-add"), async () => {
  const form = $("wifi-add"), other = $("ssid-list").value === OTHER;
  const known = found.find((n) => n.ssid === $("ssid-list").value);
  $("wifi-done").textContent = $("wifi-connect").checked ? "Connecting…" : "";
  try {
    const ssid = other ? $("ssid").value : known.ssid;
    const answer = await api("wifi/add", {
      ssid, security: other ? "" : known.security, password: form.elements.password.value,
      hidden: other && form.elements.hidden.checked, connect: $("wifi-connect").checked, ...readIp(form.querySelector(".ip")),
    });
    form.reset();
    if (answer.joining) return showJoining(ssid);
    await network();
    $("wifi-done").textContent = `Saved ${ssid}.`;
  } catch (error) {
    $("wifi-done").textContent = "";
    throw error;
  }
});

// ------------------------------------------------------------- bluetooth

let bt = {};

async function bluetooth() {
  clearTimeout(timer);
  try {
    bt = await api("bluetooth");
    showBluetooth();
  } finally {
    clearTimeout(timer);
    if (!$("bluetooth").hidden) timer = setTimeout(() => bluetooth().catch(showError), 2000);
  }
}

function showBluetooth() {
  const ready = bt.enabled && "devices" in bt, q = bt.question;
  $("bt-ready").hidden = !ready;
  if (!ready) return;
  $("bt-problem").textContent = bt.problem;
  $("bt-problem").hidden = !bt.problem;
  $("bt-question").hidden = !q;
  const text = !q ? "" : q.code ? `${q.name} wants to pair. Does it show the code ${q.code}?` :
    `${q.name} wants to pair. It shows no code. Choose Pair only if you are pairing it right now.`;
  if ($("bt-text").textContent !== text) $("bt-text").textContent = text;
  $("bt-none").hidden = bt.devices.length > 0;
  const key = JSON.stringify(bt.devices);
  if ($("bt-list").dataset.shown !== key) { // only after a change, so a button keeps the focus
    $("bt-list").dataset.shown = key;
    $("bt-list").replaceChildren(...bt.devices.map((d) => item(d.name + (d.connected ? " (connected)" : ""),
      button("Remove", `Remove ${d.name}`, async () => {
        if (!confirm(`Remove ${d.name}? It must pair again to connect.`)) return;
        await api("bluetooth/forget", { address: d.address });
        await bluetooth();
      }))));
  }
  $("bt-state").textContent = bt.pairing ? `Search for ${bt.name} on the device. Pairing stays open for ${bt.pairing} seconds.` :
    "The Pi cannot be found by other devices now.";
  $("bt-pair").textContent = bt.pairing ? "Stop pairing" : "Pair a new device";
  $("bt-pair").className = bt.pairing ? "plain" : "";
}

onSubmit($("bt-form"), async () => {
  await api("settings", read($("bt-form")));
  settings = await api("settings");
  await bluetooth();
});
$("bt-pair").addEventListener("click", () => run($("bt-pair"), async () => {
  await api("bluetooth/pair", { on: !bt.pairing });
  await bluetooth();
}));
for (const [id, yes] of [["bt-yes", true], ["bt-no", false]])
  $(id).addEventListener("click", () => run($(id), async () => {
    await api("bluetooth/answer", { yes });
    await bluetooth();
  }));

// ----------------------------------------------------------------- users

async function users() {
  const { users: names, you } = await api("users");
  $("user-list").replaceChildren(...names.map((name) => {
    const form = document.createElement("form"), label = document.createElement("label");
    const input = document.createElement("input"), save = document.createElement("button");
    Object.assign(input, { type: "password", minLength: 10, maxLength: 32, autocomplete: "new-password", required: true });
    label.append("New password", passwordField(input));
    save.textContent = "Save password";
    form.hidden = true;
    form.append(label, save);
    onSubmit(form, async () => {
      await api("users/password", { username: name, password: input.value });
      await users();
    });
    const change = button("Change password", `Change the password of ${name}`, async () => {
      form.hidden = !form.hidden;
      if (!form.hidden) input.focus();
    });
    const remove = button("Remove", `Remove ${name}`, async () => {
      if (!confirm(`Remove the user ${name}? A connection of this user ends.`)) return;
      await api("users/remove", { username: name });
      await start();
    });
    const li = item(name + (name === you ? " (you)" : ""), change, ...(names.length > 1 ? [remove] : []));
    li.append(form);
    return li;
  }));
}

onSubmit($("user-add"), async () => {
  await api("users/add", read($("user-add")));
  $("user-add").reset();
  await users();
});

const UPDATE_STEPS = { Start: "Starting", Packages: "Installing system packages", "Download from GitHub": "Downloading PiSCU-LAN",
  Program: "Installing PiSCU-LAN", "Scope reader": "Building the scope reader", Propagation: "Building the propagation forecast",
  "FT8 decoder": "Fetching the FT8 decoder", Configuration: "Saving the configuration",
  Restart: "Restarting PiSCU-LAN" };

// Follows a running update until it ends. PiSCU-LAN itself restarts meanwhile.
async function followUpdate() {
  clearTimeout(timer);
  let p = null;
  try {
    p = await api("update/progress");
  } catch { /* restarting right now */ }
  if ($("update").hidden) return;
  if (p && p.failed) {
    $("update-bar").hidden = true;
    $("update-text").textContent = "";
    $("start-update").hidden = false;
    showError(new Error("The update failed. Try again, or look on the Pi: sudo journalctl -u piscu-lan-update"));
    return;
  }
  $("start-update").hidden = true;
  $("update-bar").hidden = false;
  if (p) {
    $("update-bar").value = p.percent;
    $("update-text").textContent = p.percent === 100 ? "The update is finished." :
      `${UPDATE_STEPS[p.step] || p.step || "Starting"}… (${p.percent}%)`;
    if (p.percent === 100) { // load the new version of this page
      setTimeout(() => location.reload(), 2500);
      return;
    }
  }
  timer = setTimeout(followUpdate, 1000);
}

async function update() {
  const text = $("update-text"), button = $("start-update");
  const running = await api("update/progress");
  if (!running.failed && running.percent < 100) return followUpdate();
  $("update-bar").hidden = true;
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
  const installed = `${u.version} (${u.installed.slice(0, 7) || "unknown"})`;
  const newest = u.newest_version ? `${u.newest_version} (${u.newest.slice(0, 7)})` : u.newest.slice(0, 7);
  const branch = u.branch && u.branch !== "main" ? ` This Pi follows the branch ${u.branch}.` : "";
  text.textContent = same ? `You have the newest version, ${installed}.${branch}` :
    `Installed: ${installed}. Newest on GitHub${u.branch && u.branch !== "main" ? ` (branch ${u.branch})` : ""}: ${newest}.` +
    (u.possible ? "" : " This copy was not installed with the installer, so it cannot update itself.");
  showChanges(same ? null : u);
  if (u.installed) showUpdateWaits(!same);
  button.hidden = same || !u.possible;
}

// What the newest version brings: the changes since the installed one, newest first.
function showChanges(u) {
  $("update-new").hidden = !u;
  if (!u) return;
  $("update-new-title").textContent = u.newest_version && u.newest_version !== u.version ?
    `What version ${u.newest_version} brings` : "What the update brings";
  $("update-list").replaceChildren(...(u.changes ? u.changes.commits : []).map(({ title, date }) => {
    const li = document.createElement("li"), time = document.createElement("time");
    time.dateTime = time.textContent = date;
    li.append(time, title);
    return li;
  }));
  const more = $("update-more");
  more.replaceChildren(!u.changes ? (u.changes_url ? "GitHub gave no list of changes just now. " :
    "This copy does not know which version it has, so there is no list of changes. ") :
    u.changes.more ? `And ${u.changes.more} older changes. ` : "");
  if (u.changes_url) {
    const link = document.createElement("a");
    link.href = u.changes_url;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = "All changes on GitHub";
    more.append(link);
  }
}

async function openPage() {
  const hash = hashPage(); // the scope is part of rig control
  settings = await api("settings");
  document.querySelector('nav a[href="#bluetooth"]').hidden = !settings.has_bluetooth;
  const offered = PAGES.includes(hash) && (hash !== "bluetooth" || settings.has_bluetooth) && offeredHere(hash) &&
    (!$(hash)?.classList.contains("pl") || pluginOffered(hash));
  const page = offered ? hash : "home";
  show(page);
  if (page === "home") {
    await homeRefresh();
  } else if (page === "status") {
    last = null;
    connection();
    await refresh();
  } else if (RIG_PAGES.includes(page)) {
    if (!rigSocket && hasRig) {
      scopeBlank(); // until rcShow sees control
      rigConnect();
    }
    if (hasDigi) digiOpen(page === "digi");
    if (page === "logbook") await logOpen();
    if (page === "logs") await logsShow();
    if (page === "servers") await serversShow();
    if (page === "radio" && !$("log-panel").hidden) await logFold(true);
    if (pluginOffered(page)) await pluginOpen(page);
  } else if (page === "settings") {
    $("saved").textContent = "";
    fill($("settings").querySelector("form"));
    hardware = await api("devices");
    $("s-pinout").hidden = !hardware.board_method;
    if (hardware.board_method) drawHeader($("s-header"), hardware.wiring);
  } else if (page === "time") {
    await showTime(true);
  } else if (page === "network") {
    $("network-page").append($("network-panel"));
    await showSsh();
    await network();
  } else if (page === "certificate") {
    certWizard = false;
    certHome.append($("cert"));
    showCertificate(await api("certificate"));
  } else if (page === "bluetooth") {
    fill($("bt-form"));
    await bluetooth();
  } else if (page === "plugins") {
    $("plugins").append($("plugins-both"));
    await pluginsShow();
  } else if (page === "users") {
    await users();
  } else {
    await update();
  }
}

// The Pi's clock. ``ahead``: how far this device is ahead of it (s), from the fastest of a few answers.
async function askTime(times = 1) {
  let best = null;
  for (let i = 0; i < times; i++) {
    const sent = performance.now(), t = await api("time"), took = performance.now() - sent;
    if (!best || took < best.took) best = { ...t, took, ahead: Date.now() / 1000 - t.now };
  }
  return best;
}

const timeSpan = (s) => {
  const a = Math.abs(s);
  return a < 1 ? `${Math.round(a * 1000)} ms` : a < 100 ? `${a.toFixed(1)} s` : a < 7200 ? `${Math.round(a / 60)} minutes` :
    a < 172800 ? `${Math.round(a / 3600)} hours` : `${Math.round(a / 86400)} days`;
};

let timeAhead = 0, timeTick = 0;

async function showTime(first) {
  const t = await askTime(3);
  timeAhead = t.ahead;
  const facts = [["Time on the Pi", ""], ["Set by", { network: `time server ${t.server}`.trim(), device: "a phone or computer" }[t.how] ?? "nothing yet"]];
  if (t.how === "network") {
    if (t.offset !== null) facts.push(["Last correction", timeSpan(t.offset)]);
    facts.push(["Last check", `${timeSpan(Math.max(1, t.now - t.checked))} ago`]);
  }
  facts.push(["This device", Math.abs(t.ahead) < 0.1 ? "the same time" : `${timeSpan(t.ahead)} ${t.ahead > 0 ? "ahead of" : "behind"} the Pi`]);
  $("time-facts").replaceChildren(...facts.flatMap(([name, value]) => [rcEl("dt", { textContent: name }), rcEl("dd", { textContent: value })]));
  const tick = () => {
    if ($("time").hidden) return clearInterval(timeTick);
    $("time-facts").children[1].textContent = `${new Date(Date.now() - timeAhead * 1000).toISOString().slice(0, 19).replace("T", " ")} UTC`;
  };
  clearInterval(timeTick);
  timeTick = setInterval(tick, 250);
  tick();
  $("time-device").disabled = t.how === "network";
  $("time-hint").textContent = t.how === "network" ? "" :
    "Without internet the Pi does not know the time after a start. FT8 and FT4 need it right within a second: check that this device has the right time.";
  if (first) {
    $("time-server").value = t.own;
    $("time-state").textContent = $("time-set").textContent = "";
  }
  return t;
}

async function setDeviceTime() {
  await api("time", { shift: (await askTime(5)).ahead });
  for (let i = 0; i < 10; i++) {
    await new Promise((r) => setTimeout(r, 500));
    if ((await api("time")).how) return;
  }
  throw new Error("The Pi did not change its clock.");
}

$("time-device").addEventListener("click", () => run($("time-device"), async () => {
  $("time-set").textContent = "";
  try {
    await setDeviceTime();
    $("time-set").textContent = "The clock is set.";
  } finally {
    setTimeout(() => showTime().catch(showError)); // after run() enabled the button again
  }
}));

onSubmit($("time-form"), async () => {
  $("time-state").textContent = "";
  const server = $("time-server").value.trim(), before = (await api("time")).checked;
  await api("time", { server });
  $("time-state").textContent = "Saved. Asking the time…";
  let t;
  for (let i = 0; i < 15; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    t = await showTime();
    if (t.how === "network" && t.checked !== before && t.server) break;
  }
  $("time-state").textContent = t.how !== "network" ? "Saved, but no time server has answered yet." :
    server && t.server !== server ? `Saved, but ${server} did not answer: the time comes from ${t.server}.` : "Saved.";
});

async function showSsh() {
  const s = await api("ssh");
  $("ssh-state").textContent = s.on ? "SSH is on." : "SSH is off.";
  $("ssh-first").hidden = !s.on;
  $("ssh-switch").textContent = s.on ? "Switch SSH off" : "Switch SSH on";
  $("ssh-switch").dataset.on = s.on;
  return s;
}

$("ssh-switch").addEventListener("click", () => run($("ssh-switch"), async () => {
  const on = $("ssh-switch").dataset.on !== "true";
  await api("ssh", { on });
  $("ssh-state").textContent = on ? "Switching SSH on…" : "Switching SSH off…";
  for (let i = 0; i < 10; i++) {
    await new Promise((r) => setTimeout(r, 1000));
    if ((await api("ssh")).on === on) break;
  }
  await showSsh();
}));

// The certificate to trust: made, installed on this device, and only then used. The key of the next step is the filled one.
// The frame is on the Certificate page, and in the wizard during the setup.
const certHome = $("cert").parentElement;
let certWizard = false;
let certNow = {}, certGot = ""; // the sha1 of the one that was downloaded from this page
function showCertificate(state) {
  certNow = state;
  const { possible, used, new: made } = state, one = made || used, got = Boolean(one) && certGot === one.sha1;
  const day = (t) => new Date(t * 1000).toLocaleDateString(undefined, { dateStyle: "long" });
  $("cert").hidden = !possible;
  $("cert-none").hidden = possible;
  $("cert-state").textContent = (used ? `✓ In use, for ${used.names.join(", ")}, until ${day(used.until)}. Make a new one before that day, or when the Pi gets another name.` : "Not in use yet.")
    + (!made ? (used ? "" : " Start with step 1.") : got ? " Install the file that you downloaded, then go on with step 3." : " The new certificate is ready: go on with step 2.");
  $("cert-state").className = used && used.until * 1000 < Date.now() + 60 * 864e5 ? "warning" : "";
  $("cert-make").textContent = one ? "Make a new certificate" : "Make the certificate";
  $("cert-made").textContent = one ? `✓ Made on ${new Date(one.made * 1000).toLocaleString()}` : "";
  $("cert-got").textContent = got ? "✓ Downloaded: piscu-lan.crt" : "";
  $("cert-get").hidden = !one;
  $("cert-go").hidden = !made;
  $("cert-make").classList.toggle("plain", Boolean(one));
  $("cert-file").classList.toggle("plain", !made || got);
  $("cert-use").classList.toggle("plain", !got);
  $("cert-sha1").textContent = one ? one.sha1.replaceAll(":", " ") : "";
  $("cert-link").textContent = $("w-cert-link").textContent = `https://${one ? one.names[1] : "piscu-lan.local"}`;
  const done = Boolean(used && !made);
  $("w-cert-next").textContent = done ? "Next" : "Skip";
  $("w-cert-next").classList.toggle("plain", !done);
}

$("cert-make").onclick = () => run($("cert-make"), async () => {
  if ((certNow.new || certNow.used) && !confirm("There is a certificate already. A new one must be downloaded and installed again on every device. Make a new one?")) return;
  $("cert-made").textContent = "Making it…";
  try {
    certNow = await api("certificate", { do: "make" });
  } finally {
    showCertificate(certNow);
  }
});
// The page fetches the file itself: Chrome's own downloads refuse the Pi's certificate, also after the operator accepted it.
// Safari gets the plain link: an iPhone only offers to install the certificate when it comes from there.
$("cert-file").onclick = (event) => {
  if ("standalone" in navigator) return;
  event.preventDefault();
  run($("cert-file"), async () => {
    const response = await fetch("/piscu-lan.crt");
    if (!response.ok) throw new Error((await response.json()).error);
    const url = URL.createObjectURL(new Blob([await response.arrayBuffer()], { type: "application/x-x509-ca-cert" }));
    rcEl("a", { href: url, download: "piscu-lan.crt" }).click();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
    certGot = (certNow.new || certNow.used).sha1;
    showCertificate(certNow);
  });
};
$("cert-use").onclick = () => run($("cert-use"), async () => {
  if (!confirm("Did you install the certificate on this device? If not, the browser warns about this page again.")) return;
  showCertificate(await api("certificate", { do: "use" }));
  $("cert-state").textContent = certWizard ? "✓ The Pi uses it now. Go on with Next."
    : `✓ The Pi uses it now. Close the browser, all its windows, and open ${$("cert-link").textContent}.`;
  $("w-cert-used").hidden = false;
});

// The browser says when the page can be an app; its question may only come after a click.
let appQuestion = null;
addEventListener("beforeinstallprompt", (event) => { appQuestion = event; $("app-install").hidden = false; });
addEventListener("appinstalled", () => { $("app-install").hidden = true; });
$("app-install").onclick = () => { appQuestion.prompt(); $("app-install").hidden = true; };

onSubmit($("settings").querySelector("form"), async () => {
  $("saved").textContent = "";
  const values = read($("settings").querySelector("form"));
  await api("settings", values);
  settings = await api("settings");
  $("saved").textContent = "Saved.";
});

$("restart").addEventListener("click", () => run($("restart"), () => api("restart", {})));
$("reset").addEventListener("click", () => run($("reset"), async () => {
  if (!confirm("Reset all settings to the defaults and start the wizard again? All users are removed, " +
    "and the radio cannot be used until the wizard is finished.")) return;
  const { code } = await api("reset", { confirm: true });
  alert(`The wizard starts now. Should this browser be logged out before it is finished, the setup code is ${code}.`);
  await start();
}));
$("start-update").addEventListener("click", () => run($("start-update"), async () => {
  await api("update", {});
  await followUpdate();
}));
// Shutting down and restarting. The page cannot see the Pi any more once its network is down: the light on the Pi is the last word.
const POWER_LIGHT = "the green light on the Pi has stopped flashing (on a Pi 5 it turns red)";
const powerWait = (s) => new Promise((done) => setTimeout(done, s * 1000));
async function powerAnswers() {
  try {
    return (await fetch("/api/state", { signal: AbortSignal.timeout(3000), cache: "no-store" })).ok;
  } catch {
    return false;
  }
}
function powerSays(title, text, busy) {
  $("power-title").textContent = title;
  $("power-text").textContent = text;
  $("power-bar").hidden = !busy;
}
$("power").addEventListener("click", () => {
  openGear(false);
  openMenu(false);
  $("power-keys").hidden = false;
  powerSays("Shut down or restart the Pi?", "Shut down before you take the power off: otherwise the SD card can be damaged, and the Pi may not start any more. " +
    "Everyone who is connected is disconnected.", false);
  $("power-box").showModal();
});
$("power-no").onclick = () => $("power-box").close();
// Once asked there is no way back, so no Escape either.
$("power-box").addEventListener("cancel", (event) => { if ($("power-keys").hidden) event.preventDefault(); });
async function powerDo(way) {
  const off = way === "off";
  $("power-keys").hidden = true;
  powerSays(off ? "The Pi is shutting down" : "The Pi is restarting", off ? "Leave the power on." : "This takes about a minute.", true);
  try {
    await api("power", { do: way });
  } catch (error) {
    $("power-keys").hidden = false;
    return powerSays("Not done", `${error.message[0].toUpperCase()}${error.message.slice(1)}.`.replace("..", "."), false);
  }
  clearTimeout(timer);
  const asked = Date.now();
  while (await powerAnswers()) {
    if (Date.now() - asked > 90000) {
      $("power-keys").hidden = false;
      return powerSays("The Pi is still on", "It did not do what was asked. Try again; Status, Log may say why.", false);
    }
    await powerWait(1);
  }
  if (off) {
    await powerWait(15); // what it still writes after its network is down
    return powerSays("The Pi does not answer any more", `Take the power off when ${POWER_LIGHT}. To start again, give it power again; a Pi 5 that kept its power starts with its own button.`, false);
  }
  while (!(await powerAnswers())) {
    if (Date.now() - asked > 180000) powerSays("The Pi is not back yet", "Look whether it has power and network. This page goes on by itself when the Pi answers.", true);
    await powerWait(2);
  }
  location.reload();
}
$("power-off").onclick = () => powerDo("off");
$("power-restart").onclick = () => powerDo("restart");
$("logout").addEventListener("click", () => run($("logout"), async () => {
  if (hasControl() && (await askLeave("Logging out", "Stop control and log out", false)) !== "go") return;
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

// The Update link blinks while GitHub has a version this Pi has not installed.
function showUpdateWaits(waits) {
  for (const link of [document.querySelector('#subnav a[href="#update"]'), $("config-link"), $("gear")]) {
    link.classList.toggle("waiting", waits);
    link.title = waits ? "A new version is ready" : link.getAttribute("aria-label") ?? "";
  }
}

// The Pi's own addresses, one per line: "192.168.1.20 (cable)".
const ipLines = (s) => s.addresses.map((a) => `${a.address} (${a.type === "wifi" ? "Wi-Fi" : "cable"})`).join("\n") || "–";

// The home page: the station at a glance, every 5 s while it shows.
async function homeRefresh() {
  clearTimeout(timer);
  let s;
  try {
    s = await api("status");
  } catch {
    if (!$("home").hidden) timer = setTimeout(homeRefresh, 5000);
    return;
  }
  const pill = (id, text, kind = "") => { $(id).textContent = text; $(id).className = `pill ${kind}`; };
  const who = s.client ? `${s.client.user}` : "";
  $("home-radio").textContent = `${s.model}${s.running ? (s.radio ? "" : ", not found") : ", stopped"}`;
  $("home-client").textContent = who ? `${who} (${s.client.ip})` : "Free";
  $("home-ip").textContent = ipLines(s);
  $("home-tx").textContent = s.transmitting ? "Transmitting" : s.transmit_on ? "Receive" : "Receive only";
  $("home-version").textContent = homeVersion;
  pill("tile-radio", !s.running || !s.radio ? "Radio not available" : who ? `In use: ${who}` : "Available",
    !s.running || !s.radio ? "bad" : who ? "busy" : "good");
  pill("tile-status", s.problem ? "Needs attention" : s.transmitting ? "Transmitting" : s.running ? "Running" : "Stopped",
    s.problem || !s.running ? "bad" : s.transmitting ? "busy" : "good");
  const waits = $("config-link").classList.contains("waiting");
  pill("tile-config", waits ? "Update available" : `Version ${homeVersion}`, waits ? "busy" : "");
  if (!$("home").hidden) timer = setTimeout(homeRefresh, 5000);
}
let homeVersion = "";

async function start() {
  showError(null);
  const state = await api("state");
  homeVersion = state.version;
  featuresShow(Boolean(state.radio), Boolean(state.digi), Boolean(state.logbook));
  pluginMenu(state.plugins ?? []);
  showUpdateWaits(Boolean(state.update));
  if (!state.login) {
    for (const element of document.querySelectorAll("#code .with-code")) element.hidden = state.setup !== "code";
    $("setup-code").required = state.setup === "code";
    $("code-hotspot").hidden = !state.hotspot || state.setup === "closed";
    $("setup-closed").hidden = state.setup !== "closed";
    $("code").querySelector("form").hidden = state.setup === "closed";
    show(state.new ? "code" : "login");
  }
  else if (state.new) await wizard();
  else {
    const { confirm: seconds } = await api("network/confirm");
    if (seconds) showConfirm(seconds);
    await openPage();
  }
}

for (const select of document.querySelectorAll("[data-models]")) select.append(...MODELS.map((m) => new Option(m)));
for (const select of document.querySelectorAll("[data-bauds]")) select.append(...BAUDS.map((b) => new Option(b)));
addEventListener("hashchange", async () => { if (await mayOpen()) start().catch(showError); });
setInterval(() => api("state").then((state) => showUpdateWaits(Boolean(state.update)), () => {}), 15 * 60 * 1000);
start().catch((error) => { $("loading").hidden = true; showError(error); });
