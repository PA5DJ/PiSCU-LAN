// The colour theme, per browser. Loaded in <head>, before the page shows, so it does not flash.
"use strict";
const THEMES = { system: "System", light: "Light", grey: "Light grey", dark: "Dark", slate: "Slate", night: "Night (red)", contrast: "High contrast" };

function themeSet(name) {
  if (!(name in THEMES)) name = "system";
  if (name === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = name;
  try { localStorage.setItem("piscu-theme", name); } catch { /* private mode: only for this page */ }
  return name;
}

let themeNow = "system";
try { themeNow = localStorage.getItem("piscu-theme") ?? "system"; } catch { /* keep the default */ }
themeNow = themeSet(themeNow);

document.addEventListener("DOMContentLoaded", () => {
  const pick = document.getElementById("theme");
  for (const [value, label] of Object.entries(THEMES)) pick.add(new Option(label, value, false, value === themeNow));
  pick.addEventListener("change", () => { themeNow = themeSet(pick.value); });
});
