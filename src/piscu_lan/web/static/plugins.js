// The plugins: their page under Configuration, and the Antenna panels on Rig control.
// Uses app.js: $, api, run, rcEl, rcFrame, rig. The Pi sends data only; everything is drawn here.

const PLUGIN_PORTS = [[1, "A"], [2, "B"]];
const pluginPort = (port) => PLUGIN_PORTS.find(([n]) => n === port)[1];

// ------------------------------------------------- the page

function pluginForm(p) {
  const on = rcEl("input", { type: "checkbox", name: "on", checked: p.on });
  const port = rcEl("select", { name: "port" }, ...PLUGIN_PORTS.map(([n, name]) => new Option(`Port ${name}`, n)));
  port.value = p.port;
  const said = rcEl("span", { className: "said" }), save = rcEl("button", { textContent: "Save" });
  said.setAttribute("role", "status");
  const form = rcEl("form", { className: "frame" },
    rcEl("h2", { textContent: p.title }),
    rcEl("p", { textContent: p.about }),
    rcEl("label", { className: "check" }, on, " Use this plugin"),
    rcEl("label", {}, "This radio is on ", port),
    rcEl("footer", {}, save, said));
  form.oninput = () => { said.textContent = ""; };
  form.onsubmit = (event) => {
    event.preventDefault();
    said.textContent = "";
    run(save, async () => {
      await api("plugins", { plugin: p.key, on: on.checked, port: Number(port.value) });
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
      `${p.title}, port ${pluginPort(p.port)}: ${!p.connected ? "no connection" : p.switching ? "switching…" : "connected"}` }));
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
