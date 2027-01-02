// The plugins: the list under Configuration, their entries in the menu, and the page that each has for itself.
// Uses app.js: $, api, run, rcEl, showError, PAGES, RIG_PAGES. The Pi sends data only; everything is drawn here.

const PLUGIN_PORTS = [[1, "A"], [2, "B"]];
let pluginsActive = []; // {key, title} of those that are on

const plCheck = (name, text, checked) => rcEl("label", { className: "check" }, rcEl("input", { type: "checkbox", name, checked }), text);
const plHint = (textContent) => rcEl("p", { className: "hint", textContent });

// ---------------------------------------------------------------- the menu

// Plugins with a page and settings of their own; the others are antenna switches. Their files come after this one.
const PLUGIN_OWN = {
  rotator: { page: (...a) => rotatorPage(...a), form: (p) => rotatorForm(p), open: (page) => rotatorOpen(page), about: "Antenna direction", icon: '<circle cx="12" cy="12" r="9"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/>' },
  dashboard: { form: (p) => dashboardForm(p) }, // it has no page: there is nothing to operate
  amplifier: { page: (...a) => amplifierPage(...a), form: (p) => amplifierForm(p), open: (page) => amplifierOpen(page), about: "SPE Expert", icon: '<rect x="3" y="6" width="18" height="12" rx="1"/><path d="M6 14a4 4 0 0 1 8 0M10 14l2-3M17 10v4"/>' },
};

// Each plugin that is on has an entry in the menu, a tile on the home page and a page of its own.
function pluginMenu(active) {
  for (const old of document.querySelectorAll(".plugin-link")) old.remove();
  const gear = document.querySelector("#nav > .gear"), status = document.querySelector('.tile[href="#status"]');
  for (const { key, title } of active) {
    if (!$(key)) {
      document.querySelector("main").append((PLUGIN_OWN[key]?.page ?? pluginPage)(key, title));
      // They share the link with the radio, as the logbook does: going there keeps control and the sound.
      PAGES.push(key);
      RIG_PAGES.push(key);
    }
    gear.before(rcEl("a", { href: `#${key}`, className: "plugin-link", textContent: title }));
    const tile = rcEl("a", { href: `#${key}`, className: "tile plugin-link" });
    tile.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${PLUGIN_OWN[key]?.icon ?? '<path d="M12 21v-7M12 14L5 4M12 14l7-10M12 14V4"/><path d="M8 21h8"/>'}</svg>`;
    tile.append(rcEl("b", { textContent: title }), rcEl("span", { textContent: PLUGIN_OWN[key]?.about ?? "Antenna switch" }));
    status.before(tile);
  }
  ampRoom(active);
  pluginsActive = active;
}

const pluginOffered = (hash) => pluginsActive.some((p) => p.key === hash);

// ---------------------------------------------------------------- the list under Configuration

// What the menu shows, after a change.
function pluginsTaken(plugins) {
  const on = (key) => plugins.some((one) => one.key === key && one.on && !one.problem);
  featuresShow(on("radio"), on("digi"), on("logbook"));
  pluginMenu(plugins.filter((one) => one.on && !one.builtin).map(({ key, title, kind }) => ({ key, title, kind })));
  pluginsSay(plugins);
}

let pluginShown = ""; // the one whose settings are beside the list
function pluginPick(key) {
  pluginShown = key;
  for (const item of $("plugin-list").children) {
    item.classList.toggle("on", item.dataset.key === key);
    item.querySelector("button").setAttribute("aria-pressed", item.dataset.key === key);
  }
  for (const panel of $("plugin-panels").children) panel.hidden = panel.dataset.key !== key;
}

// A plugin in the list, and its panel beside that.
function pluginParts(p, on, status, ...content) {
  const pick = rcEl("button", { type: "button", onclick: () => {
    pluginPick(p.key);
    if (matchMedia("(max-width: 760px)").matches) $("plugin-panels").scrollIntoView(); // there it is below the list
  } }, rcEl("b", { textContent: p.title }), rcEl("span", { id: `plugin-short-${p.key}` }));
  on.setAttribute("role", "switch");
  on.setAttribute("aria-label", p.title);
  status.setAttribute("role", "status");
  const item = rcEl("div", { className: "plugin-item" }, on, pick);
  const panel = rcEl("article", { className: "frame plugin-row" }, rcEl("h2", { textContent: p.title }),
    rcEl("div", { className: "plugin-head" }, rcEl("div", {}, rcEl("p", { textContent: p.about }), status),
      rcEl("a", { className: "button plain", href: `#${p.key}`, textContent: "Open", id: `plugin-open-${p.key}` })), ...content);
  item.dataset.key = panel.dataset.key = p.key;
  return { item, panel };
}

const FEATURE_HINTS = {
  radio: "Its settings are on the page itself. Without it the Pi only gives the radio to the remote software, as an SCU-LAN10 does.",
  logbook: "QRZ.com and the servers for a network logbook are under the gear, Logbook settings. Switched off, it uploads nothing and your QSOs stay.",
  digi: "Its settings are on the page itself. Your callsign and locator come from the logbook.",
};

// Rig control, FT8 / FT4 and the logbook: only a switch, and the settings are on their own page.
function featureRow(p) {
  const on = rcEl("input", { type: "checkbox", className: "switch", checked: p.on && !p.problem, disabled: Boolean(p.problem), id: `plugin-on-${p.key}` });
  const status = rcEl("p", { className: "plugin-status", id: `plugin-status-${p.key}` });
  on.onchange = () => {
    pluginPick(p.key);
    const wanted = on.checked;
    on.dataset.refused = "no";
    run(on, async () => {
      try {
        const answer = (await api("plugins", { plugin: p.key, on: wanted })).plugins;
        on.disabled = false; // pluginsSay leaves one that is being changed alone
        for (const key of document.querySelectorAll("#plugin-list [data-refused]")) key.dataset.refused = "no";
        pluginsTaken(answer);
      } catch (error) {
        on.checked = !wanted;
        on.dataset.refused = "yes";
        status.textContent = `Not changed: ${error.message}.`;
        status.classList.add("bad");
      }
    });
  };
  return pluginParts(p, on, status, plHint(FEATURE_HINTS[p.key]));
}

function pluginRow(p) {
  if (p.builtin) return featureRow(p);
  const on = rcEl("input", { type: "checkbox", className: "switch", checked: p.on, id: `plugin-on-${p.key}` });
  const status = rcEl("p", { className: "plugin-status", id: `plugin-status-${p.key}` });

  const host = rcEl("input", { name: "host", value: p.host, maxLength: 253, autocomplete: "off", spellcheck: false, placeholder: "192.168.1.50" });
  const tcp = rcEl("input", { name: "tcp", value: p.tcp, maxLength: 5, inputMode: "numeric", required: true, pattern: "[0-9]+" });
  const auth = rcEl("input", { type: "checkbox", checked: p.has_password });
  const password = rcEl("input", { name: "password", type: "password", maxLength: 64, autocomplete: "new-password" });
  const passwordLabel = rcEl("label", {}, "Password", passwordField(password));
  const showPassword = (saved) => {
    passwordLabel.hidden = !auth.checked;
    password.value = "";
    password.placeholder = saved ? "saved" : "";
  };
  auth.onchange = () => { passwordLabel.hidden = !auth.checked; };
  showPassword(p.has_password);
  const port = rcEl("select", { name: "port" }, ...PLUGIN_PORTS.map(([n, name]) => new Option(`Port ${name}`, n)));
  port.value = p.port;
  const autostart = rcEl("input", { type: "checkbox", checked: p.autostart });
  const search = rcEl("button", { type: "button", className: "plain", textContent: "Search" });
  const found = rcEl("div", { className: "plugin-found" }), said = rcEl("span", { className: "said" }), save = rcEl("button", { textContent: "Save" });
  found.setAttribute("role", "status");
  said.setAttribute("role", "status");
  search.onclick = () => run(search, async () => {
    found.textContent = "Searching…";
    try {
      const list = (await api("plugins/find", { plugin: p.key })).found;
      found.replaceChildren(...(list.length ? list.map((one) => {
        const key = rcEl("button", { type: "button", className: "plain", textContent: `${one.name || p.title}, ${one.host}` });
        key.onclick = () => {
          host.value = one.host;
          tcp.value = one.tcp;
          found.textContent = "Filled in. Now choose Save.";
        };
        return key;
      }) : ["Nothing found. Is it switched on, and on the same network as the Pi? You can also type its address."]));
    } catch (error) {
      found.textContent = "";
      throw error;
    }
  });
  const own = PLUGIN_OWN[p.key]?.form(p) ?? null;
  const form = own ? rcEl("form", {}, ...own.parts, rcEl("footer", {}, save, said)) : rcEl("form", {},
    rcEl("div", { className: "fields four" }, rcEl("div", { className: "beside plugin-address" }, rcEl("label", {}, "Address", host), search),
      rcEl("label", {}, "TCP port", tcp), rcEl("label", {}, "This radio is on ", port)), found,
    rcEl("div", { className: "fields four" }, rcEl("label", { className: "check" }, auth, "It asks for a password"), passwordLabel,
      rcEl("label", { className: "check plugin-address" }, autostart, "Connect when PiSCU-LAN starts")),
    plHint("The Pi keeps the password and never shows it again. It does not go to another address: there you type it again, if that switch asks for one."),
    rcEl("footer", {}, save, said));

  const take = ({ plugins }) => {
    const now = plugins.find((one) => one.key === p.key);
    Object.assign(p, now);
    on.checked = now.on;
    auth.checked = now.has_password;
    showPassword(now.has_password);
    own?.taken();
    pluginsTaken(plugins);
  };
  const say = (text, bad = false) => {
    said.textContent = text;
    said.classList.toggle("bad", bad);
  };
  form.oninput = () => say("");
  form.onsubmit = (event) => {
    event.preventDefault();
    say("");
    run(save, async () => {
      if (own) {
        try {
          take(await api("plugins", { plugin: p.key, on: on.checked, ...own.values() }));
        } catch (error) {
          return say(`Not saved: ${error.message}.`, true);
        }
        return say("Saved.");
      }
      const asked = auth.checked;
      try {
        take(await api("plugins", { plugin: p.key, on: on.checked, port: Number(port.value), host: host.value, tcp: Number(tcp.value),
          auth: auth.checked, password: auth.checked ? password.value : "", autostart: autostart.checked }));
      } catch (error) { // next to the button: the top of the page can be out of sight
        return say(`Not saved: ${error.message}.`, true);
      }
      say(asked && !p.has_password ? "Saved, without a password: the one before was for the other address. If this switch asks for one, type it again." : "Saved.");
    });
  };
  on.onchange = () => {
    pluginPick(p.key);
    say("");
    if (on.checked && !(own ? own.ready() : p.host)) { // nothing to connect to yet
      status.textContent = own ? own.missing : "Search for the switch or type its address, and choose Save.";
      return (own ? own.first : host).focus();
    }
    const wanted = on.checked;
    run(on, async () => {
      try {
        take(await api("plugins", { plugin: p.key, on: wanted }));
      } finally {
        on.checked = p.on;
      }
    });
  };
  return pluginParts(p, on, status, form);
}

function dashboardForm(p) {
  const url = rcEl("input", { name: "url", value: p.url, maxLength: 300, autocomplete: "off", spellcheck: false, required: true });
  const feed = rcEl("input", { name: "feed", value: p.feed, maxLength: 64, autocomplete: "off", spellcheck: false, placeholder: "portable" });
  const key = rcEl("input", { name: "api_key", type: "password", maxLength: 200, autocomplete: "new-password", placeholder: p.has_key ? "saved" : "" });
  const interval = plChoice("interval", p.intervals.map((n) => [n, `${n} seconds`]), p.interval);
  const place = rcEl("input", { type: "checkbox", checked: p.place }), last = rcEl("input", { type: "checkbox", checked: p.last });
  return {
    first: feed,
    missing: "Fill in the feed ID and the API key of the website, and choose Save.",
    ready: () => Boolean(p.feed && p.has_key),
    taken: () => {
      key.value = "";
      key.placeholder = p.has_key ? "saved" : "";
      url.value = p.url;
    },
    parts: [
      rcEl("div", { className: "fields four" }, rcEl("label", { className: "plugin-address" }, "Dashboard", url), rcEl("label", {}, "Feed ID", feed),
        rcEl("label", {}, "API key", passwordField(key)), rcEl("label", {}, "Update at most every", interval)),
      rcEl("div", { className: "row" }, rcEl("label", { className: "check" }, place, "Show my locator and location"), rcEl("label", { className: "check" }, last, "Show the last callsign I worked")),
      plHint("The feed ID and the API key are on the website, at your callsign. Your callsign and locator come from the logbook in use. Everybody can see what is sent."),
      plHint("The Pi keeps the API key and never shows it again. It does not go to another address: there you type it again. Use a feed ID for one feeder only: with the Windows feeder on the same one, they overwrite each other."),
    ],
    values: () => ({ url: url.value, feed: feed.value, api_key: key.value, interval: Number(interval.value), place: place.checked, last: last.checked }),
  };
}

function pluginsSay(plugins) {
  for (const p of plugins) {
    const status = $(`plugin-status-${p.key}`), works = p.on && !p.problem;
    $(`plugin-open-${p.key}`).hidden = !works || p.page === false || !$("plugins-both").closest("#plugins"); // not out of the wizard
    $(`plugin-short-${p.key}`).textContent = !works ? "Off" : p.status?.ok === false ? "Not connected" : "On";
    if (p.builtin) { // the other one can have switched it
      const key = $(`plugin-on-${p.key}`);
      if (key.disabled && !p.problem) continue; // being changed
      key.checked = works;
      if (key.dataset.refused === "yes") continue; // why it was refused stays to be read
    }
    if (!p.on && $(`plugin-on-${p.key}`).checked) continue; // the address is being filled in
    const text = p.problem || (p.status?.text ?? "Off");
    if (status.textContent !== text) status.textContent = text;
    status.classList.toggle("bad", p.status?.ok === false);
    status.classList.toggle("good", p.status?.ok === true);
  }
}

let pluginsTimer = 0;

async function pluginsShow() {
  const { plugins } = await api("plugins");
  const rows = plugins.map(pluginRow);
  $("plugin-list").replaceChildren(...rows.map((row) => row.item));
  $("plugin-panels").replaceChildren(...rows.map((row) => row.panel));
  pluginPick(plugins.some((p) => p.key === pluginShown) ? pluginShown : plugins[0].key);
  pluginsSay(plugins);
  clearInterval(pluginsTimer);
  pluginsTimer = setInterval(async () => {
    if ($("plugins-both").closest("[hidden]")) return clearInterval(pluginsTimer);
    if (document.hidden) return;
    try {
      pluginsSay((await api("plugins")).plugins);
    } catch { /* the next time */ }
  }, 2000);
}

// ---------------------------------------------------------------- the page of a plugin

const plPages = {}; // key: what the page needs to be drawn again

function pluginPage(key, title) {
  const tabs = rcEl("div", { className: "tabs pl-tabs" }), body = {
    control: rcEl("div", { className: "pl-control" }), settings: rcEl("div", { className: "set", hidden: true }), log: rcEl("div", { hidden: true }),
  };
  const page = plPages[key] = { key, title, body, grid: "", lines: [], last: 0, kinds: new Set(["tx", "rx", "info", "error"]) };
  tabs.setAttribute("role", "tablist");
  for (const [name, text] of [["control", "Control"], ["settings", "Settings"], ["log", "Log"]]) {
    const tab = rcEl("button", { type: "button", textContent: text });
    tab.setAttribute("role", "tab");
    tab.setAttribute("aria-selected", name === "control");
    tab.onclick = () => {
      for (const other of tabs.children) other.setAttribute("aria-selected", other === tab);
      for (const [n, part] of Object.entries(body)) part.hidden = n !== name;
      if (name === "settings") plSettings(page).catch(showError);
      if (name === "log") plLines(page);
    };
    tabs.append(tab);
  }
  plControl(page);
  plLog(page);
  return rcEl("section", { id: key, hidden: true, className: "pl" }, rcEl("h1", { textContent: title }), tabs, ...Object.values(body));
}

// What a key does: the Pi answers with the panel as it is then.
const plDo = (page, key, what, value) => run(key, async () => {
  plShow(page, await api("plugins/do", { plugin: page.key, do: what, value, after: page.last }));
});

function plLink(page, title, what, autostart) {
  const key = rcEl("button", { type: "button", className: "plain" }), says = rcEl("strong", { className: "pl-link" });
  const auto = rcEl("input", { type: "checkbox" });
  key.onclick = () => plDo(page, key, what, key.dataset.on !== "1");
  auto.onchange = () => run(auto, () => api("plugins/options", { plugin: page.key, [autostart]: auto.checked }).finally(() => plAsk(page)));
  const frame = rcEl("div", { className: "frame" }, rcEl("h2", { textContent: title }), rcEl("div", { className: "row" }, key, says), rcEl("label", { className: "check" }, auto, "Autostart"));
  return { frame, show(link, starts) {
    key.textContent = link.trying ? "Disconnect" : "Connect";
    key.dataset.on = link.trying ? "1" : "";
    says.textContent = link.text;
    says.className = `pl-link ${link.connected ? "good" : "bad"}`;
    auto.checked = starts;
  } };
}

function plControl(page) {
  const link = plLink(page, page.title, "connect", "autostart"), box = plLink(page, "BCD controller", "bcd_connect", "bcd_autostart");
  const hz = rcEl("output", { className: "pl-hz" }), state = rcEl("output", { className: "pl-state" });
  const auto = rcEl("button", { type: "button", className: "pl-auto" }), swap = rcEl("button", { type: "button", className: "pl-swap", textContent: "SWAP A↔B" });
  const grid = rcEl("div", { className: "pl-grid" }), says = rcEl("p", { className: "pl-says" }), note = rcEl("p", { className: "warning" }), swapHint =
    plHint("SWAP also moves the radio on the other port, and puts both ports on MANUAL.");
  says.setAttribute("role", "status");
  note.setAttribute("role", "alert");
  auto.onclick = () => plDo(page, auto, "auto", !page.now.auto);
  swap.onclick = async () => {
    if (await plConfirm("Swap the antennas?", ["PORT A and PORT B change antennas.", "Both ports go to MANUAL."],
      "The other port goes to MANUAL too: its antenna no longer follows its radio until AUTOMATIC is switched on again for that port.", "Swap")) plDo(page, swap, "swap");
  };
  page.body.control.append(
    rcEl("div", { className: "pl-side" }, link.frame, box.frame,
      rcEl("div", { className: "frame" }, rcEl("h2", { textContent: "Frequency of the radio" }), hz),
      rcEl("div", { className: "frame" }, rcEl("h2", { textContent: "Antenna status" }), state, says, note)),
    rcEl("div", { className: "frame" }, rcEl("h2", { textContent: "Auto / Manual" }), auto, swap, grid, swapHint));
  page.control = { link, box, hz, state, auto, swap, grid, says, note, swapHint };
}

const PL_STATES = { ok: "Antenna OK", busy: "Antenna busy", oob: "Out of band", noant: "No antenna" };

function plShow(page, p) {
  const c = page.control;
  page.now = p;
  c.link.show(p.link, p.autostart);
  c.box.frame.hidden = !p.bcd;
  if (p.bcd) c.box.show({ ...p.bcd.link, text: p.bcd.link.text + (p.bcd.value === null ? "" : `, BCD ${p.bcd.value}`) }, p.bcd.autostart);
  c.hz.textContent = p.hz ? `${(p.hz / 1e6).toFixed(4)} MHz` : "–";
  c.state.textContent = !p.state ? "–" : PL_STATES[p.state] + (p.failsafe ? ": FAILSAFE" : "");
  c.state.classList.toggle("bad", Boolean(p.state) && (p.state !== "ok" || p.failsafe));
  if (c.says.textContent !== p.status) c.says.textContent = p.status;
  if (c.note.textContent !== p.note) c.note.textContent = p.note;
  const there = p.link.connected;
  c.auto.textContent = p.auto ? "AUTOMATIC" : "MANUAL";
  c.auto.classList.toggle("manual", !p.auto);
  c.auto.setAttribute("aria-label", p.auto ? "AUTOMATIC: the antenna follows the radio. Press for MANUAL." : "MANUAL. Press for AUTOMATIC.");
  c.auto.disabled = c.swap.disabled = !there;
  c.swap.hidden = c.swapHint.hidden = !p.can_swap;
  const drawn = JSON.stringify([p.antennas, p.port]);
  if (page.grid !== drawn) {
    page.grid = drawn;
    plGrid(page, p);
  }
  for (const key of c.grid.querySelectorAll("[data-antenna]")) {
    const port = Number(key.dataset.port), antenna = Number(key.dataset.antenna), is = p.ports[port]?.antenna === antenna;
    key.classList.toggle("on", is);
    key.classList.toggle("failsafe", is && p.failsafe && port === p.port);
    key.setAttribute("aria-pressed", is);
    key.disabled = port !== p.port || p.auto || !there;
  }
  for (const line of p.log) if (line[0] > page.last) page.lines.push(line);
  page.last = p.log.at(-1)?.[0] ?? page.last;
  page.lines.splice(0, page.lines.length - 400);
  if (p.log.length && !page.body.log.hidden) plLines(page);
}

function plGrid(page, p) {
  const cells = PLUGIN_PORTS.map(([port, name]) => {
    const key = rcEl("button", { type: "button", className: `pl-port${port === p.port ? " mine" : ""}`, textContent: `PORT ${name}`,
      title: port === p.port ? "This radio is on this port" : `Choose this when the radio is on port ${name}` });
    key.setAttribute("aria-pressed", port === p.port);
    key.onclick = async () => {
      if (port !== p.port && await plConfirm(`Is this radio on port ${name}?`, [`From now on PiSCU-LAN switches port ${name}, and no longer port ${PLUGIN_PORTS[2 - port][1]}.`],
        "With the wrong port the antenna of another radio is switched.", "Yes, use this port")) plDo(page, key, "port", port);
    };
    return key;
  });
  cells.push(rcEl("span", { className: "pl-outputs", textContent: "ANTENNA OUTPUTS" }));
  for (const [antenna, name] of p.antennas) {
    for (const [port, letter] of PLUGIN_PORTS) {
      const key = rcEl("button", { type: "button", textContent: antenna });
      Object.assign(key.dataset, { port, antenna });
      key.setAttribute("aria-label", `Port ${letter}: antenna ${antenna}, ${name}`);
      key.onclick = () => plDo(page, key, "antenna", page.now.ports[port]?.antenna === antenna ? 0 : antenna);
      cells.push(key);
    }
    cells.push(rcEl("span", { textContent: name }));
  }
  page.control.grid.replaceChildren(...cells);
}

async function plAsk(page) {
  try {
    plShow(page, await api("plugins/panel", { plugin: page.key, after: page.last }));
  } catch (error) {
    showError(error);
  }
}

let plTimer = 0;

async function pluginOpen(key) {
  const page = plPages[key];
  if (PLUGIN_OWN[key]) return PLUGIN_OWN[key].open(page);
  clearInterval(plTimer);
  await plAsk(page);
  if (!page.body.settings.hidden) await plSettings(page);
  plTimer = setInterval(async () => {
    if ($(key).hidden) return clearInterval(plTimer);
    if (document.hidden) return;
    try {
      plShow(page, await api("plugins/panel", { plugin: key, after: page.last }));
    } catch { /* the next time */ }
  }, 1000);
}

// ---------------------------------------------------------------- the log of a plugin

function plLog(page) {
  const kinds = [["tx", "Sent"], ["rx", "Received"], ["info", "Info"], ["error", "Errors"]].map(([kind, text]) => {
    const label = plCheck("", text, true);
    label.firstChild.onchange = (event) => {
      page.kinds[event.target.checked ? "add" : "delete"](kind);
      plLines(page);
    };
    return label;
  });
  const clear = rcEl("button", { type: "button", className: "plain", textContent: "Clear" });
  clear.onclick = () => { page.lines = []; plLines(page); };
  page.pre = rcEl("pre", { className: "pl-log", tabIndex: 0 });
  page.body.log.append(rcEl("div", { className: "row" }, ...kinds, clear), page.pre);
}

function plLines(page) {
  const pre = page.pre, below = pre.scrollHeight - pre.scrollTop - pre.clientHeight < 40;
  pre.replaceChildren(...page.lines.filter(([, , kind]) => page.kinds.has(kind)).map(([, at, kind, text]) =>
    rcEl("span", { className: `pl-${kind}`, textContent: `${new Date(at * 1000).toTimeString().slice(0, 8)}  ${kind.toUpperCase().padEnd(5)}  ${text}\n` })));
  if (below) pre.scrollTop = pre.scrollHeight;
}

// ---------------------------------------------------------------- the settings of a plugin

function plConfirm(title, lines, warning, go) {
  const box = $("plugin-confirm");
  if (box.open) return Promise.resolve(false);
  $("plugin-confirm-title").textContent = title;
  $("plugin-confirm-list").replaceChildren(...lines.map((textContent) => rcEl("li", { textContent })));
  $("plugin-confirm-text").textContent = warning;
  $("plugin-confirm-go").textContent = go;
  box.returnValue = "";
  box.showModal();
  return new Promise((done) => box.addEventListener("close", () => done(box.returnValue === "go"), { once: true }));
}

const PL_PARTS = { basic: "Basic", bands: "Bands", antennas: "Antennas", stack: "Stack", failsafe: "Failsafe", bcd: "BCD controller" };

async function plSettings(page) {
  const body = page.body.settings;
  if (!body.children.length) body.append(rcEl("p", { textContent: "Reading the settings of the switch…" }));
  const c = page.config = await api("plugins/config", { plugin: page.key });
  const parts = [...c.parts, ...(c.own_failsafe ? ["failsafe"] : []), "bcd"];
  if (!parts.includes(page.part)) page.part = parts[0];
  const keys = rcEl("div", { className: "row pl-parts" }, ...parts.map((part) => {
    const key = rcEl("button", { type: "button", className: "plain", textContent: PL_PARTS[part] });
    key.setAttribute("aria-pressed", part === page.part);
    key.onclick = () => { page.part = part; plSettings(page).catch(showError); };
    return key;
  }));
  const connection = rcEl("p", { className: "hint" }, "The address, the password and on or off are under ", rcEl("a", { href: "#plugins", textContent: "Configuration, Plugins", onclick: () => { pluginShown = page.key; } }), ".");
  const own = page.part === "bcd" || (page.part === "failsafe" && c.own_failsafe);
  const form = own ? { bcd: plBcd, failsafe: plOwnFailsafe }[page.part](page, c) :
    c.switch ? { basic: plBasic, bands: plBands, antennas: plAntennas, stack: plStack, failsafe: plFailsafe }[page.part](page, c.switch, c) :
      rcEl("p", { className: "warning", textContent: c.problem });
  body.replaceChildren(keys, form, connection);
}

// A form for a part of the settings. ``values`` reads it; in the switch itself only after a yes.
function plForm(page, title, inSwitch, values, ...children) {
  const save = rcEl("button", { textContent: inSwitch ? "Write to the switch…" : "Save" }), said = rcEl("span", { className: "said" });
  const again = rcEl("button", { type: "button", className: "plain", textContent: "Undo changes" });
  said.setAttribute("role", "status");
  again.onclick = () => plSettings(page).catch(showError);
  const form = rcEl("form", { className: "frame" }, rcEl("h2", { textContent: title }), ...children, rcEl("footer", {}, save, again, said));
  form.oninput = () => { said.textContent = ""; };
  form.onsubmit = (event) => {
    event.preventDefault();
    said.textContent = "";
    run(save, async () => {
      if (inSwitch) {
        const request = { plugin: page.key, part: page.part, values: values(form.elements) };
        let answer = await api("plugins/write", request);
        // What is agreed with is what is written: if it became something else meanwhile, it is asked again.
        while (!answer.done) {
          if (!answer.changes.length) return void (said.textContent = "Nothing was changed.");
          if (!await plConfirm(`Write this to the ${page.title}?`, answer.changes,
            "This changes the switch itself, also for the radio on the other port and for other programs. The antenna can switch right away.", "Write to the switch")) return;
          answer = await api("plugins/write", { ...request, confirm: answer.changes });
        }
      } else {
        await api("plugins/options", { plugin: page.key, ...values(form.elements) });
      }
      await plSettings(page);
      page.body.settings.querySelector(".said").textContent = inSwitch ? "Written to the switch." : "Saved.";
    });
  };
  return form;
}

const plChoice = (name, options, value) => {
  const select = rcEl("select", { name }, ...options.map(([v, text]) => new Option(text, v)));
  select.value = value;
  return select;
};
const plChoices = (s, none) => [...(none ? [[0, none]] : []), ...s.antennas.map((a) => [a.n, `${a.n}: ${a.name}`])];

function plBasic(page, s) {
  const b = s.basic, more = "bandcheck" in b;
  return plForm(page, "Basic", true, (f) => ({ name: f.name.value, ...(more ? { inband_port: Number(f.inband_port.value), bandcheck: f.bandcheck.checked } : {}) }),
    rcEl("label", {}, "Name of the switch", rcEl("input", { name: "name", value: b.name, maxLength: 30, required: true })),
    ...(more ? [rcEl("label", {}, "In-band port", plChoice("inband_port", [[0, "None"], [1, "Port A"], [2, "Port B"]], b.inband_port)),
      plCheck("bandcheck", "Band protection", b.bandcheck)] : []));
}

const plMhz = (hz) => (hz / 1e6).toFixed(hz % 1000 ? 6 : 3);

function plBands(page, s) {
  const output = s.bands.some((b) => "output" in b) && page.config.parts.includes("stack"); // only the Meister has these
  const rows = s.bands.map((b) => {
    const field = (name, value, more) => rcEl("input", { value, ariaLabel: `Band ${b.n}, ${name}`, ...more });
    const row = { n: b.n, name: field("name", b.name, { maxLength: 15 }), start: field("start (MHz)", plMhz(b.start), { inputMode: "decimal", pattern: "[0-9]+([.,][0-9]{1,6})?", required: true }),
      stop: field("end (MHz)", plMhz(b.stop), { inputMode: "decimal", pattern: "[0-9]+([.,][0-9]{1,6})?", required: true }) };
    if (output) {
      row.output = plChoice("", [[0, "None"], ...[1, 2, 3, 4, 5, 6, 7, 8].map((n) => [n, n])], b.output);
      row.output.ariaLabel = `Band ${b.n}, output`;
    }
    return row;
  });
  const hz = (field) => Math.round(Number(field.value.replace(",", ".")) * 1e6);
  return plForm(page, "Bands", true, () => rows.map((r) => ({ n: r.n, name: r.name.value, start: hz(r.start), stop: hz(r.stop), ...(output ? { output: Number(r.output.value) } : {}) })),
    plHint(`From and to in MHz. Both 0: not in use.${output ? " Output: the band output of the Meister, for a filter or an amplifier." : ""}`),
    rcEl("div", { className: "pl-scroll" }, rcEl("table", { className: "pl-table" },
      rcEl("thead", {}, rcEl("tr", {}, ...["", "Name", "From", "To", ...(output ? ["Output"] : [])].map((textContent) => rcEl("th", { textContent })))),
      rcEl("tbody", {}, ...rows.map(({ n, ...fields }) => rcEl("tr", {}, rcEl("th", { textContent: n }), ...Object.values(fields).map((f) => rcEl("td", {}, f))))))));
}

// Which antenna is for which band: a column per antenna, a row per band in use.
function plAntennas(page, s, c) {
  const columns = s.antennas.map((a) => ({ a, name: rcEl("input", { value: a.name, maxLength: 31, required: true, ariaLabel: `Name of antenna ${a.n}` }), boxes: [] }));
  const body = c.used.map(([band, bandName]) => rcEl("tr", {}, rcEl("th", { textContent: bandName }), ...columns.map(({ a, boxes }) =>
    rcEl("td", {}, ...s.masks.map(([mask, title]) => {
      const box = rcEl("input", { type: "checkbox", checked: Boolean(a[mask] >>> band & 1), ariaLabel: `Antenna ${a.n}, ${bandName}, ${title}` });
      boxes.push([mask, band, box]);
      return rcEl("label", { title: `${a.name}, ${bandName}, ${title}` }, box, title);
    })))));
  const values = () => columns.map(({ a, name, boxes }) => {
    const row = { n: a.n, name: name.value };
    for (const [mask] of s.masks) row[mask] = a[mask]; // also the bands that are not shown
    for (const [mask, band, box] of boxes) row[mask] = (box.checked ? row[mask] | 1 << band : row[mask] & ~(1 << band)) >>> 0;
    return row;
  });
  const which = c.parts.includes("stack") ? "TX" : "RX";
  return plForm(page, "Antennas", true, values,
    plHint(`Tick the bands that each antenna is for. In AUTOMATIC the port gets the first antenna with ${which} ticked for the band.`),
    rcEl("div", { className: "pl-scroll" }, rcEl("table", { className: "pl-table pl-masks" },
      rcEl("thead", {}, rcEl("tr", {}, rcEl("th"), ...columns.map(({ a, name }) => rcEl("th", {}, `${a.n}`, name)))), rcEl("tbody", {}, ...body))));
}

function plStack(page, s) {
  const { in_use: used, serial } = s.stack;
  const options = s.slaves.map((one) => [one.serial, `${one.name || "Antenna Meister"} (${one.serial}), ${one.antennas} antennas`]);
  if (serial && !options.some(([v]) => v === serial)) options.unshift([serial, `${serial}, not seen now`]);
  const again = rcEl("button", { type: "button", className: "plain", textContent: "Search again" });
  again.onclick = () => run(again, () => plSettings(page));
  return plForm(page, "Stack", true, (f) => ({ in_use: f.in_use.checked, serial: f.serial.value }),
    plHint("A second Antenna Meister as slave gives antennas 9 to 16. The switch itself finds the others on the network."),
    plCheck("in_use", "Use a slave", used),
    rcEl("div", { className: "beside" }, rcEl("label", {}, "Slave", plChoice("serial", options.length ? options : [["", "None found"]], serial || options[0]?.[0] || "")), again));
}

function plFailsafe(page, s) {
  const f = s.failsafe;
  return plForm(page, "Failsafe", true, (e) => ({ enabled: e.enabled.checked, busy: e.busy.checked, oob: e.oob.checked, noant: e.noant.checked,
    primary: Number(e.primary.value), secondary: Number(e.secondary.value) }),
    plHint("The switch does this itself, and only in AUTOMATIC."),
    plCheck("enabled", "Use the failsafe antenna", f.enabled), plCheck("busy", "When the other port has the antenna", f.busy), plCheck("oob", "Out of band", f.oob),
    plCheck("noant", "When there is no antenna for the band", f.noant),
    rcEl("div", { className: "fields" }, rcEl("label", {}, "First antenna", plChoice("primary", plChoices(s, "None"), f.primary)),
      rcEl("label", {}, "Second antenna, when the first is in use", plChoice("secondary", plChoices(s, "None"), f.secondary))));
}

function plOwnFailsafe(page, c) {
  const o = c.options, antennas = c.switch ? plChoices(c.switch) : [1, 2, 3, 4, 5, 6, 7, 8].map((n) => [n, `Antenna ${n}`]);
  return plForm(page, "Failsafe", false, (e) => ({ failsafe: e.failsafe.checked, failsafe_antenna: Number(e.antenna.value), failsafe_oob: e.oob.checked }),
    plHint("PiSCU-LAN does this, not the switch: only in AUTOMATIC, and while PiSCU-LAN is connected to it."),
    plCheck("failsafe", "Use the failsafe antenna when the other port has the antenna", o.failsafe),
    plCheck("oob", "Also out of band", o.failsafe_oob),
    rcEl("label", {}, "Failsafe antenna", plChoice("antenna", antennas, o.failsafe_antenna)));
}

function plBcd(page, c) {
  const o = c.options, ports = c.serial_ports.map((p) => [p.id, p.name]);
  if (o.bcd_port && !ports.some(([id]) => id === o.bcd_port)) ports.unshift([o.bcd_port, "The one chosen before, not plugged in now"]);
  const again = rcEl("button", { type: "button", className: "plain", textContent: "Refresh" });
  again.onclick = () => run(again, () => plSettings(page));
  const numbers = c.bcd_bands.map((name, i) => rcEl("label", {}, name, plChoice("", Array.from({ length: 16 }, (_, n) => [n, n]), o.bcd_map[i])));
  return plForm(page, "BCD controller", false, (e) => ({ bcd: e.bcd.checked, bcd_port: e.port.value, bcd_zero: e.zero.checked,
    bcd_map: numbers.map((label) => Number(label.querySelector("select").value)) }),
    plHint("The BCD controller of Station Manager, on a USB port of the Pi. It gets the band of the radio as a number, for a filter or an amplifier, also when the switch is not connected. The serial ports of the radio are not in the list."),
    plCheck("bcd", "Use a BCD controller", o.bcd),
    rcEl("div", { className: "beside" }, rcEl("label", {}, "Serial port", plChoice("port", ports.length ? ports : [["", "None found"]], o.bcd_port || ports[0]?.[0] || "")), again),
    plCheck("zero", "Send 0 outside these bands", o.bcd_zero),
    rcEl("h3", { textContent: "Number per band" }), rcEl("div", { className: "pl-numbers" }, ...numbers));
}
