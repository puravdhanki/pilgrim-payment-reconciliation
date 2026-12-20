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

document.querySelectorAll("[data-autosubmit]").forEach(el =>
  el.addEventListener("change", () => el.form.submit()));

$("[data-search]")?.addEventListener("input", e => {
  const q = e.target.value.trim().toLowerCase();
  let none = true;
  document.querySelectorAll(".issue").forEach(i => {
    i.hidden = !i.dataset.text.toLowerCase().includes(q);
    none &&= i.hidden;
  });
  $("[data-none]").hidden = !none || !q;
});

document.querySelectorAll("[data-resolve]").forEach(button => button.addEventListener("click", async () => {
  const issue = button.closest(".issue"), message = $("[data-message]");
  button.disabled = true;
  try {
    await call(`/api/exceptions/${issue.dataset.id}`, {
      method: "PATCH", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({status: button.dataset.resolve, note: $("[data-note]", issue).value}),
    });
    location.reload();
  } catch (e) {
    message.textContent = e.message; message.hidden = false; button.disabled = false;
    message.scrollIntoView({block: "center"});
  }
}));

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
      a.href = "/"; a.className = "button primary"; a.textContent = "See the result";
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
  addEventListener("dragover", e => e.preventDefault());
  addEventListener("drop", e => {
    e.preventDefault();
    if (e.dataTransfer.files.length) fileInput.files = e.dataTransfer.files;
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
