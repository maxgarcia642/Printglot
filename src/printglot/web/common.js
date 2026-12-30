"use strict";

// What the control page (app.js) and the page for phones (print.js) share.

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

/** Put these in place of what an element holds. (replaceChildren does the same, but older phones lack it.) */
function fill(e, ...kids) {
  e.textContent = "";
  e.append(...kids.flat().filter((x) => x !== null && x !== undefined && x !== false));
}

let unreachable = "Printglot is not running on this computer. Start it with: printglot serve";

/** An error with the status that came with it. */
function failure(text, status) {
  const e = new Error(text);
  e.status = status;
  return e;
}

async function call(method, path, body) {
  let r;
  try {
    r = await fetch("/api/" + path, {
      // Only a page of ours can add the header, so no other web page can speak to the service.
      method, body, cache: "no-store", headers: { "X-Printglot": "1" },
    });
  } catch {
    throw failure(unreachable, 0);
  }
  if ((r.headers.get("Content-Type") || "").startsWith("application/json")) {
    const data = await r.json();
    if (!r.ok) throw failure(data.error || "Printglot could not do that.", r.status);
    return data;
  }
  if (!r.ok) throw failure("Printglot could not do that.", r.status);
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
const pick = (label, id, choices, value) => h("div", { class: "field" }, h("label", { for: id }, label),
  h("select", { id }, choices.map(([v, t]) => h("option", { value: v, selected: v === value }, t))));

const SIDES = [["one-sided", "One side"], ["two-sided-long-edge", "Both, like a book"], ["two-sided-short-edge", "Both, like a notepad"]];

/** How a job is doing, in words. */
function wording(j) {
  const pages = j.pages === 1 ? "1 page" : j.pages + " pages";
  switch (j.state) {
    case "waiting": return "Waiting";
    case "receiving": return "Receiving the document";
    case "printing": return j.message || (j.pages ? "Printing page " + j.pages + (j.total ? " of " + j.total : "") : "Preparing");
    case "stopped": return j.message || "Waiting for the printer";
    case "done": return j.message || (j.pages ? "Done, " + pages + (j.copies > 1 ? ", " + j.copies + " copies" : "") : "Done");
    case "canceled": return "Canceled";
    default: return j.message || "Failed";
  }
}

const live = (j) => ["waiting", "receiving", "printing", "stopped"].includes(j.state);
