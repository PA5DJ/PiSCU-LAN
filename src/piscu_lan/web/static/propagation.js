// The propagation over the map of the rotator: the chance to be heard, worked out on the Pi by VOACAP (web/voacap.py), and the antennas that it is for.
// Uses app.js, plugins.js (plChoice, plHint), rotormap.js and rotator.js.

// The frequency that each band is worked out for, and where it is. Nothing for 160 and 6 m: VOACAP goes from 2 to 30 MHz.
const PROP_BANDS = { "80m": [3.65, 3.5, 4], "60m": [5.36, 5.25, 5.45], "40m": [7.1, 7, 7.3], "30m": [10.12, 10.1, 10.15], "20m": [14.15, 14, 14.35], "17m": [18.12, 18.068, 18.168], "15m": [21.2, 21, 21.45],
  "12m": [24.94, 24.89, 24.99], "10m": [28.5, 28, 29.7] };
// What a mode needs, dB in 1 Hz, and the codes of the radio that go with it.
const PROP_MODES = { CW: [27, "3769"], SSB: [35, "1245BD"], FT8: [13, "8ACEF"] };
const PROP_KINDS = [["dipole", "Dipole or inverted V"], ["beam", "Beam"], ["vertical", "Vertical"], ["loop", "Loop, standing"], ["skyloop", "Loop, horizontal"], ["magnetic", "Magnetic loop"]];
const propTwoWays = (a) => a.antenna === "dipole" || a.antenna === "loop" || a.antenna === "magnetic";
const propAllRound = (a) => a.antenna === "vertical" || a.antenna === "skyloop";

// ---------------------------------------------------------------- in words and colours

const propWord = (chance) => (chance >= 0.75 ? "Good" : chance >= 0.4 ? "Fair" : chance >= 0.1 ? "Small" : "None");
const PROP_SCALE = [[0, 95, 95, 105, 147], [0.08, 95, 95, 105, 147], [0.14, 205, 70, 45, 255], [0.3, 225, 95, 40, 255], [0.55, 250, 210, 50, 255], [0.8, 60, 170, 60, 255], [1, 10, 130, 50, 255]];

function propColour(chance, name) {
  if (name === "red") return [255, 90, 60, Math.round(255 * Math.max(0, chance - 0.08))]; // one hue at night: the brighter the better
  const i = Math.max(1, PROP_SCALE.findIndex(([at]) => at >= chance)), a = PROP_SCALE[i - 1], b = PROP_SCALE[i], t = (chance - a[0]) / (b[0] - a[0]);
  return [1, 2, 3, 4].map((n) => Math.round(a[n] + (b[n] - a[n]) * t));
}

// ``field``: {step, at}: row by row from 90 S, each from 180 W; 0 to 255. Between the points it runs straight.
function propAt({ step, at }, lat, lon) {
  const rows = 180 / step + 1, size = 360 / step, y = (lat + 90) / step, x = ((((lon + 180) / step) % size) + size) % size;
  const r = Math.max(0, Math.min(rows - 2, Math.floor(y))), c = Math.min(size - 1, Math.floor(x)), c1 = (c + 1) % size, fy = Math.max(0, Math.min(1, y - r)), fx = x - c, a = r * size, b = a + size;
  return ((at[a + c] * (1 - fx) + at[a + c1] * fx) * (1 - fy) + (at[b + c] * (1 - fx) + at[b + c1] * fx) * fy) / 255;
}

function propLayer(places, field, name) {
  const inks = Array.from({ length: 256 }, (_, i) => propColour(i / 255, name));
  return rmapPaint(places, (i, to, n) => to.set(inks[Math.round(propAt(field, places.lat[i], places.lon[i]) * 255)], n));
}

// ---------------------------------------------------------------- what to ask

const propBand = (hz) => Object.keys(PROP_BANDS).find((name) => hz >= PROP_BANDS[name][1] * 1e6 && hz <= PROP_BANDS[name][2] * 1e6);
const propOn = (page) => page.layers.propagation > 0;
const propRadio = (page) => propOn(page) && Boolean(page.now?.antennas.length) && !(page.prop.band && page.prop.mode); // the Pi asks the radio only then

// Where the antenna points. While it turns to a heading that is where it will be; while it turns otherwise the map waits.
function propToward(page, antenna) {
  const p = page.now, prop = page.prop, far = (a, b) => Math.abs(((a - b + 540) % 360) - 180);
  if (propAllRound(antenna)) return 0;
  if (!antenna.turns || p.kind === "none") return antenna.toward;
  const now = p.doing === "to" ? p.target : p.az === null || p.doing ? null : p.az % 360, steady = now !== null && (p.doing === "to" || (prop.was !== null && far(now, prop.was) <= 1));
  prop.was = now;
  if (steady && (prop.toward === null || far(now, prop.toward) >= 3)) prop.toward = now;
  return prop.toward;
}

// The question for the Pi, or why there is none.
function propQuestion(page) {
  const prop = page.prop, antennas = page.now.antennas, antenna = antennas.find((a) => a.name === prop.antenna) ?? antennas[0], home = rotHome(page), radio = page.radio;
  if (!home) return "Fill in your locator first, at the settings of the rotator.";
  if (!antenna) return "Add your antenna below, and the map shows where you can be heard.";
  const band = prop.band || (radio && propBand(radio.hz)), mode = prop.mode || (radio && (Object.keys(PROP_MODES).find((name) => radio.mode && PROP_MODES[name][1].includes(radio.mode)) ?? "SSB"));
  page.radioSince ??= Date.now(); // its answer takes a moment
  if ((!band || !mode) && Date.now() - page.radioSince < 3000) return "Asking the radio for the band and the mode…";
  if (!band && radio) return "The radio is outside 80 to 10 m: there is no forecast for that.";
  if (!band || !mode) return "The radio does not say what it is tuned to: choose the band and the mode.";
  if (!antenna.bands.includes(band)) return `${antenna.name} is not for ${band}.`;
  const toward = propToward(page, antenna), at = new Date(Date.now() - timeAhead * 1000 + 18e5); // VOACAP goes by whole hours: the nearest one
  if (toward === null) return "The rotator does not say yet where the antenna points.";
  const { power, cable, height, gain, back, loss, ground, noise } = antenna, hour = prop.hour === "" ? at.getUTCHours() : Number(prop.hour);
  return { band, mode, name: antenna.name, to: propAllRound(antenna) ? "" : `, to ${Math.round(toward) % 360}°${propTwoWays(antenna) ? ` and ${(Math.round(toward) + 180) % 360}°` : ""}`,
    ask: { lat: home[0], lon: home[1], mhz: PROP_BANDS[band][0], snr: PROP_MODES[mode][0], month: at.getUTCMonth() + 1, hour, long: prop.long, antenna: antenna.antenna, toward, power, cable, height, gain, back, loss, ground, noise } };
}

// Twice a second, with what the Pi says of the rotator; and sooner while a map is on its way.
async function propTick(page) {
  const prop = page.prop, c = page.control;
  clearTimeout(prop.timer);
  const text = (el, value) => { if (el.textContent !== value) el.textContent = value; };
  if (propOn(page)) propChoices(page);
  const question = propOn(page) ? propQuestion(page) : "", ask = question.ask ?? null, key = ask ? JSON.stringify(ask) : "";
  if (key !== prop.key) {
    // Only turned: what is there stays until the new one comes.
    const rest = ask ? JSON.stringify({ ...ask, toward: 0 }) : "";
    if (rest !== prop.rest) propTake(page, null);
    Object.assign(prop, { key, rest, step: 0, whole: false, again: 0 });
  }
  if (!ask) {
    c.legend.classList.add("off"); // it keeps its place: nothing moves under the mouse
    return text(c.propSays, question);
  }
  c.legend.classList.remove("off");
  prop.about = `${question.band} ${question.mode}`;
  if (!prop.whole && !prop.asking && Date.now() >= prop.again) {
    prop.asking = true;
    try {
      const answer = await api("voacap", { page: prop.id, question: ask, have: prop.step });
      if (prop.key === key) {
        if (answer.map) propTake(page, { step: answer.step, at: Uint8Array.from(atob(answer.map), (x) => x.charCodeAt(0)) });
        Object.assign(prop, { step: answer.step, whole: answer.whole, part: answer.part, problem: "" });
      }
    } catch (error) {
      if (prop.key === key) Object.assign(prop, { problem: error.message, again: Date.now() + 2e4 });
    }
    prop.asking = false;
    if (!prop.whole && !document.hidden && !$(page.key).hidden) prop.timer = setTimeout(() => propTick(page), 300);
  }
  if (prop.key !== key) return;
  const month = new Date(Date.UTC(2000, ask.month - 1)).toLocaleString("en", { month: "long", timeZone: "UTC" });
  text(c.propSays, prop.problem ? `${prop.problem}.` : `${question.name}${question.to}. ${question.band}, ${question.mode}, ${String(ask.hour).padStart(2, "0")} UTC${ask.long ? ", long path" : ""}. ${
    prop.whole ? `An average for ${month}, not a measurement of today.` : `Working it out: ${Math.round((prop.step ? 0.1 + 0.9 * prop.part : 0.1 * prop.part) * 100)}%`}`);
}

function propTake(page, field) {
  const had = page.prop.field;
  page.prop.field = field;
  if (had || field) rotDraw(page);
  propChance(page);
}

// The chance at the place that was looked up.
function propChance(page) {
  const el = page.control.found.querySelector(".rot-chance"), { field, about } = page.prop;
  if (el && page.place) el.textContent = field && propOn(page) ? `Chance to be heard there: ${propWord(propAt(field, ...page.place.point)).toLowerCase()} (${about ?? ""})` : "";
}

// ---------------------------------------------------------------- its controls

function propFrame(page) {
  const key = "piscu-rotator-propagation", prop = page.prop = { band: "", mode: "", hour: "", long: false, antenna: "", was: null, toward: null, field: null, key: "", rest: "", step: 0, whole: false, part: 0, problem: "", again: 0,
    id: Array.from(crypto.getRandomValues(new Uint32Array(3)), (n) => n.toString(36)).join("") };
  try {
    const kept = JSON.parse(localStorage.getItem(key)) ?? {};
    if (PROP_BANDS[kept.band]) prop.band = kept.band;
    if (PROP_MODES[kept.mode]) prop.mode = kept.mode;
    if (typeof kept.antenna === "string") prop.antenna = kept.antenna;
    prop.long = kept.long === true;
  } catch { /* private mode, or something else is in it */ }
  const pick = (name, list) => {
    const select = plChoice(name, list, name === "long" ? String(prop.long) : prop[name]);
    select.onchange = () => {
      prop[name] = name === "long" ? select.value === "true" : select.value;
      if (name === "antenna") prop.toward = prop.was = null;
      const { band, mode, antenna, long } = prop; // not the hour: it opens on now
      try { localStorage.setItem(key, JSON.stringify({ band, mode, antenna, long })); } catch { /* only for now */ }
      if (page.now) propTick(page);
    };
    return select;
  };
  const antenna = pick("antenna", []), band = pick("band", [["", "Follow Radio"], ...Object.keys(PROP_BANDS).map((n) => [n, n])]), mode = pick("mode", [["", "Follow Radio"], ...Object.keys(PROP_MODES).map((n) => [n, n])]);
  const hour = pick("hour", [["", "Now"], ...Array.from({ length: 24 }, (_, h) => [String(h), `${String(h).padStart(2, "0")} UTC`])]), long = pick("long", [["false", "Short"], ["true", "Long"]]);
  const says = rcEl("p", { className: "rot-prop-says" }), list = rcEl("div", { className: "rot-antennas" }), edit = rcEl("dialog", { className: "rot-edit" });
  says.setAttribute("role", "status");
  const more = rcEl("details", {}, rcEl("summary", { textContent: "Antennas" }), list, edit);
  const frame = rcEl("div", { className: "frame rot-prop" }, rcEl("h2", { textContent: "Propagation" }), says,
    rcEl("div", { className: "rot-picks" }, rcEl("label", {}, "Antenna", antenna), rcEl("label", {}, "Band", band), rcEl("label", {}, "Mode", mode), rcEl("label", {}, "Hour", hour), rcEl("label", {}, "Path", long)), more);
  return [frame, { propSays: says, propAntenna: antenna, propBand: band, propMode: mode, antennas: list, antennaEdit: edit, antennaMore: more }];
}

// What the lists say: which antennas there are, and what the radio is on.
function propChoices(page) {
  const c = page.control, prop = page.prop, radio = page.radio, names = page.now.antennas.map((a) => a.name), drawn = JSON.stringify(page.now.antennas) + page.now.kind;
  if (prop.drawn !== drawn) {
    prop.drawn = drawn;
    prop.toward = prop.was = null;
    c.propAntenna.replaceChildren(...names.map((name) => new Option(name, name)));
    c.propAntenna.value = names.includes(prop.antenna) ? prop.antenna : names[0] ?? "";
    c.propAntenna.disabled = !names.length;
    propAntennas(page);
  }
  const mode = radio && Object.keys(PROP_MODES).find((name) => radio.mode && PROP_MODES[name][1].includes(radio.mode));
  for (const [select, now] of [[c.propBand, radio && propBand(radio.hz)], [c.propMode, mode]]) {
    const text = now ? `Follow Radio (${now})` : "Follow Radio";
    if (select.options[0].textContent !== text) select.options[0].textContent = text;
  }
}

function propAntennas(page) {
  const c = page.control, all = page.now.antennas, save = (value) => rotAsk(page, "antennas", { value });
  const key = (text, label, go) => {
    const b = rcEl("button", { type: "button", className: "plain", textContent: text, onclick: go });
    b.setAttribute("aria-label", label);
    return b;
  };
  const open = (i) => {
    c.antennaEdit.replaceChildren(rcEl("h2", { textContent: all[i] ? "Change the antenna" : "Add an antenna" }), propForm(page, i));
    c.antennaEdit.showModal();
  };
  c.antennaEdit.close(); // saved
  c.antennas.replaceChildren(...all.map((a, i) => {
    const remove = key("Remove", `Remove ${a.name}`, () => {
      if (confirm(`Remove the antenna ${a.name}?`)) run(remove, () => save(all.filter((_, n) => n !== i)));
    });
    return rcEl("div", { className: "row" }, rcEl("b", { textContent: a.name }), rcEl("span", { textContent: PROP_KINDS.find(([id]) => id === a.antenna)[1] }), key("Change", `Change ${a.name}`, () => open(i)), remove);
  }), key("Add an antenna", "Add an antenna", () => open(all.length)));
  if (!all.length) c.antennaMore.open = true;
}

function propForm(page, i) {
  const all = page.now.antennas, was = all[i], turner = page.now.kind !== "none";
  const a = was ?? { name: "", antenna: "dipole", bands: Object.keys(PROP_BANDS), power: 100, cable: 1, height: 10, toward: 0, gain: 5, back: 20, loss: 3, width: 60, ground: "average", noise: "residential", turns: turner };
  const number = (name, min, max) => rcEl("input", { type: "number", name, value: a[name], min, max, step: "any", required: true });
  const name = rcEl("input", { name: "name", value: a.name, maxLength: 30, required: true, autocomplete: "off", placeholder: "Beam on the tower" }), kind = plChoice("antenna", PROP_KINDS, a.antenna);
  const turns = rcEl("input", { type: "checkbox", checked: a.turns }), onRotator = rcEl("label", { className: "check" }, turns, "It is on the rotator");
  const fields = { power: number("power", 0.1, 5000), cable: number("cable", 0, 30), height: number("height", 1, 200), toward: number("toward", 0, 360), gain: number("gain", 0, 25), back: number("back", 0, 40), width: number("width", 1, 360), loss: number("loss", 0, 30) };
  const label = { power: "Power (W)", cable: "Loss in the cable (dB)", height: "Height above the ground (m)", toward: "Radiates to (degrees)", gain: "Gain (dBd)", back: "Front to back (dB)", loss: "Loss in the loop (dB)", width: "Beamwidth (degrees)" };
  const box = Object.fromEntries(Object.entries(fields).map(([n, input]) => [n, rcEl("label", {}, label[n], input)]));
  const ground = plChoice("ground", [["average", "Average"], ["good", "Good"], ["poor", "Poor"], ["sea", "Sea water"]], a.ground);
  const noise = plChoice("noise", [["city", "City"], ["residential", "Residential area"], ["countryside", "Countryside"], ["remote", "Remote"]], a.noise);
  const bands = Object.keys(PROP_BANDS).map((n) => rcEl("label", { className: "check" }, rcEl("input", { type: "checkbox", value: n, checked: a.bands.includes(n) }), n));
  const save = rcEl("button", { textContent: "Save" }), cancel = rcEl("button", { type: "button", className: "plain", textContent: "Cancel" }), said = rcEl("span", { className: "said bad" });
  said.setAttribute("role", "alert");
  const shown = () => {
    const now = { antenna: kind.value };
    onRotator.hidden = propAllRound(now) || !turner;
    box.toward.hidden = propAllRound(now) || (turner && turns.checked);
    box.height.hidden = kind.value === "vertical";
    box.gain.hidden = box.back.hidden = kind.value !== "beam";
    box.loss.hidden = kind.value !== "magnetic";
    box.width.hidden = propAllRound(now) || !turner || !turns.checked; // for the drawing of where the rotator points
    for (const [n, input] of Object.entries(fields)) input.disabled = box[n].hidden; // or the browser refuses what nobody can see
  };
  kind.onchange = turns.onchange = shown;
  shown();
  cancel.onclick = () => form.parentElement.close();
  const form = rcEl("form", { className: "rot-antenna" }, rcEl("div", { className: "rot-picks" }, rcEl("label", {}, "Name", name), rcEl("label", {}, "Kind", kind), ...Object.values(box), rcEl("label", {}, "Ground", ground), rcEl("label", {}, "Noise around you", noise)), onRotator,
    rcEl("div", { className: "rot-checks" }, ...bands), plHint("A dipole and a standing loop radiate to two sides: fill in one of them, not how the wire lies. The gain of a beam is that over a dipole (dBd): take 2.15 off a number in dBi."),
    rcEl("div", { className: "row" }, save, cancel, said));
  form.oninput = () => { said.textContent = ""; };
  form.onsubmit = (event) => {
    event.preventDefault();
    said.textContent = "";
    const one = { name: name.value, antenna: kind.value, ground: ground.value, noise: noise.value, turns: turns.checked, bands: bands.map((b) => b.firstChild).filter((b) => b.checked).map((b) => b.value),
      ...Object.fromEntries(Object.entries(fields).map(([n, input]) => [n, input.disabled ? a[n] : Number(input.value)])) };
    run(save, async () => {
      try {
        const p = await rotAsk(page, "antennas", { value: was ? all.map((old, n) => (n === i ? one : old)) : [...all, one] });
        return p;
      } catch (error) { // next to the button
        said.textContent = `Not saved: ${error.message}.`;
      }
    });
  };
  return form;
}

function propLegend(name) {
  return [["Good", 0.9], ["Fair", 0.55], ["Small", 0.25], ["None", 0]].map(([text, chance]) => {
    const swatch = rcEl("i"), [r, g, b, a] = propColour(chance, name);
    swatch.style.background = `rgba(${r},${g},${b},${a / 255})`;
    return rcEl("span", {}, swatch, text);
  });
}
