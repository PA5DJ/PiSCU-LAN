// The page of an amplifier, the strip with the same under Rig control, and the settings of the SPE Expert on the page Plugins.
// Uses app.js: $, api, run, rcEl, showError; and plugins.js: plPages, plLog, plLines, plHint, plChoice, pluginShown.

function amplifierForm(p) {
  const ports = p.ports.map((one) => [one.id, one.name]);
  if (p.port && !ports.some(([id]) => id === p.port)) ports.unshift([p.port, "The one chosen before (not plugged in)"]);
  if (!p.port) ports.unshift(["", ports.length ? "Choose…" : "No USB serial port found"]);
  const port = plChoice("port", ports, p.port), baud = plChoice("baud", p.bauds.map((n) => [n, `${n} baud`]), p.baud);
  return {
    get first() { return port; },
    get missing() { return p.ports.length ? "Choose the serial port of the amplifier, and choose Save." : "Plug the amplifier into a USB port of the Pi, and open this page again."; },
    ready: () => Boolean(p.port),
    taken: () => {},
    parts: [
      rcEl("div", { className: "fields four" }, rcEl("label", { className: "plugin-address" }, "Serial port", port), rcEl("label", {}, "Speed", baud)),
      plHint("The port of the radio is not in the list. SPE's own program cannot use the amplifier at the same time."),
      plHint("The first time, switch this on while you stand at the amplifier and nobody transmits: on a Raspberry Pi the control lines of the port go high for a moment when it opens. It was tried with a 1.3K-FA on a Windows PC only."),
    ],
    values: () => ({ port: port.value, baud: Number(baud.value) }),
  };
}

const AMP_METERS = [ // key, label, top, where red begins, text
  ["watts", "Power", null, 1, (v) => `${v} W`], ["swr_antenna", "SWR antenna", 4, 0.5, (v) => (v ? v.toFixed(2) : "–")], ["swr", "SWR input", 4, 0.5, (v) => (v ? v.toFixed(2) : "–")],
  ["volts", "Voltage", 60, 1, (v) => `${v.toFixed(1)} V`], ["amps", "Current", 50, 1, (v) => `${v.toFixed(1)} A`], ["heat", "Temperature", 90, 0.8, (v) => `${v}°`],
];

// What one reads and operates. ``page``: {key, last, ...}; the plugin answers at /api/<key> and /api/<key>/do. Any plugin that says it is
// of the kind "amplifier" and answers in the same form (see "panel" in plugins/amplifier.py) gets the same.
function ampControl(page, className = "") {
  const c = page.control = { meters: {}, keys: {} };
  const key_ = (what, text, more = {}) => {
    const b = rcEl("button", { type: "button", className, textContent: text });
    b.onclick = () => run(b, async () => ampShow(page, await api(`${page.key}/do`, { do: what, after: page.last, ...more }))).then(() => ampKeys(page));
    return b;
  };
  c.name = rcEl("span", { className: "amp-name", textContent: page.title });
  c.link = rcEl("span", { className: "rot-link" });
  c.link.setAttribute("role", "status");
  c.operate = key_("operate", "OPERATE", { value: true });
  c.standby = key_("operate", "STANDBY", { value: false });
  c.air = rcEl("output", { className: "amp-air" });
  c.says = rcEl("p", { className: "amp-says" });
  c.says.setAttribute("role", "alert");
  c.metersBox = rcEl("div", { className: "amp-meters" }, ...AMP_METERS.map(([name, label]) => {
    const value = rcEl("output"), bar = rcEl("i"), box = rcEl("div", { className: `amp-meter${name === "watts" ? " amp-power" : ""}` }, rcEl("span", { textContent: label }), value, rcEl("div", { className: "amp-bar" }, bar));
    c.meters[name] = { value, bar, box };
    return box;
  }));
  c.mode = rcEl("div", { className: "amp-mode" }, c.standby, c.operate);
  const row = (label, name, ...keys) => {
    const value = rcEl("output");
    c.keys[name] = { value, keys };
    return rcEl("div", { className: "amp-row" }, rcEl("span", { textContent: label }), value, rcEl("div", {}, ...keys));
  };
  if (className) c.keysBox = ampStripKeys(c, key_);
  const band = (what, text, label) => {
    const b = key_(what, text);
    b.setAttribute("aria-label", label);
    return b;
  };
  if (!className) c.rows = [row("Power level", "level", key_("power", "Next")), row("Antenna", "antenna", key_("antenna", "Next")), row("Input", "input", key_("input", "Next")),
    row("Band", "band", band("band-", "◀", "Band down"), band("band+", "▶", "Band up")), row("Tuner", "tuner", key_("tune", "TUNE"))];
  return c;
}

// The keys of the strip: the label above, and the value in the key.
function ampStripKeys(c, key_) {
  const group = (label, ...content) => rcEl("div", { className: "amp-row" }, rcEl("span", { textContent: label }), rcEl("div", {}, ...content));
  const one = (name, label, what, title, text = "") => {
    const value = rcEl("output"), b = key_(what, text);
    b.append(value);
    b.title = title;
    b.setAttribute("aria-label", title);
    c.keys[name] = { value, keys: [b] };
    return group(label, b);
  };
  const value = rcEl("output"), down = key_("band-", "◀"), up = key_("band+", "▶");
  down.setAttribute("aria-label", "Band down");
  up.setAttribute("aria-label", "Band up");
  c.keys.band = { value, keys: [down, up] };
  return rcEl("div", { className: "amp-rows" }, one("level", "Power level", "power", "Next power level"), one("antenna", "Antenna", "antenna", "Next antenna"), one("input", "Input", "input", "Next input"),
    group("Band", down, value, up), one("tuner", "Tuner", "tune", "The key TUNE of the amplifier", "TUNE "));
}

const ampNew = (key, title) => ({ key, title, lines: [], last: 0, kinds: new Set(["tx", "rx", "info", "error"]), peak: 0, peakAt: 0 });

function amplifierPage(key, title) {
  const page = plPages[key] = Object.assign(ampNew(key, title), { body: { control: rcEl("div", { className: "amp" }), log: rcEl("details", { className: "rot-log" }, rcEl("summary", { textContent: "Log" })) } });
  page.body.log.ontoggle = () => plLines(page);
  plLog(page);
  const c = ampControl(page);
  page.body.control.append(
    rcEl("div", { className: "frame amp-main" },
      rcEl("h2", {}, c.name, c.link, rcEl("a", { href: "#plugins", textContent: "Settings", onclick: () => { pluginShown = key; } })), c.says, c.metersBox),
    rcEl("div", { className: "frame amp-keys" }, rcEl("h2", {}, "Operation", c.air), c.mode, ...c.rows));
  return rcEl("section", { id: key, hidden: true, className: "pl" }, rcEl("h1", { textContent: title }), ...Object.values(page.body));
}

// ---------------------------------------------------------------- under Rig control

// The room for an amplifier, of whatever make: there is a strip for each plugin of that kind that is on.
let ampStrips = [], ampStripTimer = 0;
function ampRoom(active) {
  const plugins = active.filter((p) => p.kind === "amplifier");
  if (plugins.map((p) => p.key).join() !== ampStrips.map((page) => page.key).join()) {
    ampStrips = plugins.map(({ key, title }) => {
      const page = ampNew(key, title), c = ampControl(page, "rc-key");
      page.body = { control: rcEl("div", { className: "amp-strip" }, rcEl("div", { className: "amp-who" }, rcEl("div", {}, c.name, c.link, c.air), c.mode), c.metersBox, c.keysBox, c.says) };
      return page;
    });
    $("rc-amp").replaceChildren(...ampStrips.map((page) => page.body.control));
  }
  $("amp-fold").hidden = !ampStrips.length;
  $("radio").classList.toggle("has-amp", ampStrips.length > 0);
  if (!ampStrips.length && rcTabNow === "amp") rcTab("scope");
  ampRoomOpen();
}

// On a phone it is a tab; elsewhere the key AMPLIFIER opens and closes it, and this browser keeps that.
function ampRoomOpen() {
  let open = false;
  try { open = localStorage.getItem("rc-amp") === "open"; } catch { /* closed */ }
  open = ampStrips.length > 0 && (RC_PHONE.matches ? rcTabNow === "amp" : open);
  const changed = $("rc-amp").hidden === open;
  $("rc-amp").hidden = !open;
  $("amp-fold").setAttribute("aria-expanded", open);
  $("amp-fold").classList.toggle("on", open);
  clearInterval(ampStripTimer);
  if (open) {
    ampStripTimer = setInterval(ampStripsAsk, 300);
    ampStripsAsk();
  }
  if (changed && !$("radio").hidden) fit();
}

function ampStripsAsk() {
  if ($("radio").hidden || document.hidden) return;
  for (const page of ampStrips) {
    if (page.busy) continue;
    page.busy = true;
    api(page.key, { after: page.last }).then((now) => ampShow(page, now), () => ampLost(page)).finally(() => { page.busy = false; });
  }
}

addEventListener("DOMContentLoaded", () => {
  $("amp-fold").onclick = () => {
    try { localStorage.setItem("rc-amp", $("rc-amp").hidden ? "open" : ""); } catch { /* it stays as it is */ }
    ampRoomOpen();
  };
});

// Without the Pi the numbers are not what they are.
function ampLost(page) {
  if (page.now) ampShow(page, { ...page.now, old: true, log: [], note: "", link: { connected: false, text: "No connection with the Pi" } });
}

function ampKeys(page) {
  const { now, control: c } = page, there = Boolean(now?.link.connected && !now.old && now.status), s = now?.status, free = there && s.known && !s.transmitting;
  c.standby.disabled = !there || !s.known;
  c.operate.disabled = !free;
  for (const { keys } of Object.values(c.keys)) for (const b of keys) b.disabled = !free;
}

function ampShow(page, now) {
  const c = page.control, s = now.status, text = (el, value) => { if (el.textContent !== value) el.textContent = value; };
  page.now = now;
  for (const line of now.log) if (line[0] > page.last) page.lines.push(line);
  page.last = now.log.at(-1)?.[0] ?? page.last;
  page.lines.splice(0, page.lines.length - 400);
  if (now.log.length && page.body.log?.open) plLines(page);
  text(c.link, now.link.connected ? "Connected" : "Disconnected");
  c.link.title = now.link.text;
  c.link.className = `rot-link ${now.link.connected ? "good" : "bad"}`;
  page.body.control.classList.toggle("old", now.old);
  const wrong = s && !now.old ? [s.alarm && `ALARM: ${s.alarm}`, s.warning && `Warning: ${s.warning}`, !s.known && "This type is not known here, so it is only read"].filter(Boolean) : [];
  text(c.says, [...wrong, now.link.connected ? now.note : `${now.link.text}.`].filter(Boolean).join(". "));
  c.says.classList.toggle("bad", Boolean(s?.alarm && !now.old));
  ampKeys(page);
  if (!s) return;
  text(c.name, s.name);
  const live = !now.old;
  c.standby.setAttribute("aria-pressed", live && !s.operate);
  c.operate.setAttribute("aria-pressed", live && s.operate);
  text(c.air, !live ? "" : s.transmitting ? "TX" : "RX");
  c.air.classList.toggle("on", live && s.transmitting);
  // The highest of the last two seconds: with SSB the number would be unreadable.
  const t = performance.now();
  if (s.watts >= page.peak || t - page.peakAt > 2000) Object.assign(page, { peak: s.watts, peakAt: t });
  const values = { ...s, heat: Math.max(...s.heats) };
  for (const [name, , top, red, say] of AMP_METERS) {
    const { value, bar } = c.meters[name], part = Math.min(1, Math.max(0, name.startsWith("swr") ? (values[name] ? (values[name] - 1) / (top - 1) : 0) : values[name] / (top ?? s.most)));
    text(value, say(name === "watts" ? page.peak : values[name]));
    bar.style.width = `${part * 100}%`;
    bar.classList.toggle("high", part > red);
  }
  c.meters.heat.box.title = s.heats.length > 1 ? `Upper ${s.heats[0]}°, lower ${s.heats[1]}°, combiner ${s.heats[2]}°` : "";
  text(c.keys.level.value, s.level);
  c.keys.level.keys[0].dataset.level = live ? s.level : "";
  text(c.keys.antenna.value, s.antenna ? `${s.antenna}${s.rx_antenna ? `, RX ${s.rx_antenna}` : ""}` : "none");
  text(c.keys.input.value, `${s.input}${s.bank ? `, bank ${s.bank}` : ""}`);
  text(c.keys.band.value, s.band || "–");
  text(c.keys.tuner.value, s.tuner || "–");
}

let ampTimer = 0;
async function amplifierOpen(page) {
  const ask = async () => ampShow(page, await api(page.key, { after: page.last }));
  clearInterval(ampTimer);
  await ask();
  let busy = false;
  ampTimer = setInterval(async () => {
    if ($(page.key).hidden) return clearInterval(ampTimer);
    if (document.hidden || busy) return;
    busy = true;
    try {
      await ask();
    } catch {
      ampLost(page);
    } finally {
      busy = false;
    }
  }, 250);
}
