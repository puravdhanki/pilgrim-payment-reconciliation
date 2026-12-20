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

on("click", "a[href]", (a, e) => {
  const same = a.origin === location.origin && a.pathname + a.search === location.pathname + location.search;
  if (a.origin === location.origin && !same && !a.hasAttribute("download") && !a.target
      && !e.ctrlKey && !e.metaKey && !e.shiftKey) page.classList.add("loading");
});
on("submit", "form:not([data-upload],[data-sync],[data-reset],[data-send],dialog *)", () => page.classList.add("loading"));
addEventListener("pageshow", () => page.classList.remove("loading", "menu-open"));

on("change", "[data-autosubmit]", el => el.form.requestSubmit());

function toast(text) {
  const box = $("[data-toast]");
  box.textContent = text; box.classList.add("on");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => box.classList.remove("on"), 4000);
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
  $("[data-note-help]").textContent = resolve ? "Required. For example: refunded by UPI on 3 Dec, reference 4471." : "";
  $("[data-save]").textContent = resolve ? "Mark resolved" : "Reopen";
  showError(""); decide.querySelector("form").reset();
  decide.showModal(); $("#note").focus();
});
function showError(text) {
  $("#note-error").textContent = text;
  text ? $("#note").setAttribute("aria-invalid", "true") : $("#note").removeAttribute("aria-invalid");
}
on("input", "#note", () => showError(""));
decide?.addEventListener("submit", async e => {
  e.preventDefault();
  const note = $("#note").value.trim(), save = $("[data-save]"), resolve = deciding.status === "resolved";
  if (resolve && note.length < 5) {  // the server checks this too
    showError(note ? "Write a little more, so the next person understands it." : "Write what you did before you resolve this problem.");
    $("#note").focus();
    return;
  }
  save.disabled = true;
  try {
    await call(`/api/exceptions/${deciding.id}`, {
      method: "PATCH", headers: {"Content-Type": "application/json"}, body: JSON.stringify({status: deciding.status, note}),
    });
    decide.close();
    await refresh();
    toast(resolve ? "Problem resolved" : "Problem reopened");
  } catch (err) { showError(err.message); }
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
    const names = [...fileInput.files].map(f => f.name);
    $("[data-chosen]").textContent = names.length ? `${names.length} chosen: ${names.join(", ")}` : "";
  };
  fileInput.addEventListener("change", chosen);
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
