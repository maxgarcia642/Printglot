"use strict";

// ------------------------------------------------------------ small helpers

const $ = (selector, root = document) => root.querySelector(selector);

/** Build an element. Text always goes in as text, so nothing a printer says can become markup. */
function h(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e && typeof v !== "string") e[k] = v;
    else e.setAttribute(k, v === true ? "" : v);
  }
  e.append(...kids.flat().filter((x) => x !== null && x !== undefined && x !== false));
  return e;
}

async function call(method, path, body) {
  let r;
  try {
    r = await fetch("/api/" + path, {
      // Only this page can add the header, so no other web page can speak to the service.
      method, body, cache: "no-store", headers: { "X-Printglot": "1" },
    });
  } catch {
    throw new Error("Printglot is not running on this computer. Start it with: printglot serve");
  }
  if ((r.headers.get("Content-Type") || "").startsWith("application/json")) {
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || "Printglot could not do that.");
    return data;
  }
  if (!r.ok) throw new Error("Printglot could not do that.");
  const name = /filename="([^"]+)"/.exec(r.headers.get("Content-Disposition") || "");
  return { blob: await r.blob(), name: name ? name[1] : "print.prn" };
}

let quiet;
function say(text) {
  $("#say").textContent = text;
  clearTimeout(quiet);
  quiet = setTimeout(() => { $("#say").textContent = ""; }, 7000);
}

const size = (n) => n < 1000 ? n + " bytes" : n < 1e6 ? Math.round(n / 1e3) + " KB" : (n / 1e6).toFixed(1) + " MB";
const OWNER_ONLY = ["driver", "firmware"];     // options that name a file on this computer are set on the command line
const pick = (label, id, choices, value) => h("div", { class: "field" }, h("label", { for: id }, label),
  h("select", { id }, choices.map(([v, t]) => h("option", { value: v, selected: v === value }, t))));

// ------------------------------------------------------------ what the page knows

let state = null;                 // the last answer from the service
let files = [];                   // documents waiting to be printed
let shown = "";                   // the settings the main panel was drawn from
let jobsShown = "";
let known = null;                 // job numbers seen so far, to spot new ones
let system = null;                // which set of connection steps is open
let languages = null;

const current = () => {
  const list = state ? state.printers : [];
  const id = decodeURIComponent(location.hash.slice(1));
  return list.find((p) => p.id === id) || list[0] || null;
};

// ------------------------------------------------------------ the list of printers

const mood = (p) => p.state === "stopped" ? (p.message || "Not answering.") : p.state === "printing" ?
  (p.waiting > 1 ? "Printing, " + (p.waiting - 1) + " waiting" : "Printing") : p.accepting ? "Ready" : "Not taking jobs";

function drawList() {
  const now = current();
  $("#printers").replaceChildren(...state.printers.map((p) => h("li", {},
    h("button", { type: "button", "aria-current": p === now ? "true" : null, onclick: () => { location.hash = p.id; } },
      h("strong", {}, p.name), h("span", { class: p.state === "stopped" ? "bad" : null }, p.state === "stopped" ? "Not answering" : mood(p))))));
}

// ------------------------------------------------------------ the main panel

function drawMain() {
  const p = current();
  const main = $("#main");
  if (!p) {
    main.replaceChildren(h("div", { class: "welcome" },
      h("h2", {}, "Add your first printer"),
      h("p", {}, "Printglot looks for printers on USB, on this network and in this computer's own list. " +
        "Pick one, and every phone and computer nearby can print to it as if it were new."),
      h("button", { type: "button", class: "act", onclick: openAdd }, "Add a printer")));
    return;
  }
  const paper = [["", title(p, p.media_default) + " (usual)"],
    ...p.media_choices.filter(([name]) => name !== p.media_default)];
  main.replaceChildren(
    h("div", { class: "head" },
      h("div", {}, h("h2", {}, p.name), h("p", { id: "mood" }),
        h("p", {}, [p.make_model && p.make_model !== p.name ? p.make_model + ". " : "", "Speaks " + p.language_title + ". ",
          p.color_now ? "Color" : "Black only", p.duplex_now ? ", two-sided." : "."])),
      h("div", { class: "tools" },
        h("button", { type: "button", class: "text", onclick: testPage }, "Print a test page"),
        h("button", { type: "button", class: "text", onclick: () => openSettings(p) }, "Settings"))),
    h("div", { class: "feeder" },
      h("label", { class: "sheet", id: "sheet" },
        h("input", { type: "file", class: "sr", id: "file", multiple: true, onchange: (e) => take(e.target.files) }),
        h("b", { id: "sheet-title" }), h("span", { id: "sheet-note" }))),
    h("div", { class: "ticket" },
      h("div", { class: "field" }, h("label", { for: "copies" }, "Copies"),
        h("input", { id: "copies", type: "number", min: "1", max: "999", value: "1", inputmode: "numeric" })),
      pick("Sides", "sides", p.duplex_now ? [["one-sided", "One side"], ["two-sided-long-edge", "Both, like a book"],
        ["two-sided-short-edge", "Both, like a notepad"]] : [["one-sided", "One side"]], "one-sided"),
      pick("Color", "color", p.color_now ? [["auto", "In color"], ["monochrome", "Black only"]] : [["auto", "Black only"]], "auto"),
      h("div", { class: "field" }, h("label", { for: "pages" }, "Pages"), h("input", { id: "pages", placeholder: "All, or 1-3,7" })),
      pick("Paper", "media", paper, "")),
    h("div", { class: "go" },
      h("button", { type: "button", class: "act", id: "print", onclick: printFiles }, "Print"),
      p.language !== "system" && h("button", { type: "button", id: "save", onclick: saveFile }, "Download printer file"),
      h("span", { id: "go-note" })),
    h("section", { "aria-label": "Jobs" }, h("h3", {}, "Jobs"), h("div", { class: "fanfold" }, h("ol", { id: "jobs" }))),
    connect(p));
  drawSheet();
  jobsShown = "";
}

const title = (p, name) => (p.media_choices.find((m) => m[0] === name) || [0, name])[1];

function drawSheet() {
  if (!$("#sheet")) return;
  const one = files.length === 1;
  $("#sheet-title").textContent = !files.length ? "Drop a document here, or click to choose" : one ? files[0].name : files.length + " documents";
  $("#sheet-note").textContent = !files.length ? "PDF, photos and text work right away. Word, Excel and PowerPoint need LibreOffice on this computer." :
    one ? size(files[0].size) + ". Click to choose another." : files.map((f) => f.name).join(", ");
  $("#print").disabled = !files.length;
  if ($("#save")) $("#save").disabled = files.length !== 1;
}

function take(list) {
  files = [...list];
  if ($("#sheet")) { $("#sheet").classList.remove("fed", "over"); drawSheet(); $("#go-note").textContent = ""; }
}

function choices(name) {
  const q = new URLSearchParams({ name });
  for (const id of ["copies", "sides", "color", "pages", "media"]) if ($("#" + id).value.trim()) q.set(id, $("#" + id).value.trim());
  return q;
}

async function printFiles() {
  const p = current();
  const batch = files;
  const note = $("#go-note");
  $("#print").disabled = true;
  try {
    for (const f of batch) {
      note.textContent = "Sending " + f.name;
      await call("POST", "print/" + encodeURIComponent(p.id) + "?" + choices(f.name), f);
    }
    note.textContent = "";
    $("#sheet").classList.add("fed");
    await refresh();
    setTimeout(() => { files = []; $("#file").value = ""; $("#sheet").classList.remove("fed"); drawSheet(); }, 500);
  } catch (e) {
    note.textContent = "";
    say(e.message);
    $("#print").disabled = false;
  }
}

async function saveFile() {
  const p = current();
  $("#save").disabled = true;
  $("#go-note").textContent = "Translating";
  try {
    const got = await call("POST", "convert/" + encodeURIComponent(p.id) + "?" + choices(files[0].name), files[0]);
    const a = h("a", { href: URL.createObjectURL(got.blob), download: got.name });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
    say("Downloaded " + got.name + " in " + p.language_title + ". Send it to the printer as it is, from any computer.");
  } catch (e) { say(e.message); }
  $("#go-note").textContent = "";
  $("#save").disabled = files.length !== 1;
}

async function testPage() {
  try { await call("POST", "test/" + encodeURIComponent(current().id)); say("Test page sent."); refresh(); } catch (e) { say(e.message); }
}

// ------------------------------------------------------------ jobs

function wording(j) {
  const pages = j.pages === 1 ? "1 page" : j.pages + " pages";
  switch (j.state) {
    case "waiting": return "Waiting";
    case "receiving": return "Receiving the document";
    case "printing": return j.message || (j.pages ? "Printing page " + j.pages + (j.total ? " of " + j.total : "") : "Preparing");
    case "stopped": return j.message;
    case "done": return j.message || (j.pages ? "Done, " + pages + (j.copies > 1 ? ", " + j.copies + " copies" : "") : "Done");
    case "canceled": return "Canceled";
    default: return j.message || "Failed";
  }
}

function drawJobs() {
  const p = current();
  const jobs = p ? state.jobs.filter((j) => j.printer === p.id).slice(0, 12) : [];
  const key = JSON.stringify([p && p.id, jobs]);
  if (key === jobsShown || !$("#jobs")) return;
  jobsShown = key;
  const rows = jobs.map((j) => {
    const live = ["waiting", "receiving", "printing", "stopped"].includes(j.state);
    const at = new Date(j.created * 1000);
    return h("li", { class: known && !known.has(j.id) ? "new" : null },
      h("time", { datetime: at.toISOString() }, at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
      h("div", {}, h("b", {}, j.title), h("em", { class: j.state === "failed" || j.state === "stopped" ? "bad" : null }, wording(j))),
      live && h("button", { type: "button", class: "text", onclick: () => stopJob(j) }, "Cancel"));
  });
  while (rows.length < 4) rows.push(h("li", { class: "none" }, rows.length ? "\u00a0" : "Nothing printed yet. Jobs from this page and from other devices are listed here."));
  $("#jobs").replaceChildren(...rows);
  known = new Set([...(known || []), ...state.jobs.map((j) => j.id)]);
}

async function stopJob(j) {
  try { await call("POST", "jobs/" + j.id + "/cancel"); } catch (e) { say(e.message); }
  refresh();
}

// ------------------------------------------------------------ printing from other devices

const SYSTEMS = [["win32", "Windows"], ["darwin", "Mac"], ["ios", "iPhone and iPad"], ["android", "Android"], ["linux", "Linux"]];

const copyable = (text) => h("div", { class: "copy" }, h("code", {}, text),
  h("button", { type: "button", class: "text", onclick: async () => {
    try { await navigator.clipboard.writeText(text); say("Copied."); } catch { say("Select the text and copy it by hand."); }
  } }, "Copy"));

function steps(which, p) {
  const address = p.address;
  const m = /^(ipps?):\/\/([^/]+)\/(.*)$/.exec(address) || [];
  const find = "Choose " + p.name + " when it shows up.";
  return {
    win32: [["Open Settings, then Bluetooth & devices, then Printers & scanners."], ["Choose Add device. ", find],
      ["If it does not show up, open PowerShell and run this:", copyable('Add-Printer -IppURL "' + address + '"')]],
    darwin: [["Open System Settings, then Printers & Scanners."], ["Choose Add Printer, Scanner, or Fax. ", find],
      ["If it does not show up, open the IP tab. Enter ", h("code", {}, m[2] || ""), " as the address, choose AirPrint or IPP as the protocol, and enter ",
        h("code", {}, m[3] || ""), " as the queue."]],
    ios: [["Join the same Wi-Fi network as this computer."], ["Open a document or photo, tap Share, then Print."], ["Tap Printer. ", find]],
    android: [["Join the same Wi-Fi network as this computer."], ["Open a document, then choose Print from its menu. ", find],
      ["If it does not show up, search Settings for \u201cprinting\u201d and turn on Default Print Service."]],
    linux: [["Open a document and choose Print. On most desktops the printer is already listed."],
      ["If it is not, run this:", copyable("lpadmin -p " + p.id + " -E -v " + address + " -m everywhere")]],
  }[which];
}

function connect(p) {
  system = system || (SYSTEMS.some((s) => s[0] === state.platform) ? state.platform : "win32");
  const panel = h("ol", { class: "steps", id: "steps" });
  const tabs = h("div", { class: "tabs", role: "tablist", "aria-label": "Kind of device" });
  const show = (which) => {
    system = which;
    for (const b of tabs.children) { b.setAttribute("aria-selected", String(b.dataset.to === which)); b.tabIndex = b.dataset.to === which ? 0 : -1; }
    panel.replaceChildren(...steps(which, p).map((s) => h("li", {}, ...s)));
  };
  for (const [id, name] of SYSTEMS) {
    const b = h("button", { type: "button", role: "tab", "aria-controls": "steps", onclick: () => show(id) }, name);
    b.dataset.to = id;
    tabs.append(b);
  }
  tabs.addEventListener("keydown", (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    const at = SYSTEMS.findIndex((s) => s[0] === system);
    show(SYSTEMS[(at + step + SYSTEMS.length) % SYSTEMS.length][0]);
    $("[aria-selected=true]", tabs).focus();
  });
  show(system);
  return h("section", { class: "connect" }, h("h3", {}, "Print from your apps and other devices"),
    !state.shared && h("p", { class: "note" }, "Only this computer can print here right now. To let phones and other computers in, stop Printglot and start it with ",
      h("code", {}, "printglot serve --share"), "."),
    !p.shared && h("p", { class: "note" }, "This printer is hidden from other devices. Turn on sharing in its settings."),
    tabs, panel);
}

// ------------------------------------------------------------ dialogs

function dialog(...kids) {
  const d = $("#dialog");
  d.replaceChildren(...kids);
  if (!d.open) d.showModal();
  return d;
}
const shut = () => $("#dialog").close();
const wrong = (text) => { $("#wrong").textContent = text; };

async function languageChoices(first) {
  languages = languages || await call("GET", "languages");
  const groups = new Map();
  for (const l of languages) { if (l.id === "ppd") continue; if (!groups.has(l.group)) groups.set(l.group, []); groups.get(l.group).push(l); }
  return [first && h("option", { value: "" }, first), ...[...groups].map(([name, list]) =>
    h("optgroup", { label: name }, list.map((l) => h("option", { value: l.id }, l.title))))];
}

async function openAdd() {
  const list = h("ul", { class: "found" });
  dialog(h("h2", { id: "dialog-title" }, "Add a printer"),
    h("p", { id: "looking", role: "status" }, "Looking on USB, on this network and in this computer's own list."), list,
    h("h3", {}, "Not listed?"),
    h("form", { class: "row", onsubmit: (e) => { e.preventDefault(); lookUp(list); } },
      h("div", { class: "field" }, h("label", { for: "where" }, "The printer's name or address"),
        h("input", { id: "where", placeholder: "192.168.1.20 or usb://HP/LaserJet", autocomplete: "off", spellcheck: "false" })),
      h("button", {}, "Look there")),
    h("div", { class: "field" }, h("small", {}, "An address can also start with serial, parallel, bluetooth, ble, ftp, mail or pickup. The printer guide in Printglot's docs folder has an example of each.")),
    h("div", { class: "field" }, h("label", { for: "model" }, "Its brand and model, if it cannot say"),
      h("input", { id: "model", placeholder: "Epson LX-350", autocomplete: "off", spellcheck: "false", oninput: modelTyped }),
      h("small", { id: "model-says", role: "status" }, "Any printer: this says which language it speaks, or whose driver it needs.")),
    h("div", { class: "field" }, h("label", { for: "lang" }, "Its language"), h("select", { id: "lang" }),
      h("small", {}, "Leave this alone unless the first page comes out as garbage. The printer's manual names its language under \u201cemulation\u201d or \u201cprinter language\u201d.")),
    h("p", { class: "wrong", id: "wrong", role: "alert" }),
    h("div", { class: "end" }, h("button", { type: "button", onclick: shut }, "Close")));
  languageChoices("Work it out").then((o) => $("#lang").append(...o.filter(Boolean))).catch(() => {});
  try {
    const found = await call("GET", "discover");
    list.append(...found.map(candidate));
    $("#looking").textContent = found.length ? "These answered. Choose yours." :
      "Nothing answered. Check that the printer is on, and connected by USB or to the same network. You can also enter its address.";
  } catch (e) { $("#looking").textContent = e.message; }
}

let typing;
function modelTyped(e) {
  clearTimeout(typing);
  const name = e.target.value.trim(), says = $("#model-says");
  if (name.length < 3) { says.textContent = "Any printer: this says which language it speaks, or whose driver it needs."; return; }
  typing = setTimeout(async () => {
    try {
      const r = await call("GET", "find?name=" + encodeURIComponent(name));
      if ($("#model") && $("#model").value.trim() === name) says.textContent = r.text;
    } catch (err) { says.textContent = err.message; }
  }, 300);
}

function candidate(f) {
  return h("li", {}, h("div", {}, h("strong", {}, f.name),
    h("span", {}, f.installed_driver ? "Its format is private. Printglot will use the driver installed here: " + f.installed_driver + "." :
      f.driver_needed ? f.advice :
      [f.make_model && f.make_model !== f.name ? f.make_model + ". " : "", f.source, f.language_title ? ". Speaks " + f.language_title + "." : ". Its language is unknown; choose one below."].join(""))),
  h("button", { type: "button", disabled: f.driver_needed === true && !f.installed_driver, onclick: (e) => addIt(e.target, f.uri, f.name) }, "Add"));
}

async function lookUp(list) {
  const where = $("#where").value.trim();
  if (!where) { wrong("Enter the printer's address first."); return; }
  wrong("");
  if (where.includes("://")) { list.append(candidate({ name: where, uri: where, source: "Address you entered", language_title: "" })); return; }
  $("#looking").textContent = "Asking " + where + ".";
  try {
    const found = await call("GET", "probe?host=" + encodeURIComponent(where));
    list.append(...found.map(candidate));
    $("#looking").textContent = found.length ? where + " answered." : where + " did not answer on any printer port. Check the address and that the printer is on.";
  } catch (e) { $("#looking").textContent = ""; wrong(e.message); }
}

async function addIt(button, uri, name) {
  button.disabled = true;
  wrong("");
  const body = { uri, language: $("#lang").value || undefined, model: $("#model").value.trim() || undefined };
  if (name !== uri) body.name = name;
  try {
    const p = await call("POST", "printers", JSON.stringify(body));
    shut();
    location.hash = p.id;
    await refresh();
    say(p.name + " is ready. Print a test page to check it.");
  } catch (e) { wrong(e.message); button.disabled = false; }
}

const AUTO = [["", "Work it out"], ["true", "Yes"], ["false", "No"]];

async function openSettings(p) {
  let options;
  try { options = await languageChoices(null); } catch (e) { say(e.message); return; }
  const text = (label, id, value, extra = {}, small) => h("div", { class: "field" }, h("label", { for: id }, label),
    h("input", { id, value: value === null || value === undefined ? "" : String(value), ...extra }), small && h("small", {}, small));
  const tick = (label, id, on) => h("div", { class: "check" }, h("input", { type: "checkbox", id, checked: on }), h("label", { for: id }, label));
  const lang = h("select", { id: "s-language" }, options.filter(Boolean));
  if (p.language === "ppd") lang.append(h("option", { value: "ppd" }, p.language_title));
  lang.value = p.language;
  dialog(h("h2", { id: "dialog-title" }, "Settings for " + p.name),
    h("form", { onsubmit: (e) => { e.preventDefault(); save(p); } },
      h("div", { class: "form" },
        text("Name", "s-name", p.name, { required: true, maxlength: "60" }), text("Location", "s-location", p.location, { maxlength: "100" }),
        h("div", { class: "wide" }, text("Address", "s-uri", p.uri, { required: true, spellcheck: "false" })),
        h("div", { class: "field" }, h("label", { for: "s-language" }, "Language"), lang),
        pick("Paper", "s-media", [["", "Usual"], ...p.media_choices], p.media || ""),
        pick("Prints on both sides", "s-duplex", AUTO, p.duplex === null ? "" : String(p.duplex)),
        pick("Prints in color", "s-color", AUTO, p.color === null ? "" : String(p.color)),
        text("Dots per inch", "s-dpi", Array.isArray(p.dpi) ? p.dpi[0] : p.dpi, { type: "number", min: "60", max: "2400" }, "Leave blank for the usual value."),
        ...Object.entries(p.option_help).filter(([k]) => !OWNER_ONLY.includes(k)).map(([k, help]) => text(k === "pjl" ? "PJL" : k[0].toUpperCase() + k.slice(1).replaceAll("_", " "), "o-" + k, p.options[k], {}, help))),
      tick("Other devices can print to it", "s-shared", p.shared), tick("Takes new jobs", "s-accepting", p.accepting),
      h("p", { class: "wrong", id: "wrong", role: "alert" }),
      h("div", { class: "end" }, h("button", { class: "act" }, "Save settings"), h("button", { type: "button", onclick: shut }, "Close"),
        h("button", { type: "button", class: "stop", onclick: () => askRemove(p) }, "Remove printer"))));
}

async function save(p) {
  const v = (id) => $("#" + id).value.trim();
  const tri = (id) => ({ true: true, false: false })[v(id)] ?? null;
  const options = { ...p.options };
  for (const k of Object.keys(p.option_help)) if (!OWNER_ONLY.includes(k)) { if (v("o-" + k)) options[k] = v("o-" + k); else delete options[k]; }
  const next = { name: v("s-name"), location: v("s-location"), uri: v("s-uri"), language: v("s-language"), media: v("s-media") || null,
    duplex: tri("s-duplex"), color: tri("s-color"), dpi: v("s-dpi") ? Number(v("s-dpi")) : null, options,
    shared: $("#s-shared").checked, accepting: $("#s-accepting").checked };
  const changed = Object.fromEntries(Object.entries(next).filter(([k, x]) => JSON.stringify(x) !== JSON.stringify(p[k])));
  try {
    if (Object.keys(changed).length) await call("PUT", "printers/" + encodeURIComponent(p.id), JSON.stringify(changed));
    shut();
    await refresh();
    say("Settings saved.");
  } catch (e) { wrong(e.message); }
}

function askRemove(p) {
  dialog(h("h2", { id: "dialog-title" }, "Remove " + p.name + "?"),
    h("p", {}, "Its waiting jobs are canceled, and devices that use it can no longer print to it. The printer itself is not changed, so you can add it again."),
    h("div", { class: "end" },
      h("button", { type: "button", class: "stop", onclick: async () => {
        try { await call("DELETE", "printers/" + encodeURIComponent(p.id)); shut(); location.hash = ""; await refresh(); say(p.name + " removed."); } catch (e) { shut(); say(e.message); }
      } }, "Remove printer"),
      h("button", { type: "button", onclick: shut }, "Keep it")));
}

// ------------------------------------------------------------ keeping up to date

let timer;
async function refresh() {
  clearTimeout(timer);
  try {
    state = await call("GET", "state");
    $("#offline").hidden = true;
    draw();
  } catch (e) {
    $("#offline").textContent = e.message;
    $("#offline").hidden = false;
  }
  const busy = state && state.jobs.some((j) => ["waiting", "receiving", "printing", "stopped"].includes(j.state));
  if (!document.hidden) timer = setTimeout(refresh, busy ? 800 : 3000);
}

function draw() {
  const p = current();
  drawList();
  const fixed = p && { ...p, state: 0, message: 0, waiting: 0 };
  const key = JSON.stringify([fixed, state.shared]);
  if (key !== shown) { shown = key; drawMain(); }
  if (p) {
    $("#mood").textContent = p.state === "stopped" ? p.message : mood(p) + ".";
    $("#mood").className = p.state === "stopped" ? "bad" : "";
    document.title = p.name + ", Printglot";
  }
  drawJobs();
}

window.addEventListener("hashchange", () => { if (state) { draw(); $("#main").focus({ preventScroll: true }); } });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
$("#open-add").addEventListener("click", openAdd);

// A document can be dropped anywhere on the page.
window.addEventListener("dragover", (e) => { e.preventDefault(); if ($("#sheet")) $("#sheet").classList.add("over"); });
window.addEventListener("dragleave", (e) => { if (!e.relatedTarget && $("#sheet")) $("#sheet").classList.remove("over"); });
window.addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer.files.length) take(e.dataTransfer.files); });

refresh();
