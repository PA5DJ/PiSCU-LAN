// The plugins: their page under Configuration.
// Uses app.js: $, api, run, rcEl. The Pi sends data only; everything is drawn here.

const PLUGIN_PORTS = [[1, "A"], [2, "B"]];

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
  const status = rcEl("p", { className: "plugin-status", id: `plugin-status-${p.key}` });
  status.setAttribute("role", "status");
  const form = rcEl("form", { className: "frame" },
    rcEl("h2", { textContent: p.title }),
    rcEl("p", { textContent: p.about }),
    rcEl("label", { className: "check" }, on, " Use this plugin"),
    ...pluginAddress(p),
    rcEl("label", {}, "This radio is on ", port),
    status,
    rcEl("footer", {}, save, said));
  form.oninput = () => { said.textContent = ""; };
  form.onsubmit = (event) => {
    event.preventDefault();
    said.textContent = "";
    run(save, async () => {
      const f = form.elements;
      const { plugins } = await api("plugins", { plugin: p.key, on: on.checked, port: Number(port.value),
        host: f.host.value, tcp: Number(f.tcp.value), password: f.password.value });
      f.password.value = "";
      f.password.placeholder = plugins.find((one) => one.key === p.key).has_password ? "saved" : "";
      pluginsSay(plugins);
      said.textContent = "Saved.";
    });
  };
  return form;
}

function pluginsSay(plugins) {
  for (const p of plugins) {
    const status = $(`plugin-status-${p.key}`);
    const text = p.status?.text ?? "";
    if (status.textContent !== text) status.textContent = text;
    status.classList.toggle("bad", p.status?.ok === false);
  }
}

let pluginsTimer = 0;

async function pluginsShow() {
  const { plugins } = await api("plugins");
  $("plugin-list").replaceChildren(...plugins.map(pluginForm));
  pluginsSay(plugins);
  clearInterval(pluginsTimer);
  pluginsTimer = setInterval(async () => {
    if ($("plugins").hidden) return clearInterval(pluginsTimer);
    if (document.hidden) return;
    try {
      pluginsSay((await api("plugins")).plugins);
    } catch { /* the next time */ }
  }, 2000);
}
