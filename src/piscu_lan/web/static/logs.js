// The page Logs: what the Pi wrote down, per subject. Uses app.js: $, api, run, rcEl, showError.

const LOGS = { uploads: "Uploads", logbook: "Logbook", digi: "FT8 / FT4", network: "Network", radio: "Radio and system" };
let logsLog = "";
let logsAsked = 0; // the latest request: an older answer that comes later is not shown

const logsWanted = () => ({ log: logsLog, text: $("logs-text").value.trim(), problems: $("logs-problems").checked });

async function logsShow() {
  const mine = ++logsAsked, found = await api("logs", logsWanted());
  if (mine !== logsAsked) return;
  for (const key of $("logs-choose").children) {
    key.classList.toggle("on", key.dataset.log === logsLog);
    key.setAttribute("aria-pressed", key.dataset.log === logsLog);
  }
  $("logs-count").textContent = !found.count ? "Nothing yet." : found.lines.length < found.count ? `The latest ${found.lines.length} of ${found.count} lines` : `${found.count} lines`;
  $("logs-rows").replaceChildren(...found.lines.map((one) => {
    const row = rcEl("tr", {}, ...[one.at, LOGS[one.log], one.text].map((textContent) => rcEl("td", { textContent })));
    row.dataset.level = one.level;
    return row;
  }));
}

// New lines come by themselves, but not while somebody reads further down or selects text.
setInterval(() => {
  if (!$("logs").hidden && !document.hidden && $("logs-table").scrollTop === 0 && getSelection().isCollapsed) logsShow().catch(() => {});
}, 5000);

document.addEventListener("DOMContentLoaded", () => {
  let typing = 0;
  for (const key of $("logs-choose").children) key.onclick = () => { logsLog = key.dataset.log; $("logs-table").scrollTop = 0; logsShow().catch(showError); };
  $("logs-text").oninput = () => { clearTimeout(typing); typing = setTimeout(() => logsShow().catch(showError), 200); };
  $("logs-problems").onchange = () => logsShow().catch(showError);
  $("logs-save").onclick = () => run($("logs-save"), async () => {
    const { lines } = await api("logs", { ...logsWanted(), all: true });
    const text = lines.reverse().map((one) => `${one.at} ${one.level.padEnd(7)} ${LOGS[one.log]}: ${one.text}\n`).join("");
    const link = rcEl("a", { href: URL.createObjectURL(new Blob([text], { type: "text/plain" })), download: `piscu-lan-${logsLog || "all"}.log` });
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  });
});
