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
const PAGES = ["status", "scope", "settings", "network", "bluetooth", "users", "update"];
// The 40-pin header, the same on every Pi with one, as in Raspberry Pi's documentation.
const PINOUT = [null, "3V3", "5V", "GPIO 2", "5V", "GPIO 3", "GND", "GPIO 4", "GPIO 14", "GND", "GPIO 15",
  "GPIO 17", "GPIO 18", "GPIO 27", "GND", "GPIO 22", "GPIO 23", "3V3", "GPIO 24", "GPIO 10", "GND", "GPIO 9", "GPIO 25",
  "GPIO 11", "GPIO 8", "GND", "GPIO 7", "GPIO 0", "GPIO 1", "GPIO 5", "GND", "GPIO 6", "GPIO 12", "GPIO 13", "GND",
  "GPIO 19", "GPIO 16", "GPIO 26", "GPIO 20", "GND", "GPIO 21"];
const PAD_COLOURS = { "3V3": "#e08a00", "5V": "#c62828", GND: "#263238" };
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
  $("network-wizard").append($("network-panel"));
  goTo(3);
  await network();
});
$("network-next").addEventListener("click", () => { showError(null); goTo(4); });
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
let lastAxis = "";

// Labels under the spectrum, in MHz: the smallest step of 1, 2 or 5 that gives at most 8.
function drawAxis(low, high) {
  const axis = $("axis"), key = `${low}-${high}`;
  axis.hidden = !high;
  if (!high || key === lastAxis) return;
  lastAxis = key;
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

function drawScope(row, vfo, low, high) {
  // The radio's levels are upside down. Spread what is above the noise over the full range.
  const noise = 255 - [...row].sort((a, b) => a - b)[row.length >> 1];
  const levels = [...row].map((v) => Math.max(0, Math.min(255, (255 - v - noise + 12) * 1.6)));
  const top = $("spectrum"), g = top.getContext("2d"), fall = $("waterfall");
  if (top.width !== row.length) top.width = fall.width = row.length; // 792 with a known range, else 850
  g.clearRect(0, 0, top.width, top.height);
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
      $("no-scope").hidden = row.length > 0;
      $("vfo").textContent = vfo ? `${(vfo / 1e6).toFixed(6)} MHz` : "Scope";
      $("scope-span").textContent = high ? `${spanName(high - low)} · ${mode}` : "";
      drawAxis(low, high);
      if (row.length && frame !== lastFrame) drawScope(row, vfo, low, high);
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
  $("joining-link").href = $("joining-link").textContent = `http://${net.hostname}.local${port}/`;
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
    label.append("New password", input);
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
  Program: "Installing PiSCU-LAN", "Scope reader": "Building the scope reader", Configuration: "Saving the configuration",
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
    $("update-text").textContent = p.percent === 100 ? "The update is finished. Log in again." :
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
  text.textContent = same ? `You have the newest version, ${installed}.` :
    `Installed: ${installed}. Newest on GitHub: ${newest}.` +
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
  const hash = location.hash.slice(1);
  settings = await api("settings");
  document.querySelector('nav a[href="#bluetooth"]').hidden = !settings.has_bluetooth;
  const offered = PAGES.includes(hash) && (hash !== "bluetooth" || settings.has_bluetooth);
  const page = offered ? hash : "status";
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
    hardware = await api("devices");
    $("s-pinout").hidden = !hardware.board_method;
    if (hardware.board_method) drawHeader($("s-header"), hardware.wiring);
  } else if (page === "network") {
    $("network-page").append($("network-panel"));
    await showSsh();
    await network();
  } else if (page === "bluetooth") {
    fill($("bt-form"));
    await bluetooth();
  } else if (page === "users") {
    await users();
  } else {
    await update();
  }
}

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

// The Update link blinks while GitHub has a version this Pi has not installed.
function showUpdateWaits(waits) {
  const link = document.querySelector('nav a[href="#update"]');
  link.classList.toggle("waiting", waits);
  link.title = waits ? "A new version is ready" : "";
}

async function start() {
  showError(null);
  const state = await api("state");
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
addEventListener("hashchange", () => start().catch(showError));
setInterval(() => api("state").then((state) => showUpdateWaits(Boolean(state.update)), () => {}), 15 * 60 * 1000);
start().catch((error) => { $("loading").hidden = true; showError(error); });
