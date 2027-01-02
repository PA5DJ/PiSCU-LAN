// The rotator: its row under Configuration, Plugins, and its page. Uses app.js, plugins.js (plPages, plLog, plLines, plCheck, plHint, plChoice),
// logbook.js (logPoint, logPath, logApi) and rotormap.js.
// Everything that keeps it safe is on the Pi; here a key says every ROT_HOLD ms that it is still held, and the Pi stops without that.

const ROT_HOLD = 300;
const ROT_WAYS = { cw: "turning right", ccw: "turning left", up: "going up", down: "going down" };
const rotWhole = (input) => (/^\d{1,3}$/.test(input.value.trim()) ? Number(input.value) : null);

// ---------------------------------------------------------------- its settings

// The form in the row; pluginRow does the switch, the status and the saving.
function rotatorForm(p) {
  const ports = p.ports.map((one) => [one.id, one.name]);
  if (p.port && !ports.some(([id]) => id === p.port)) ports.unshift([p.port, "The one chosen before (not plugged in)"]);
  if (!p.port) ports.unshift(["", ports.length ? "Choose…" : "No USB serial port found"]);
  const port = plChoice("port", ports, p.port), baud = plChoice("baud", p.bauds.map((n) => [n, `${n} baud`]), p.baud);
  const range = plChoice("range", [[360, "360°"], [450, "450°, with overlap"]], p.range);
  const end = plChoice("end", [[0, "North"], [180, "South"]], p.end), endLabel = rcEl("label", {}, "End stop in the", end);
  const elevation = plCheck("elevation", "It also has elevation", p.elevation), quiet = plCheck("quiet", "Do not start turning while the radio transmits", p.quiet);
  const autostart = plCheck("autostart", "Connect when PiSCU-LAN starts", p.autostart), avoid = plCheck("avoid", "Stay out of a sector", p.avoid);
  const degrees = (name) => rcEl("input", { name, value: p[name], inputMode: "numeric", pattern: "[0-9]{1,3}", maxLength: 3, required: true });
  const locator = rcEl("input", { name: "locator", value: p.locator, maxLength: 8, autocomplete: "off", spellcheck: false, placeholder: "that of the logbook" });
  const beam = degrees("beam");
  const from = degrees("avoid_from"), to = degrees("avoid_to"), sector = [rcEl("label", {}, "From (degrees)", from), rcEl("label", {}, "Clockwise to (degrees)", to)];
  const shown = () => {
    endLabel.hidden = range.value !== "360";
    for (const label of sector) label.hidden = !avoid.firstChild.checked;
  };
  range.onchange = avoid.firstChild.onchange = shown;
  shown();
  return {
    first: port,
    missing: p.ports.length ? "Choose the serial port of the rotator, and choose Save." : "Plug the rotator into a USB port of the Pi, and open this page again.",
    parts: [
      rcEl("div", { className: "fields four" }, rcEl("label", { className: "plugin-address" }, "Serial port", port), rcEl("label", {}, "Speed", baud), rcEl("label", {}, "Range", range), endLabel),
      rcEl("div", { className: "fields four" }, avoid, ...sector),
      rcEl("div", { className: "fields four" }, rcEl("label", {}, "Locator, for the map", locator), rcEl("label", {}, "Beamwidth (degrees)", beam)),
      rcEl("div", { className: "rot-checks" }, elevation, quiet, autostart),
      plHint("The speed, the range and the calibration must be the same as in the interface. The port of the radio is not in the list. The sector is for a mast or something else in the way: PiSCU-LAN does not turn into it or through it. That only works for what is turned from here, and when the range and end stop are right."),
    ],
    values: () => ({ port: port.value, baud: Number(baud.value), range: Number(range.value), end: Number(end.value), elevation: elevation.firstChild.checked,
      quiet: quiet.firstChild.checked, autostart: autostart.firstChild.checked, avoid: avoid.firstChild.checked, avoid_from: rotWhole(from) ?? 0, avoid_to: rotWhole(to) ?? 0,
      locator: locator.value, beam: rotWhole(beam) ?? 0 }),
  };
}

// ---------------------------------------------------------------- its page

function rotatorPage(key, title) {
  const page = plPages[key] = { key, title, body: { control: rcEl("div", { className: "rot" }), log: rcEl("details", { className: "rot-log" }, rcEl("summary", { textContent: "Log" })) },
    lines: [], last: 0, kinds: new Set(["tx", "rx", "info", "error"]), press: null };
  page.body.log.ontoggle = () => plLines(page);
  plLog(page);
  rotatorControl(page);
  return rcEl("section", { id: key, hidden: true, className: "pl" }, rcEl("h1", { textContent: title }), ...Object.values(page.body));
}

const rotAsk = async (page, what, more = {}) => rotatorShow(page, await api("rotator/do", { do: what, after: page.last, ...more }));

function rotatorControl(page) {
  const az = rcEl("output", { className: "rot-az" }), el = rcEl("output", { className: "rot-el" }), says = rcEl("p", { className: "rot-says" }), note = rcEl("p", { className: "warning" });
  says.setAttribute("role", "status");
  note.setAttribute("role", "alert");
  // Never disabled, and it does not wait for another key.
  const stop = rcEl("button", { type: "button", className: "rot-stop", textContent: "STOP" });
  stop.onclick = () => {
    rotatorLetGo(page);
    showError(null);
    rotAsk(page, "stop").catch(showError);
  };
  const turn = (way, text, label) => {
    const key = rcEl("button", { type: "button", className: "rot-turn", textContent: text });
    key.setAttribute("aria-label", label);
    const start = () => rotatorPress(page, key, way), end = () => { if (page.press?.key === key) rotatorLetGo(page); };
    key.onpointerdown = (event) => {
      if (event.button || key.disabled) return;
      key.setPointerCapture(event.pointerId);
      start();
    };
    key.onpointerup = key.onpointercancel = key.onlostpointercapture = key.onblur = end;
    key.onkeydown = (event) => {
      if (event.key !== " " && event.key !== "Enter") return;
      event.preventDefault();
      if (!event.repeat) start();
    };
    key.onkeyup = (event) => { if (event.key === " " || event.key === "Enter") end(); };
    key.oncontextmenu = (event) => event.preventDefault(); // a long press on a phone
    return key;
  };
  const sides = rcEl("div", { className: "rot-keys" }, turn("ccw", "◀ Left", "Turn left, as long as it is held"), turn("cw", "Right ▶", "Turn right, as long as it is held"));
  const heights = rcEl("div", { className: "rot-keys" }, turn("down", "▼ Down", "Go down, as long as it is held"), turn("up", "▲ Up", "Go up, as long as it is held"));
  const map = rcEl("canvas", { className: "rot-map" }), mapHint = rcEl("p", { className: "hint" });
  map.setAttribute("role", "img");
  map.onclick = (event) => {
    const box = map.getBoundingClientRect(), r = rotRadius(box.width), x = (event.clientX - box.left - box.width / 2) / r, y = (event.clientY - box.top - box.height / 2) / r;
    const far = Math.hypot(x, y);
    if (!page.there || far > 1.2 || far < 0.02) return;
    const home = rotHome(page), az = Math.round((Math.atan2(x, -y) / RMAP_RAD + 360)) % 360;
    rotFound(page, home && far <= 1 ? { name: "On the map", point: rmapFrom(home, x, y) } : null);
    showError(null);
    rotAsk(page, "go", { az }).catch(showError);
  };
  const where = rcEl("input", { maxLength: 20, autocomplete: "off", autocapitalize: "characters", spellcheck: false, required: true });
  const find = rcEl("button", { className: "plain", textContent: "Find" }), found = rcEl("div", { className: "rot-found" });
  found.setAttribute("role", "status");
  const search = rcEl("form", { className: "rot-to" }, rcEl("label", {}, "Callsign or locator", where), find);
  search.onsubmit = (event) => {
    event.preventDefault();
    run(find, () => rotFind(page, where.value));
  };
  const presets = rcEl("div", { className: "rot-presets" }), change = rcEl("div", { className: "rot-change" });
  const number = (more) => rcEl("input", { inputMode: "numeric", pattern: "[0-9]{1,3}", maxLength: 3, autocomplete: "off", ...more });
  const toAz = number({ required: true }), toEl = number({ placeholder: "as it is" }), elLabel = rcEl("label", {}, "Elevation (degrees)", toEl), go = rcEl("button", { textContent: "Turn" });
  const form = rcEl("form", { className: "rot-to" }, rcEl("label", {}, "Azimuth (degrees)", toAz), elLabel, go);
  form.onsubmit = (event) => {
    event.preventDefault();
    run(go, () => rotAsk(page, "go", { az: rotWhole(toAz), el: elLabel.hidden ? null : rotWhole(toEl) })).then(() => { go.disabled = !page.there; });
  };
  const link = rcEl("strong", { className: "pl-link" }), connect = rcEl("button", { type: "button", className: "plain" });
  connect.onclick = () => run(connect, () => rotAsk(page, "connect", { value: connect.dataset.on !== "1" }));
  page.body.control.append(
    rcEl("div", { className: "frame rot-compass" }, rcEl("h2", { textContent: "Compass" }), map, mapHint, ...rotSource(page), rotLayer(page, "greyline", "Greyline")),
    rcEl("div", { className: "frame rot-now" }, rcEl("h2", { textContent: "Direction" }), az, el, says, note, stop),
    rcEl("div", { className: "frame" }, rcEl("h2", { textContent: "Turn" }), form, search, found, presets, sides, heights, rotPresetForm(page, change), plHint("Left and right turn as long as you hold them. They stop too when this page loses its connection.")),
    rcEl("div", { className: "frame" }, rcEl("h2", { textContent: "Connection" }), rcEl("div", { className: "row" }, connect, link),
      rcEl("p", {}, rcEl("a", { href: "#plugins", textContent: "Settings of the rotator" }))));
  page.control = { az, el, says, note, stop, go, heights, elLabel, link, connect, map, mapHint, found, presets, change };
}

function rotatorPress(page, key, way) {
  rotatorLetGo(page);
  showError(null);
  // Not crypto.randomUUID: that is only there over HTTPS.
  const press = page.press = { key, id: Array.from(crypto.getRandomValues(new Uint32Array(3)), (n) => n.toString(36)).join("") };
  key.classList.add("on");
  const lost = (error) => {
    if (page.press === press) rotatorLetGo(page);
    showError(error);
  };
  rotAsk(page, "turn", { way, press: press.id }).then(() => { press.began = true; }).catch(lost);
  press.timer = setInterval(() => {
    if (document.hidden) return rotatorLetGo(page);
    api("rotator/do", { do: "hold", press: press.id, after: page.last }).then((p) => {
      rotatorShow(page, p);
      if (press.began && !p.doing && page.press === press) rotatorLetGo(page); // the Pi stopped it
    }).catch(lost);
  }, ROT_HOLD);
}

function rotatorLetGo(page) {
  const press = page.press;
  if (!press) return;
  page.press = null;
  clearInterval(press.timer);
  press.key.classList.remove("on");
  rotAsk(page, "release", { press: press.id }).catch(showError);
}

document.addEventListener("visibilitychange", () => { if (document.hidden && plPages.rotator) rotatorLetGo(plPages.rotator); });
addEventListener("pagehide", () => { if (plPages.rotator) rotatorLetGo(plPages.rotator); });

function rotatorShow(page, p) {
  const c = page.control, there = page.there = p.link.connected && !p.old;
  const text = (el, value) => { if (el.textContent !== value) el.textContent = value; };
  page.now = p;
  text(c.az, p.az === null ? "–" : `${p.az % 360}°`);
  c.el.hidden = c.heights.hidden = c.elLabel.hidden = !p.elevation;
  text(c.el, `Elevation ${p.el === null ? "–" : `${p.el}°`}`);
  for (const el of [c.az, c.el]) el.classList.toggle("old", p.old);
  const to = p.doing === "to" ? `Turning to ${p.target}°${p.target_el === null ? "" : `, elevation ${p.target_el}°`}` : p.doing ? ROT_WAYS[p.doing].replace(/^./, (x) => x.toUpperCase()) : "";
  text(c.says, p.old ? (p.az === null ? "No position yet." : "Old: this is where it was last.") : (to || "Not turning") + (p.az >= 360 ? `. In the overlap, at ${p.az}°` : ""));
  text(c.note, p.note);
  c.go.disabled = !there;
  for (const key of page.body.control.querySelectorAll(".rot-turn")) key.disabled = !there && page.press?.key !== key;
  for (const key of page.body.control.querySelectorAll("[data-az]")) key.disabled = !there;
  rotPresets(page);
  rotDraw(page);
  text(c.link, p.link.text);
  c.link.className = `pl-link ${there ? "good" : "bad"}`;
  text(c.connect, p.link.trying ? "Disconnect" : "Connect");
  c.connect.dataset.on = p.link.trying ? "1" : "";
  for (const line of p.log) if (line[0] > page.last) page.lines.push(line);
  page.last = p.log.at(-1)?.[0] ?? page.last;
  page.lines.splice(0, page.lines.length - 400);
  if (p.log.length && page.body.log.open) plLines(page);
}

// ---------------------------------------------------------------- where to

const rotHome = (page) => (page.now?.home ? logPoint(page.now.home) : null);

function rotGoKey(page, text, az) {
  const key = rcEl("button", { type: "button", className: "plain", textContent: text, disabled: !page.there });
  key.dataset.az = az;
  key.onclick = () => run(key, () => rotAsk(page, "go", { az })).then(() => { key.disabled = !page.there; });
  return key;
}

// A place: on the map, and with both ways to it. null: none.
function rotFound(page, place) {
  page.place = place;
  const home = rotHome(page), box = page.control.found;
  if (!place || !home) return box.replaceChildren();
  const [km, az] = logPath(home, place.point), long = (az + 180) % 360;
  box.replaceChildren(rcEl("p", {}, rcEl("b", { textContent: place.name }), `, ${km} km`),
    rcEl("div", { className: "row" }, rotGoKey(page, `Short path ${az}°`, az), rotGoKey(page, `Long path ${long}°`, long)));
}

async function rotFind(page, text) {
  const what = text.trim().toUpperCase();
  rotFound(page, null);
  if (!rotHome(page)) throw new Error("Fill in your own locator first, at the settings of the rotator or in the logbook.");
  let locator = what, name = what;
  if (!/^[A-R]{2}\d{2}([A-X]{2}(\d{2})?)?$/.test(what)) {
    const station = await logApi({ do: "qrz", callsign: what });
    if (!station.locator) throw new Error(`QRZ has no locator of ${what}.`);
    locator = station.locator;
    name = [what, station.country].filter(Boolean).join(", ");
  }
  const point = logPoint(locator);
  if (!point) throw new Error(`${locator} is not a locator.`);
  rotFound(page, { name, point });
  rotDraw(page);
}

function rotPresets(page) {
  const list = page.now.presets, drawn = JSON.stringify(list), c = page.control;
  if (page.presetsDrawn === drawn) return;
  page.presetsDrawn = drawn;
  c.presets.replaceChildren(...list.map(([name, az]) => rotGoKey(page, `${name} ${az}°`, az)));
  c.change.replaceChildren(...list.map(([name, az], i) => {
    const key = rcEl("button", { type: "button", className: "plain", textContent: `Remove ${name}` });
    key.onclick = () => run(key, () => rotAsk(page, "presets", { value: page.now.presets.filter((_, n) => n !== i) }));
    return key;
  }));
}

function rotPresetForm(page, change) {
  const name = rcEl("input", { maxLength: 20, required: true, autocomplete: "off", placeholder: "Japan" });
  const az = rcEl("input", { inputMode: "numeric", pattern: "[0-9]{1,3}", maxLength: 3, required: true, autocomplete: "off" }), add = rcEl("button", { className: "plain", textContent: "Add" });
  const form = rcEl("form", { className: "rot-to" }, rcEl("label", {}, "Name", name), rcEl("label", {}, "Azimuth", az), add);
  form.onsubmit = (event) => {
    event.preventDefault();
    run(add, async () => {
      await rotAsk(page, "presets", { value: [...page.now.presets, [name.value, rotWhole(az)]] });
      form.reset();
    });
  };
  const box = rcEl("details", {}, rcEl("summary", { textContent: "Presets" }), form, change);
  box.ontoggle = () => { if (box.open && !az.value && page.now?.az != null) az.value = page.now.az % 360; };
  return box;
}

// ---------------------------------------------------------------- the compass

// How well a layer over the map is seen, 0 to 100, per browser. 0: not at all.
function rotLayer(page, name, title) {
  const slider = rcEl("input", { type: "range", min: 0, max: 100, step: 5 }), key = `piscu-rotator-${name}`, layers = (page.layers ??= {});
  let kept = null;
  try { kept = localStorage.getItem(key); } catch { /* private mode */ }
  slider.value = kept ?? 100;
  layers[name] = slider.value / 100;
  slider.oninput = () => {
    layers[name] = slider.value / 100;
    try { localStorage.setItem(key, slider.value); } catch { /* only for now */ }
    if (page.now) rotDraw(page);
  };
  return rcEl("label", { className: "rot-layer" }, title, slider);
}

// Which map it is, per browser. OpenStreetMap comes from the internet, so it is only there when it is chosen.
function rotSource(page) {
  const pick = plChoice("source", [["world", "World map"], ["osm", "OpenStreetMap"]], "world"), key = "piscu-rotator-map";
  const link = (href, textContent) => rcEl("a", { href, textContent, target: "_blank", rel: "noopener" });
  const credit = rcEl("p", { className: "hint" }, "© ", link("https://www.openstreetmap.org/copyright", "OpenStreetMap contributors"), " · ", link("https://www.openstreetmap.org/fixthemap", "Report a map issue"));
  try { if (localStorage.getItem(key) === "osm") pick.value = "osm"; } catch { /* private mode */ }
  const use = () => {
    page.source = pick.value;
    credit.hidden = pick.value !== "osm";
  };
  use();
  pick.onchange = () => {
    use();
    try { localStorage.setItem(key, pick.value); } catch { /* only for now */ }
    if (page.now) rotDraw(page);
  };
  return [credit, rcEl("label", { className: "rot-layer" }, "Map", pick)];
}

const rotRadius = (width) => width / 2 - 24; // round it: the headings

function rotColours() {
  if (document.documentElement.dataset.theme === "night") return "red";
  const [r, g, b] = getComputedStyle(document.body).backgroundColor.match(/[\d.]+/g).map(Number);
  return r * 0.3 + g * 0.6 + b * 0.1 < 110 ? "dark" : "light";
}

// Draws the map. When it cannot, it says why and tries again after a minute; without OpenStreetMap there is the world map.
async function rotLand(page, m, key, size, home) {
  const here = () => page.map === m && m.key === key, osm = page.source === "osm";
  const draw = async (load, make) => {
    const data = await load();
    if (!here()) return;
    m.places ??= rmapPlaces(size, home);
    m.land = make(data);
  };
  const world = () => draw(rmapLoad, (data) => rmapLand(data, m.places, RMAP_COLOURS[m.name]));
  const failed = (error) => { if (here()) Object.assign(m, { problem: error.message, again: Date.now() + 6e4 }); };
  try {
    await (osm ? draw(rmapOsmLoad, (data) => rmapOsm(data, m.places, m.name)) : world());
    if (here()) m.problem = "";
  } catch (error) {
    failed(error);
    if (osm && !m.land) await world().catch(failed);
  }
  if (here()) rotDraw(page);
}

// The map stays as long as the size, the place and the colours do; the night as long as the minute does.
function rotMap(page, size) {
  const home = rotHome(page), name = rotColours(), m = (page.map ??= {}), key = `${page.now.home} ${size} ${name} ${page.source}`;
  page.control.mapHint.textContent = home && m.key === key && m.problem ? m.problem : home ? "Press a place to turn there, over the short path." : "Press a direction to turn there. For the map, fill in your locator at the settings of the rotator.";
  if (!home) return page.map = { name };
  if (m.key !== key) {
    Object.assign(m, { key, name, places: null, land: null, night: null, minute: 0, problem: "", again: 0 });
    rotLand(page, m, key, size, home);
  } else if (m.again && Date.now() > m.again) {
    m.again = 0;
    rotLand(page, m, key, size, home);
  }
  const minute = Math.floor((Date.now() - timeAhead * 1000) / 6e4);
  if (m.land && m.minute !== minute) Object.assign(m, { minute, night: rmapNight(m.places, minute * 6e4, RMAP_COLOURS[name]) });
  return m;
}

function rotDraw(page, old = page.now.old) {
  const canvas = page.control.map, width = canvas.clientWidth, scale = Math.min(2, devicePixelRatio || 1), p = page.now;
  if (!width) return;
  const r = rotRadius(width), m = rotMap(page, Math.min(900, Math.round(2 * r * scale))), colours = RMAP_COLOURS[m.name], pen = canvas.getContext("2d");
  if (canvas.width !== Math.round(width * scale)) canvas.width = canvas.height = Math.round(width * scale);
  pen.setTransform(scale, 0, 0, scale, (width / 2) * scale, (width / 2) * scale);
  pen.clearRect(-width / 2, -width / 2, width, width);
  const at = (az, far) => [Math.sin(az * RMAP_RAD) * far * r, -Math.cos(az * RMAP_RAD) * far * r];
  const line = (az, from, to) => {
    pen.beginPath();
    pen.moveTo(...at(az, from));
    pen.lineTo(...at(az, to));
    pen.stroke();
  };
  const wedge = (from, size) => {
    pen.beginPath();
    pen.moveTo(0, 0);
    pen.arc(0, 0, r, (from - 90) * RMAP_RAD, (from + size - 90) * RMAP_RAD);
    pen.closePath();
    pen.fill();
  };
  if (m.land) {
    pen.drawImage(m.land, -r, -r, 2 * r, 2 * r);
    pen.globalAlpha = page.layers.greyline;
    if (m.night) pen.drawImage(m.night, -r, -r, 2 * r, 2 * r);
    pen.globalAlpha = 1;
  } else {
    pen.fillStyle = `rgb(${colours.sea})`;
    wedge(0, 360);
  }
  pen.strokeStyle = colours.grid;
  pen.lineWidth = 1;
  for (const part of [0.25, 0.5, 0.75]) { // 5000 km each
    pen.beginPath();
    pen.arc(0, 0, r * part, 0, 7);
    pen.stroke();
  }
  for (let az = 0; az < 360; az += 30) line(az, 0.06, 1);
  if (p.avoid) {
    pen.fillStyle = "#c6282850";
    wedge(p.avoid[0], (p.avoid[1] - p.avoid[0] + 360) % 360);
  }
  pen.strokeStyle = pen.fillStyle = colours.ink;
  pen.lineWidth = 1.5;
  pen.beginPath();
  pen.arc(0, 0, r, 0, 7);
  pen.stroke();
  pen.textAlign = "center";
  pen.textBaseline = "middle";
  for (let az = 0; az < 360; az += 10) {
    line(az, 1, az % 30 ? 1.015 : 1.03);
    if (az % 30) continue;
    pen.font = `${az % 90 ? 12 : "bold 15"}px system-ui, sans-serif`;
    pen.fillText({ 0: "N", 90: "E", 180: "S", 270: "W" }[az] ?? az, ...at(az, 1 + 14 / r));
  }
  const home = rotHome(page);
  if (page.place && home) {
    const [x, y] = rmapTo(home, page.place.point);
    pen.fillStyle = colours.target;
    pen.strokeStyle = colours.ink;
    pen.beginPath();
    pen.arc(x * r, y * r, 5, 0, 7);
    pen.fill();
    pen.stroke();
  }
  if (p.target !== null) {
    pen.strokeStyle = colours.target;
    pen.lineWidth = 3;
    pen.setLineDash([8, 6]);
    line(p.target, 0, 1);
    pen.setLineDash([]);
  }
  if (p.az !== null) {
    pen.globalAlpha = old ? 0.35 : 1;
    pen.strokeStyle = pen.fillStyle = colours.needle;
    if (p.beam < 360) {
      pen.globalAlpha /= 5;
      wedge(p.az - p.beam / 2, p.beam);
      pen.globalAlpha *= 5;
    }
    pen.lineWidth = 4;
    line(p.az, 0, 0.94);
    pen.beginPath();
    pen.moveTo(...at(p.az, 1));
    pen.lineTo(...at(p.az - 3, 0.92));
    pen.lineTo(...at(p.az + 3, 0.92));
    pen.fill();
    pen.globalAlpha = 1;
  }
  pen.fillStyle = colours.ink;
  pen.beginPath();
  pen.arc(0, 0, 5, 0, 7);
  pen.fill();
  canvas.setAttribute("aria-label", p.az === null ? "Compass, no direction yet" : `Compass: the antenna points to ${p.az % 360} degrees`);
}

addEventListener("resize", () => { if (plPages.rotator?.now && !$("rotator").hidden) rotDraw(plPages.rotator); });

let rotTimer = 0;

async function rotatorOpen(page) {
  const ask = async () => rotatorShow(page, await api("rotator", { after: page.last }));
  clearInterval(rotTimer);
  await ask();
  rotTimer = setInterval(async () => {
    if ($(page.key).hidden) {
      rotatorLetGo(page);
      return clearInterval(rotTimer);
    }
    if (document.hidden || page.press) return;
    try {
      await ask();
    } catch { // without the Pi the number is not where it is
      for (const el of [page.control.az, page.control.el]) el.classList.add("old");
      page.control.says.textContent = "No connection with the Pi.";
      if (page.now) rotDraw(page, true);
    }
  }, 500);
}
