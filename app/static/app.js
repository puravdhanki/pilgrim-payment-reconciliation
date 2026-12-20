// Small page behaviours. All text from the server is set with textContent, never as HTML.
const $ = (s, root = document) => root.querySelector(s);

async function call(url, options) {
  const r = await fetch(url, options);
  if (r.status === 401) { location.href = "/login"; throw new Error("Log in again."); }
  if (r.status === 413) throw new Error("These files are over 4.5 MB together. Upload them in smaller groups.");
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Something went wrong. Try again.");
  return body;
}

// Run a handler for clicks, typing and so on inside matching elements, even after the page content is replaced.
const on = (type, selector, run) => document.addEventListener(type, e => {
  const found = e.target.closest?.(selector);
  if (found) run(found, e);
});

// ---- menu, and the thin line that shows a page is loading ----
const page = document.documentElement;
function menu(open) {
  page.classList.toggle("menu-open", open);
  $("[data-menu]").setAttribute("aria-expanded", open);
  (open ? $(".side nav a") : $("[data-menu]")).focus();
}
on("click", "[data-menu]", () => menu(true));
on("click", "[data-close-menu]", () => menu(false));
addEventListener("keydown", e => { if (e.key === "Escape" && page.classList.contains("menu-open")) menu(false); });

// ---- an order opens beside the page you are on. Ctrl-click still opens its own page ----
const panel = $("[data-panel]");
async function openOrder(href) {
  const body = $("[data-panel-body]"), wait = document.createElement("p");
  $("[data-panel-link]").href = href;
  wait.className = "muted"; wait.textContent = "Loading the order…";
  body.replaceChildren(wait);
  if (!panel.open) panel.showModal();
  openOrder.latest = href;
  try {
    const r = await fetch(href), next = new DOMParser().parseFromString(await r.text(), "text/html");
    if (openOrder.latest !== href) return;
    const trail = next.querySelector("[data-trail]");
    trail ? body.replaceChildren(trail) : location.assign(href);
  } catch { wait.textContent = "Could not load the order. Check your connection and try again."; }
}
on("click", "[data-order]", (a, e) => {
  if (!panel || e.ctrlKey || e.metaKey || e.shiftKey) return;
  e.preventDefault();
  if (palette.open) palette.close();
  openOrder(a.href);
});

on("click", "a[href]", (a, e) => {
  if (e.defaultPrevented) return;
  const same = a.origin === location.origin && a.pathname + a.search === location.pathname + location.search;
  if (a.origin === location.origin && !same && !a.hasAttribute("download") && !a.target
      && !e.ctrlKey && !e.metaKey && !e.shiftKey) page.classList.add("loading");
});
on("submit", "form:not([data-upload],[data-sync],[data-reset],[data-send],dialog *)", () => page.classList.add("loading"));
addEventListener("pageshow", () => page.classList.remove("loading", "menu-open"));

on("change", "[data-autosubmit]", el => el.form.requestSubmit());

function toast(text, undo) {
  const box = $("[data-toast]");
  box.textContent = text;
  if (undo) {
    const button = document.createElement("button");
    button.textContent = "Undo";
    button.addEventListener("click", () => { box.classList.remove("on"); undo(); });
    box.append(button);
  }
  box.classList.add("on");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => box.classList.remove("on"), undo ? 8000 : 4000);
}

// Fetch this page again and swap in what changed, keeping the scroll position and the search text.
async function refresh() {
  const r = await fetch(location.href);
  const next = new DOMParser().parseFromString(await r.text(), "text/html");
  const typed = $("[data-search]")?.value;
  const swap = () => {
    $("main").replaceWith(next.querySelector("main"));
    $(".side nav").replaceWith(next.querySelector(".side nav"));
    if (typed) { $("[data-search]").value = typed; filterList(typed); }
  };
  document.startViewTransition ? await document.startViewTransition(swap).updateCallbackDone : swap();
}

// ---- problems ----
function filterList(text) {
  const q = text.trim().toLowerCase(), issues = [...document.querySelectorAll(".issue")];
  issues.forEach(i => { i.hidden = !i.dataset.text.toLowerCase().includes(q); });
  document.querySelectorAll(".group").forEach(g => { g.hidden = !g.querySelector(".issue:not([hidden])"); });
  $("[data-none]").hidden = !q || !issues.length || issues.some(i => !i.hidden);
}
on("input", "[data-search]", el => filterList(el.value));
on("keydown", "[data-search]", (_, e) => { if (e.key === "Enter") e.preventDefault(); });

const decide = $("[data-decide]");
let deciding;
on("click", "[data-resolve]", button => {
  const issue = button.closest(".issue"), resolve = button.dataset.resolve === "resolved";
  deciding = {id: issue.dataset.id, status: button.dataset.resolve, button};
  $("#decide-title").textContent = resolve ? "Resolve this problem" : "Reopen this problem";
  $("[data-about]").textContent = $("[data-label]", issue).textContent;
  $("[data-worth]").textContent = $("[data-amount]", issue).textContent;
  $("[data-next]").hidden = !resolve;
  $("[data-next] span").textContent = $("[data-action]", issue).textContent;
  $("[data-note-label]").textContent = resolve ? "What did you do?" : "Why are you reopening it? (optional)";
  $("[data-note-help]").textContent = resolve ? "Required. Pick a start, then add the reference or the reason." : "";
  $("[data-starts]").replaceChildren(...(resolve ? [`${issue.dataset.done || "Done"}. Reference: `, "Already corrected. Reference: ", "Not a real problem, because: "] : []).map(text => {
    const b = document.createElement("button");
    b.type = "button"; b.textContent = text.split(/[.,]/)[0]; b.dataset.start = text;
    return b;
  }));
  $("[data-save]").textContent = resolve ? "Mark resolved" : "Reopen";
  showError(""); decide.querySelector("form").reset();
  decide.showModal(); $("#note").focus();
});
function showError(text) {
  $("#note-error").textContent = text;
  text ? $("#note").setAttribute("aria-invalid", "true") : $("#note").removeAttribute("aria-invalid");
}
on("input", "#note", () => showError(""));
on("click", "[data-start]", b => {
  const note = $("#note");
  note.value = b.dataset.start; note.focus(); note.setSelectionRange(note.value.length, note.value.length);
  showError("");
});
const setStatus = (id, status, note) => call(`/api/exceptions/${id}`, {
  method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify({status, note}),
});
decide?.addEventListener("submit", async e => {
  e.preventDefault();
  const note = $("#note").value.trim(), save = $("[data-save]"), resolve = deciding.status === "resolved";
  if (resolve && !note) {  // the server checks this too, and whether the note says enough
    showError("Write what you did before you resolve this problem.");
    $("#note").focus();
    return;
  }
  save.disabled = true;
  try {
    const {id} = deciding;
    await setStatus(id, deciding.status, note);
    decide.close();
    await refresh();
    resolve ? toast("Problem resolved", async () => {
      try { await setStatus(id, "open", ""); await refresh(); toast("Problem reopened"); } catch (err) { toast(err.message); }
    }) : toast("Problem reopened");
  } catch (err) { showError(err.message); $("#note").focus(); }
  save.disabled = false;
});

// ---- dialogs: the close button, and a click outside ----
on("click", "[data-close]", el => el.closest("dialog").close());
document.querySelectorAll("dialog").forEach(d => {
  let outside = false;  // ignore a drag that starts on the text and ends outside
  d.addEventListener("pointerdown", e => { outside = e.target === d; });
  d.addEventListener("click", e => { if (outside && e.target === d) d.close(); });
});

// ---- quick find, from any page ----
const palette = $("[data-palette]"), hits = $("[data-hits]");
function openPalette() {
  if (!palette || document.querySelector("dialog[open]")) return;
  page.classList.remove("menu-open");
  palette.showModal(); $("input", palette).select();
}
on("click", "[data-find]", openPalette);
addEventListener("keydown", e => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && palette) { e.preventDefault(); openPalette(); }
});
let asked = 0, waiting;
palette?.addEventListener("input", e => {
  const q = e.target.value.trim(), turn = ++asked;
  clearTimeout(waiting);
  if (q.length < 3) { hits.replaceChildren(); return; }
  waiting = setTimeout(async () => {
    const line = text => { const p = document.createElement("p"); p.textContent = text; return p; };
    try {
      const {count, orders} = await call(`/api/orders?q=${encodeURIComponent(q)}`);
      if (turn !== asked) return;  // a newer search has started
      hits.replaceChildren(...orders.slice(0, 6).map(o => {
        const a = document.createElement("a"), id = document.createElement("b"), about = document.createElement("span"), total = document.createElement("strong");
        a.dataset.order = "";
        a.href = `/orders?q=${encodeURIComponent(o.order_id)}&by=order&month=${o.month}`;
        id.textContent = o.order_id; total.textContent = "₹" + Number(o.total).toLocaleString("en-IN", {minimumFractionDigits: 2});
        about.textContent = o.problems.length ? o.problems[0].label : o.email;
        a.append(id, about, total);
        return a;
      }), line(count > 6 ? `Press Enter to see all ${count.toLocaleString("en-IN")} orders` : count ? "" : "No order matches. Part of an ID, email or amount is enough."));
      if (!hits.lastChild.textContent) hits.lastChild.remove();
    } catch (err) { if (turn === asked) hits.replaceChildren(line(err.message)); }
  }, 220);
});
palette?.addEventListener("keydown", e => {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  const stops = [$("input", palette), ...hits.querySelectorAll("a")], at = stops.indexOf(document.activeElement);
  if (at < 0) return;
  e.preventDefault();
  stops[(at + (e.key === "ArrowDown" ? 1 : stops.length - 1)) % stops.length].focus();
});

// ---- order search: show an example for the chosen way ----
on("change", "[data-finder] [name=by]", el => {
  const box = $("[data-finder] [name=q]");
  box.placeholder = el.dataset.example; box.focus();
});

// ---- uploads ----
// Show the new file list and recent uploads, and leave the upload results on the page.
async function refreshLoaded() {
  const r = await fetch(location.href), next = new DOMParser().parseFromString(await r.text(), "text/html");
  const parts = "[data-fresh]", fresh = next.querySelectorAll(parts);
  document.querySelectorAll(parts).forEach((old, i) => { if (fresh[i]) old.replaceWith(fresh[i]); });
}
$("[data-upload]")?.addEventListener("submit", async e => {
  e.preventDefault();
  const form = e.target, out = $("[data-results]"), button = $("button", form);
  const line = (text, cls) => { const p = document.createElement("p"); p.textContent = text; p.className = cls || ""; out.append(p); return p; };
  out.replaceChildren(); button.disabled = true;
  line("Uploading and checking the files…");
  try {
    const body = await call("/api/uploads", {method: "POST", body: new FormData(form)});
    out.replaceChildren();
    for (const f of body.files) {
      f.ok ? line(`${f.file}: ${f.inserted} new, ${f.updated} changed, ${f.unchanged} same`, "good")
           : line(`${f.file} was not loaded. ${f.error}`, "error");
    }
    if (body.months.length) {
      const a = document.createElement("a");
      a.href = "/overview"; a.className = "button primary"; a.textContent = "See the result";
      line("").append(a);
    } else line("Upload the store orders file to see a result.");
    refreshLoaded().catch(() => {});  // the upload itself worked, so a failed refresh is not an error
  } catch (err) { out.replaceChildren(); line(err.message, "error"); }
  button.disabled = false;
});

$("[data-sync]")?.addEventListener("submit", async e => {
  e.preventDefault();
  const out = $("[data-sync-result]"), button = $("button", e.target);
  button.disabled = true; out.textContent = "Fetching payments…";
  try {
    const {changed} = await call(`/api/sync/razorpay?month=${e.target.month.value}`, {method: "POST"});
    out.textContent = changed ? `${changed} payments added or updated.` : "Nothing new from Razorpay for that month.";
  } catch (err) { out.textContent = err.message; }
  button.disabled = false;
});

// Accept files dropped anywhere on the page; otherwise the browser would open the file instead.
const fileInput = $("[data-upload] input[type=file]");
if (fileInput) {
  const chosen = () => {
    const files = [...fileInput.files];
    $("[data-chosen]").replaceChildren(...files.map(f => {
      const item = document.createElement("li");
      item.textContent = `${f.name}, ${Math.max(1, Math.round(f.size / 1024)).toLocaleString("en-IN")} KB`;
      return item;
    }));
    const button = $("[data-upload] button");
    button.disabled = !files.length;
    button.textContent = files.length ? `Upload ${files.length} ${files.length === 1 ? "file" : "files"} and reconcile` : "Upload and reconcile";
  };
  fileInput.addEventListener("change", chosen);
  chosen();  // the browser may keep the files after going back
  addEventListener("dragover", e => { e.preventDefault(); page.classList.add("dragging"); });
  addEventListener("dragleave", e => { if (!e.relatedTarget) page.classList.remove("dragging"); });
  addEventListener("drop", e => {
    e.preventDefault(); page.classList.remove("dragging");
    if (e.dataTransfer.files.length) { fileInput.files = e.dataTransfer.files; chosen(); }
  });
}

$("[data-reset]")?.addEventListener("submit", async e => {
  e.preventDefault();
  const out = $("[data-reset-result]");
  try {
    await call("/api/reset", {method: "POST", headers: {"Content-Type": "application/json"},
                              body: JSON.stringify({confirm: e.target.confirm.value})});
    location.reload();
  } catch (err) { out.textContent = err.message; }
});

$("[data-show-password]")?.addEventListener("click", e => {
  const field = $("#password"), show = field.type === "password";
  field.type = show ? "text" : "password";
  e.target.textContent = show ? "Hide" : "Show";
  field.focus();
});

// Settings forms: send the fields as JSON, then show the saved page.
document.querySelectorAll("[data-send]").forEach(form => form.addEventListener("submit", async e => {
  e.preventDefault();
  const message = $("[data-message]"), button = $("button", form);
  const body = Object.fromEntries([...new FormData(form)].map(([name, value]) =>
    [name, form.elements[name].type === "number" ? Number(value) : name === "active" ? value === "true" : value]));
  button.disabled = true;
  try {
    await call(form.dataset.url, {method: form.dataset.send, headers: {"Content-Type": "application/json"},
                                  body: JSON.stringify(body)});
    location.reload();
  } catch (err) {
    message.textContent = err.message; message.hidden = false; button.disabled = false;
    message.scrollIntoView({block: "center"});
  }
}));
