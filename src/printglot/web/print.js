"use strict";

// The page that phones, tablets and other computers print from. It knows the printers that are shared
// and the jobs that were sent from here, and nothing else.

unreachable = "The computer that prints does not answer. Check that it is on, and that this device is on the same network.";

const PICTURES = ["image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp", "image/tiff"];
const OFFICE = [".docx", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".doc", ".xls", ".ppt", ".rtf"];
const LARGEST = 16e6;             // dots in a redrawn photo; some phones cannot draw more

let printers = null;              // the last answer from the service
let office = false;
let files = [];                   // documents waiting to be printed
let jobs = [];                    // sent from here, newest first
let shape = "";                   // what the form was drawn from
let sending = false;
let timer;

const chosen = () => {
  const id = decodeURIComponent(location.hash.slice(1));
  return (printers || []).find((p) => p.id === id) || (printers || [])[0] || null;
};
const isPicture = (f) => /^image\//.test(f.type) || /\.(jpe?g|png|webp|gif|bmp|tiff?|heic|heif|avif)$/i.test(f.name);
/** Can Printglot read this picture as it is? Browsers do not always know the kind of a file, so its name counts too. */
const isPlain = (f) => PICTURES.includes(f.type) || (!/^image\//.test(f.type) && /\.(jpe?g|png|webp|gif|bmp|tiff?)$/i.test(f.name));

// ------------------------------------------------------------ jobs survive a reload of the page

function remember() {
  try { sessionStorage.setItem("jobs", JSON.stringify(jobs.slice(0, 30))); } catch { /* the browser keeps nothing */ }
}

function recall() {
  try { return JSON.parse(sessionStorage.getItem("jobs")) || []; } catch { return []; }
}

// ------------------------------------------------------------ the form

const mood = (p) => !p.accepting ? "Not taking jobs" : p.state === "stopped" ? "Not answering" :
  p.waiting > 1 ? p.waiting + " jobs in line" : p.waiting ? "Printing" : "Ready";

function describe(p) {
  return [h("strong", {}, p.name), h("span", { class: "mood" + (p.state === "stopped" || !p.accepting ? " bad" : ""), id: "mood-" + p.id }, mood(p)),
    p.location && h("span", {}, p.location)];
}

function drawForm() {
  const p = chosen();
  const now = JSON.stringify([p, printers.map((q) => [q.id, q.name, q.location]), office], (k, v) => ["state", "waiting", "accepting"].includes(k) ? undefined : v);
  if (now === shape) {
    for (const q of printers) {
      const e = $("#mood-" + q.id);
      e.textContent = mood(q);
      e.classList.toggle("bad", q.state === "stopped" || !q.accepting);
    }
    return;
  }
  shape = now;
  if (!p) {
    fill($("#form"), h("p", { class: "note" }, "No printer is shared yet. Printers are shared on the computer that runs Printglot."));
    return;
  }
  const kept = $("#copies") ? $("#copies").value : "1";
  const papers = [...p.media].sort((a, b) => (b[0] === p.media_default) - (a[0] === p.media_default));
  fill($("#form"),
    printers.length > 1 ? h("fieldset", { class: "which" }, h("legend", {}, "Printer"), printers.map((q) =>
      h("label", {}, h("input", { type: "radio", name: "printer", value: q.id, checked: q === p, onchange: () => { location.hash = q.id; } }),
        h("span", {}, describe(q))))) : h("div", { class: "which" }, h("div", {}, describe(p))),
    h("label", { class: "sheet" },
      h("input", { type: "file", class: "sr", id: "file", multiple: true, onchange: take,
        accept: ["application/pdf", ...PICTURES, "text/plain", ...(office ? OFFICE : [])].join(",") }),
      h("b", {}, "Choose photos or documents"), h("span", {}, office ? "Photos, PDF, text and office documents" : "Photos, PDF and text")),
    h("ul", { class: "picked", id: "picked" }),
    h("div", { class: "ticket" },
      h("div", { class: "field" }, h("label", { for: "copies" }, "Copies"), h("div", { class: "count" },
        h("button", { type: "button", "aria-label": "One copy less", onclick: () => count(-1) }, "\u2212"),
        h("input", { id: "copies", type: "number", min: "1", max: "999", value: kept, inputmode: "numeric" }),
        h("button", { type: "button", "aria-label": "One copy more", onclick: () => count(1) }, "+"))),
      p.color && pick("Color", "color", [["auto", "In color"], ["monochrome", "Black only"]], "auto"),
      p.duplex && pick("Sides", "sides", SIDES, "one-sided"),
      papers.length > 1 && pick("Paper", "media", papers, p.media_default),
      h("div", { class: "field", id: "for-pictures" }, h("label", { for: "scaling" }, "Pictures"),
        h("select", { id: "scaling" }, h("option", { value: "auto" }, "Show all of it"), h("option", { value: "fill" }, "Fill the paper"))),
      h("div", { class: "field", id: "for-pages" }, h("label", { for: "pages" }, "Pages"),
        h("input", { id: "pages", placeholder: "All, or 1-3,7", autocomplete: "off" }))),
    h("div", { class: "go" }, h("button", { type: "button", class: "act", id: "print", onclick: printAll }, "Print"),
      h("span", { id: "go-note", role: "status" })),
    h("section", { id: "sent" }, h("h2", {}, "Sent from here"), h("div", { class: "fanfold" }, h("ol", { id: "jobs" }))));
  drawFiles();
  drawJobs();
}

function count(by) {
  const e = $("#copies");
  e.value = Math.max(1, Math.min(999, (Number.parseInt(e.value, 10) || 1) + by));
}

function drawFiles() {
  fill($("#picked"), files.map((f) => {
    // A photo is shown, unless this browser cannot open its kind.
    const kind = () => h("i", { "aria-hidden": "true" }, (/\.(\w{1,4})$/.exec(f.name) || [0, "file"])[1].toUpperCase());
    const face = f.view ? h("img", { src: f.view, alt: "", width: 48, height: 48, onerror: (e) => e.target.replaceWith(kind()) }) : kind();
    return h("li", {}, face, h("div", {}, h("b", {}, f.name), h("span", {}, size(f.file.size))),
      h("button", { type: "button", class: "text", disabled: sending, "aria-label": "Remove " + f.name, onclick: () => drop(f) }, "Remove"));
  }));
  $("#for-pictures").hidden = !files.some((f) => isPicture(f.file));
  $("#for-pages").hidden = files.filter((f) => !isPicture(f.file)).length !== 1;      // page numbers only fit one document
  const b = $("#print");
  b.disabled = sending || !files.length;
  b.textContent = files.length > 1 ? "Print " + files.length + " files" : "Print";
}

function take(e) {
  for (const file of e.target.files) files.push({ file, name: file.name, view: isPicture(file) ? URL.createObjectURL(file) : null });
  e.target.value = "";            // so that the same file can be chosen again
  drawFiles();
}

function drop(f) {
  files = files.filter((x) => x !== f);
  if (f.view) URL.revokeObjectURL(f.view);
  if ($("#picked")) drawFiles();
}

// ------------------------------------------------------------ sending

/** Phones keep photos in kinds that few programs can read (HEIC, AVIF). If this browser can show one, it is sent as a JPEG. */
async function readable(f) {
  if (!isPicture(f.file) || isPlain(f.file)) return f.file;
  const img = new Image();
  try {
    await new Promise((ok, no) => { img.onload = ok; img.onerror = no; img.src = f.view; });
  } catch {
    throw failure("This browser cannot open " + f.name + ". Save it as a JPEG or PNG first.");
  }
  const less = Math.min(1, Math.sqrt(LARGEST / (img.naturalWidth * img.naturalHeight)));
  const c = h("canvas", { width: Math.round(img.naturalWidth * less), height: Math.round(img.naturalHeight * less) });
  c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
  const out = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.93));
  if (!out) throw failure("This browser could not convert " + f.name + ".");
  return out;
}

/** Like call(), but it says how far along the upload is. */
function send(path, body, progress) {
  return new Promise((ok, no) => {
    const r = new XMLHttpRequest();
    r.open("POST", "/api/" + path);
    r.setRequestHeader("X-Printglot", "1");
    r.upload.onprogress = (e) => { if (e.lengthComputable) progress(Math.floor(100 * e.loaded / e.total)); };
    r.onerror = () => no(failure(unreachable, 0));
    r.onload = () => {
      let data = {};
      try { data = JSON.parse(r.responseText); } catch { /* said below */ }
      if (r.status === 200) ok(data); else no(failure(data.error || "This could not be printed.", r.status));
    };
    r.send(body);
  });
}

async function printAll() {
  const p = chosen();
  const note = $("#go-note");
  const q = new URLSearchParams();
  for (const id of ["copies", "sides", "color", "media"]) if ($("#" + id) && $("#" + id).value.trim()) q.set(id, $("#" + id).value.trim());
  const scaling = $("#scaling").value, pages = $("#for-pages").hidden ? "" : $("#pages").value.trim();
  sending = true;
  drawFiles();
  try {
    for (const f of [...files]) {
      const mine = new URLSearchParams(q);
      mine.set("name", f.name);
      if (isPicture(f.file)) mine.set("scaling", scaling); else if (pages) mine.set("pages", pages);
      note.textContent = "Sending " + f.name;
      const body = await readable(f);
      jobs.unshift(await send("guest/print/" + encodeURIComponent(p.id) + "?" + mine, body, (part) => { note.textContent = "Sending " + f.name + ", " + part + "%"; }));
      remember();
      drop(f);
      drawJobs();
    }
  } catch (e) {
    say(e.message);
  }
  sending = false;
  note.textContent = "";
  drawFiles();
  await look();
}

// ------------------------------------------------------------ what became of it

function drawJobs() {
  if (!$("#jobs")) return;
  $("#sent").hidden = !jobs.length;
  fill($("#jobs"), jobs.slice(0, 12).map((j) => {
    const at = new Date(j.created * 1000);
    return h("li", {}, h("time", { datetime: at.toISOString() }, at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })),
      h("div", {}, h("b", {}, j.title), h("em", { class: j.state === "failed" || j.state === "stopped" ? "bad" : null }, wording(j))),
      live(j) && h("button", { type: "button", class: "text", "aria-label": "Cancel " + j.title, onclick: () => stop(j) }, "Cancel"));
  }));
}

async function stop(j) {
  try { Object.assign(j, await call("POST", "guest/jobs/" + j.key + "/cancel")); } catch (e) { say(e.message); }
  drawJobs();
  await look();
}

/** Ask for news: often while something is printing, now and then while the page is only open. */
async function look() {
  clearTimeout(timer);
  try {
    const got = await call("GET", "guest/printers");
    printers = got.printers;
    office = got.office;
    drawForm();
    let news = false;
    for (const j of jobs.filter(live)) {
      const before = JSON.stringify(j);
      try {
        Object.assign(j, await call("GET", "guest/jobs/" + j.key));
      } catch (e) {
        if (e.status !== 404) throw e;
        Object.assign(j, { state: "failed", message: "The computer no longer knows about this job." });
      }
      news = news || JSON.stringify(j) !== before;
    }
    if (news) { remember(); drawJobs(); }
    $("#offline").hidden = true;
  } catch (e) {
    $("#offline").textContent = e.message;
    $("#offline").hidden = false;
  }
  clearTimeout(timer);
  if (!document.hidden) timer = setTimeout(look, jobs.some(live) ? 1000 : 6000);
}

// ------------------------------------------------------------ the other way: from any app

function apps() {
  const iphone = /iPhone|iPad|iPod/.test(navigator.userAgent) || (/Mac/.test(navigator.platform) && navigator.maxTouchPoints > 1);
  const steps = iphone ? ["Open a photo or document, tap Share, then Print.", "Tap Printer and choose one of the printers below."] :
    /Android/.test(navigator.userAgent) ? ["Open a photo or document and choose Print from its menu, or Share and then Print.",
      "Choose one of the printers below. If none shows up, search Settings for \u201cprinting\u201d and turn on Default Print Service."] : null;
  if (!steps) return;
  fill($("#steps"), steps.map((s) => h("li", {}, s)));
  $("#steps").hidden = false;
}

jobs = recall();
$("#apps").open = false;
apps();
addEventListener("hashchange", () => { if (printers) drawForm(); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) void look(); });
void look();
