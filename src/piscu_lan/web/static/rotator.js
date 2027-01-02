// The rotator: its row under Configuration, Plugins, and its page. Uses app.js and plugins.js (plPages, plLog, plLines, plCheck, plHint, plChoice).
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
      rcEl("div", { className: "rot-checks" }, elevation, quiet, autostart),
      plHint("The speed, the range and the calibration must be the same as in the interface. The port of the radio is not in the list. The sector is for a mast or something else in the way: PiSCU-LAN does not turn into it or through it. That only works for what is turned from here, and when the range and end stop are right."),
    ],
    values: () => ({ port: port.value, baud: Number(baud.value), range: Number(range.value), end: Number(end.value), elevation: elevation.firstChild.checked,
      quiet: quiet.firstChild.checked, autostart: autostart.firstChild.checked, avoid: avoid.firstChild.checked, avoid_from: rotWhole(from) ?? 0, avoid_to: rotWhole(to) ?? 0 }),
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
    rcEl("div", { className: "frame rot-now" }, rcEl("h2", { textContent: "Direction" }), az, el, says, note, stop),
    rcEl("div", { className: "frame" }, rcEl("h2", { textContent: "Turn" }), form, sides, heights, plHint("Left and right turn as long as you hold them. They stop too when this page loses its connection.")),
    rcEl("div", { className: "frame" }, rcEl("h2", { textContent: "Connection" }), rcEl("div", { className: "row" }, connect, link),
      rcEl("p", {}, rcEl("a", { href: "#plugins", textContent: "Settings of the rotator" }))));
  page.control = { az, el, says, note, stop, go, heights, elLabel, link, connect };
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
  text(c.az, p.az === null ? "–" : `${p.az}°`);
  c.el.hidden = c.heights.hidden = c.elLabel.hidden = !p.elevation;
  text(c.el, `Elevation ${p.el === null ? "–" : `${p.el}°`}`);
  for (const el of [c.az, c.el]) el.classList.toggle("old", p.old);
  const to = p.doing === "to" ? `Turning to ${p.target}°${p.target_el === null ? "" : `, elevation ${p.target_el}°`}` : p.doing ? ROT_WAYS[p.doing].replace(/^./, (x) => x.toUpperCase()) : "";
  text(c.says, p.old ? (p.az === null ? "No position yet." : "Old: this is where it was last.") : to || "Not turning");
  text(c.note, p.note);
  c.go.disabled = !there;
  for (const key of page.body.control.querySelectorAll(".rot-turn")) key.disabled = !there && page.press?.key !== key;
  text(c.link, p.link.text);
  c.link.className = `pl-link ${there ? "good" : "bad"}`;
  text(c.connect, p.link.trying ? "Disconnect" : "Connect");
  c.connect.dataset.on = p.link.trying ? "1" : "";
  for (const line of p.log) if (line[0] > page.last) page.lines.push(line);
  page.last = p.log.at(-1)?.[0] ?? page.last;
  page.lines.splice(0, page.lines.length - 400);
  if (p.log.length && page.body.log.open) plLines(page);
}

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
    }
  }, 500);
}
