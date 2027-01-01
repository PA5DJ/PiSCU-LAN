// The plugins: their page under Configuration, and the Antenna panels on Rig control.
// Uses app.js: $, api, run, rcEl, rcFrame, rig. The Pi sends data only; everything is drawn here.

const PLUGIN_PORTS = [[1, "A"], [2, "B"]];
const pluginPort = (port) => PLUGIN_PORTS.find(([n]) => n === port)[1];

// ------------------------------------------------- the page

// The address, TCP port and password of a switch on the network, and the key that searches for it.
function pluginAddress(p) {
  const host = rcEl("input", { name: "host", value: p.host, maxLength: 253, autocomplete: "off", spellcheck: false, placeholder: "192.168.1.50" });
  const tcp = rcEl("input", { name: "tcp", value: p.tcp, maxLength: 5, inputMode: "numeric", required: true, pattern: "[0-9]+" });
  const password = rcEl("input", { name: "password", type: "password", maxLength: 64, autocomplete: "new-password", placeholder: p.has_password ? "saved" : "" });
  const search = rcEl("button", { type: "button", className: "plain", textContent: "Search" });
  const found = rcEl("div", { className: "plugin-found" });
  found.setAttribute("role", "status");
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
  return [
    rcEl("div", { className: "beside" }, rcEl("label", {}, "Address", host), search), found,
    rcEl("div", { className: "fields" }, rcEl("label", {}, "TCP port", tcp), rcEl("label", {}, "Password, if it has one", password)),
    rcEl("p", { className: "hint", textContent: "The Pi keeps the password and never shows it again. With another address, type it again." }),
  ];
}

function pluginForm(p) {
  const on = rcEl("input", { type: "checkbox", name: "on", checked: p.on });
  const port = rcEl("select", { name: "port" }, ...PLUGIN_PORTS.map(([n, name]) => new Option(`Port ${name}`, n)));
  port.value = p.port;
  const said = rcEl("span", { className: "said" }), save = rcEl("button", { textContent: "Save" });
  said.setAttribute("role", "status");
  const address = p.network ? pluginAddress(p) : [];
  const form = rcEl("form", { className: "frame" },
    rcEl("h2", { textContent: p.title }),
    rcEl("p", { textContent: p.about }),
    rcEl("label", { className: "check" }, on, " Use this plugin"),
    ...address,
    rcEl("label", {}, "This radio is on ", port),
    rcEl("footer", {}, save, said));
  form.oninput = () => { said.textContent = ""; };
  form.onsubmit = (event) => {
    event.preventDefault();
    said.textContent = "";
    run(save, async () => {
      const f = form.elements, typed = { plugin: p.key, on: on.checked, port: Number(port.value) };
      if (p.network) Object.assign(typed, { host: f.host.value, tcp: Number(f.tcp.value), password: f.password.value });
      const { plugins } = await api("plugins", typed);
      if (p.network) {
        f.password.value = "";
        f.password.placeholder = plugins.find((one) => one.key === p.key).has_password ? "saved" : "";
      }
      said.textContent = on.checked ? "Saved. The Antenna panel is on Rig control." : "Saved.";
    });
  };
  return form;
}

async function pluginsShow() {
  const { plugins } = await api("plugins");
  $("plugin-list").replaceChildren(...plugins.map(pluginForm));
}

// ------------------------------------------------- the panels

let pluginsDrawn = ""; // what the panels show now

function pluginFrame(p) {
  const keys = p.antennas.map(({ id, name }) => {
    const key = rcEl("button", { type: "button", className: "rc-key", textContent: name });
    const taken = p.other === id;
    key.classList.toggle("on", p.selected === id);
    key.setAttribute("aria-pressed", p.selected === id);
    key.disabled = !p.connected || p.switching || taken;
    if (taken) key.title = `In use on port ${pluginPort(3 - p.port)}`;
    key.onclick = () => run(key, async () => {
      try {
        await api("antenna", { plugin: p.key, antenna: id });
      } finally {
        pluginsDrawn = ""; // draw again: run() enables the key whatever the state is
        setTimeout(pluginsDraw);
      }
    });
    return key;
  });
  const frame = rcFrame("Antenna", rcEl("div", { className: "rc-grid rc-antennas" }, ...keys),
    rcEl("div", { className: "rc-antenna-state", textContent:
      `${p.title}, port ${pluginPort(p.port)}: ${!p.connected ? (p.problem ? `no connection: ${p.problem}` : "connecting…") : p.switching ? "switching…" : p.note || "connected"}` }));
  frame.dataset.tab = "band"; // on a phone
  return frame;
}

function pluginsDraw() {
  const now = JSON.stringify(rig?.plugins ?? []);
  if (now === pluginsDrawn) return;
  pluginsDrawn = now;
  $("rc-plugins").replaceChildren(...(rig?.plugins ?? []).map(pluginFrame));
  $("rc-plugins").hidden = !rig?.plugins?.length;
}
