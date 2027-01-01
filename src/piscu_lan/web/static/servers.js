// The page Logbook settings: the QRZ.com login, and the database servers with logbooks, laid out as in ShackAssistant's settings.
// Uses app.js: $, run, rcEl, showError; logbook.js: logApi, logBook, logState, logShowBooks.

const SERVERS_ROWS = 5; // lines in the table at least
let serversPicked = ""; // the key of the one in the form, "" for a new one

function serversPick(key) {
  const s = logState.servers.find((one) => one.server === key), form = $("servers-form"), f = form.elements;
  serversPicked = s ? key : "";
  $("servers-form-title").textContent = s ? s.name : "New server";
  f.kind.replaceChildren(...Object.entries(logState.kinds).map(([kind, title]) => new Option(title, kind)));
  f.kind.value = s?.kind ?? "shackassistant";
  f.kind.disabled = Boolean(s); // its logbooks are of that program
  for (const name of ["name", "host", "user"]) f[name].value = s?.[name] ?? "";
  f.port.value = s?.port ?? 3306;
  f.password.value = "";
  f.password.placeholder = s ? "saved" : "";
  $("servers-said").textContent = "";
  for (const row of $("servers-rows").children) {
    if (!row.dataset.server) continue;
    row.classList.toggle("picked", row.dataset.server === serversPicked);
    row.setAttribute("aria-selected", row.dataset.server === serversPicked);
  }
  for (const id of ["servers-rename", "servers-delete"]) $(id).disabled = !s;
}

function serversDraw(key) {
  const list = logState.servers, used = logBook()?.server.split("/")[0]; // the one of the logbook in use
  $("servers-rows").replaceChildren(...list.map((s) => {
    const row = rcEl("tr", { tabIndex: 0 }, ...[s.server === used ? "→" : "", s.name, logState.kinds[s.kind] ?? s.kind, s.host, s.port, s.user].map((textContent) => rcEl("td", { textContent })));
    if (s.server === used) row.firstChild.setAttribute("aria-label", "In use");
    row.dataset.server = s.server;
    row.classList.toggle("in-use", s.server === used);
    row.onclick = () => serversPick(s.server);
    row.onkeydown = (event) => { if (event.key === "Enter" || event.key === " ") { event.preventDefault(); serversPick(s.server); } };
    return row;
  }), ...Array.from({ length: Math.max(0, SERVERS_ROWS - list.length) }, () => rcEl("tr", {}, ...Array.from({ length: 6 }, () => rcEl("td")))));
  serversPick(list.some((s) => s.server === key) ? key : (list.find((s) => s.server === used) ?? list[0])?.server);
}

function qrzDraw(said) {
  const f = $("qrz-form").elements;
  f.username.value = logState.qrz;
  f.password.value = "";
  f.password.placeholder = logState.qrz ? "saved" : "";
  $("qrz-remove").hidden = !logState.qrz;
  $("qrz-said").textContent = said;
}

async function serversShow() {
  logShowBooks(await logApi({ do: "books" }));
  qrzDraw("");
  serversDraw(serversPicked);
}

document.addEventListener("DOMContentLoaded", () => {
  const form = $("servers-form"), f = form.elements;
  const typed = () => ({ server: serversPicked, ...Object.fromEntries(["kind", "name", "host", "port", "user", "password"].map((name) => [name, f[name].value])) });
  const say = (text) => { $("servers-said").textContent = text; };
  const at = () => logState.servers.find((s) => s.server === serversPicked);
  $("servers-new").onclick = () => { serversPick(""); f.name.focus(); };
  $("servers-rename").onclick = () => { f.name.focus(); f.name.select(); };
  $("servers-delete").onclick = () => {
    const s = at(), books = logState.books.filter((b) => b.server.split("/")[0] === s.server), waiting = books.reduce((n, b) => n + b.waiting, 0);
    if (!confirm(`Delete ${s.name} and its login from the Pi?${books.length ? ` These logbooks leave the Pi too: ${books.map((b) => b.name).join(", ")}.` : ""} On the server nothing is deleted.${waiting ? ` But ${waiting} ${waiting === 1 ? "change" : "changes"} made here did not get there yet, and will be lost.` : ""}`)) return;
    run($("servers-delete"), async () => {
      logShowBooks(await logApi({ do: "sql-forget", server: s.server }));
      logWipe();
      serversDraw("");
    }).then(() => { $("servers-delete").disabled = !at(); });
  };
  $("servers-test").onclick = () => {
    if (!form.reportValidity()) return;
    say("Connecting…");
    run($("servers-test"), async () => {
      try {
        const { books } = await logApi({ do: "sql-test", ...typed() });
        say(`The connection works. ${books ? `This account sees ${books} ${books === 1 ? "logbook" : "logbooks"}.` : "This account sees no logbooks yet."}`);
      } catch (error) { say(""); throw error; }
    });
  };
  const qrz = $("qrz-form"), qrzSet = async (username, password, said) => {
    $("qrz-said").textContent = "";
    logState = await logApi({ do: "qrz-login", username, password });
    qrzDraw(said);
  };
  onSubmit(qrz, () => qrzSet(qrz.elements.username.value, qrz.elements.password.value, "QRZ accepted the login."));
  $("qrz-remove").onclick = () => run($("qrz-remove"), () => qrzSet("", "", "The login is removed."));
  form.onsubmit = (event) => {
    event.preventDefault();
    say("");
    run($("servers-save"), async () => {
      const had = new Set(logState.servers.map((s) => s.server));
      logShowBooks(await logApi({ do: "sql-save", ...typed() }));
      serversDraw(serversPicked || logState.servers.find((s) => !had.has(s.server))?.server);
      say("Saved.");
    });
  };
});
