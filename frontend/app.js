const $ = id => document.getElementById(id);
let token = localStorage.getItem("token") || "";
let feeds = [], items = [], current = -1, view = {}, pending = 0, loadSeq = 0;
let queue = Promise.resolve();
const collapsed = new Set(JSON.parse(localStorage.getItem("collapsed") || "[]"));
$("mode").value = localStorage.getItem("mode") || "titles";
$("order").value = localStorage.getItem("order") || "asc";

function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids);
  return node;
}

function say(text, sticky) {
  $("status").textContent = text;
  clearTimeout(say.timer);
  if (!sticky) say.timer = setTimeout(() => $("status").textContent = "", 4000);
}

async function api(path, method = "GET", body) {
  const res = await fetch(API_BASE_URL + path, {
    method,
    headers: { Authorization: "GoogleLogin auth=" + token,
      ...(body && typeof body === "object" ? { "Content-Type": "application/json" } : {}) },
    body: body && typeof body === "object" ? JSON.stringify(body) : body
  });
  if (res.status === 401) { signOut(); throw new Error("Sign in again"); }
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || "Request failed");
  return res.headers.get("content-type").includes("json") ? res.json() : res.text();
}

function signOut() {
  token = ""; localStorage.removeItem("token");
  $("app").hidden = true; $("login").hidden = false;
}

async function start() {
  if (!token) return signOut();
  $("login").hidden = true; $("app").hidden = false;
  await refresh(); await open(view);
}

async function refresh() {
  if (pending) return;
  const data = await api("/api/state");
  if (pending) return;
  feeds = data.feeds; drawTree();
}

async function open(next) {
  const seq = ++loadSeq;
  view = next;
  $("heading").textContent = view.title || "All items";

  const q = new URLSearchParams({ order: $("order").value });
  if (view.feed) q.set("feed", view.feed);
  if (view.folder) q.set("folder", view.folder);
  if ($("manage").checked) q.set("all", 1);
  await queue;
  const data = await api("/api/items?" + q);
  if (seq !== loadSeq) return;
  items = data; current = -1; drawList(); drawTree();
  $("list").scrollTop = lastTop = 0;
}

const run = promise => promise.catch(err => say(err.message));
const change = async (path, method, body) => {
  try { await api(path, method, body); await refresh(); await open(view); }
  catch (err) { say(err.message); }
};

function row(name, count, target, ...tools) {
  const active = view.feed === target.feed && view.folder === target.folder;
  return el("div", { className: "row" + (active ? " active" : "") },
    el("button", { className: "name", onclick: () => {
      document.body.classList.remove("nav-open");
      run(open({ ...target, title: name }));
    } },
      el("span", {}, name), el("b", {}, count || "")),
    ...($("manage").checked ? tools : []));
}

function editFeed(f) {
  const title = prompt("Title", f.title); if (title === null) return;
  const url = prompt("Feed URL", f.url); if (url === null) return;
  const folder = prompt("Folder (blank for none)", f.folder); if (folder === null) return;
  change("/api/feeds/" + f.id, "PATCH", { title, url, folder });
}

function drawTree() {
  const all = $("manage").checked;
  const sum = list => list.reduce((n, f) => n + f.unread, 0);
  const feedRow = f => {
    const node = row(f.title, f.unread, { feed: f.id },
      el("button", { onclick: () => editFeed(f) }, "Edit"),
      el("button", { onclick: () => {
        if (confirm(`Unsubscribe from ${f.title}?`)) {
          if (view.feed === f.id) view = {};
          change("/api/feeds/" + f.id, "DELETE");
        }
      } }, "Delete"));
    if (all && f.error) node.append(el("small", {}, f.error));
    return node;
  };
  const tree = [row("All items", sum(feeds), {})];
  const shown = feeds.filter(f => all || f.unread > 0);
  for (const name of [...new Set(shown.map(f => f.folder))].sort()) {
    const inside = shown.filter(f => f.folder === name);
    if (!name) { tree.push(...inside.map(feedRow)); continue; }
    const rename = value => {
      if (view.folder === name) view = {};
      change("/api/folders", "PATCH", { old: name, new: value });
    };
    const shut = collapsed.has(name);
    const head = row(name, sum(inside), { folder: name },
      el("button", { onclick: () => { const v = prompt("Folder name", name); if (v) rename(v); } }, "Rename"),
      el("button", { onclick: () => confirm(`Remove folder ${name}? Feeds are kept.`) && rename("") }, "Delete"));
    head.prepend(el("button", { className: "fold", ariaExpanded: String(!shut),
      ariaLabel: `${shut ? "Expand" : "Minimize"} ${name}`,
      onclick: () => {
        shut ? collapsed.delete(name) : collapsed.add(name);
        localStorage.setItem("collapsed", JSON.stringify([...collapsed]));
        drawTree();
      } }, shut ? "▸" : "▾"));
    tree.push(el("section", {}, head, ...(shut ? [] : inside.map(feedRow))));
  }
  $("tree").replaceChildren(...tree);
  const total = sum(feeds);
  $("menu").textContent = total ? `☰ ${total}` : "☰";
}

const safeUrl = (url, base) => {
  try { const u = new URL(url, base || undefined); return /^https?:$/.test(u.protocol) ? u.href : ""; }
  catch { return ""; }
};

// Allowlist rebuild of feed HTML: only listed tags and attributes survive
const TAGS = new Set("A P BR HR H1 H2 H3 H4 H5 H6 UL OL LI BLOCKQUOTE PRE CODE EM STRONG B I IMG FIGURE FIGCAPTION TABLE THEAD TBODY TR TH TD".split(" "));
function clean(node, base) {
  const out = document.createDocumentFragment();
  for (const child of node.childNodes) {
    if (child.nodeType === 3) out.append(child.textContent);
    if (child.nodeType !== 1 || /^(SCRIPT|STYLE|IFRAME|OBJECT|SVG|MATH)$/i.test(child.tagName)) continue;
    if (!TAGS.has(child.tagName)) { out.append(clean(child, base)); continue; }
    const copy = document.createElement(child.tagName);
    if (child.tagName === "A") Object.assign(copy, { href: safeUrl(child.getAttribute("href"), base), target: "_blank", rel: "noopener noreferrer" });
    if (child.tagName === "IMG") Object.assign(copy, { src: safeUrl(child.getAttribute("data-src") || child.getAttribute("src"), base), alt: child.alt, loading: "lazy" });
    copy.append(clean(child, base));
    out.append(copy);
  }
  return out;
}

function bodyOf(item) {
  if (!item.dom) {
    const doc = new DOMParser().parseFromString(item.content || "", "text/html");
    item.dom = el("div", { className: "body" }, clean(doc.body, safeUrl(item.link)));
  }
  return item.dom;
}

function preview(item, i) {
  const body = bodyOf(item);
  const text = body.textContent.replace(/\s+/g, " ").trim();
  const img = body.querySelector("img[src]:not([src=''])");
  return el("div", { className: "preview", onclick: () => select(i) },
    img ? el("img", { src: img.src, alt: "", loading: "lazy" }) : "",
    el("p", {}, text.length > 300 ? text.slice(0, 300) + "…" : text));
}

// Loads the linked page: framed if the site allows it, otherwise its main content
function pageOf(item) {
  if (item.page) return item.page;
  const box = item.page = el("div", { className: "page" }, "Loading page…");
  api(`/api/items/${item.id}/page`).then(data => {
    const url = safeUrl(data.url);
    if (data.frameable && !(location.protocol === "https:" && url.startsWith("http:"))) {
      const frame = el("iframe", { src: url, title: item.title });
      frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-popups");
      return box.replaceChildren(frame);
    }
    const doc = new DOMParser().parseFromString(data.html, "text/html");
    doc.querySelectorAll("nav,footer,aside,form").forEach(n => n.remove());
    const main = doc.querySelector("main") || doc.querySelector("article") || doc.body;
    const content = clean(main, url);
    box.replaceChildren(content.childNodes.length ? el("div", { className: "body" }, content)
      : "This page cannot be shown here. Use Open original.");
  }).catch(err => { item.page = null; box.textContent = err.message; });
  return box;
}

// Site favicon over a colored letter tile; the tile remains if there is no favicon
const noIcon = new Set();
function iconFor(feed, name) {
  const hue = [...name].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);
  const tile = el("i", { className: "icon", ariaHidden: "true" }, [...name][0]?.toUpperCase() || "?");
  tile.style.background = `hsl(${hue} 55% 40%)`;
  const src = feed && safeUrl("/favicon.ico", safeUrl(feed.site, feed.url) || feed.url);
  if (src && !noIcon.has(src)) {
    const img = el("img", { alt: "", referrerPolicy: "no-referrer" });
    img.onload = () => tile.classList.add("loaded");
    img.onerror = () => { noIcon.add(src); img.remove(); };
    img.src = src;
    tile.append(img);
  }
  return tile;
}

function viewPicker(feed) {
  const names = { "": "Default", titles: "Headlines", preview: "Previews", full: "Full text", auto: "Auto", page: "Web page" };
  const picker = el("select", {}, ...Object.entries(names).map(([value, text]) => el("option", { value }, text)));
  picker.value = feed.view || "";
  picker.onchange = () => {
    const old = feed.view, value = picker.value;
    feed.view = value; picker.blur(); drawList();
    run(api(`/api/feeds/${feed.id}/view`, "PATCH", { view: value })
      .catch(err => { feed.view = old; drawList(); throw err; }));
  };
  return el("label", {}, "This feed ", picker);
}

function drawList() {
  if (!items.length) return $("list").replaceChildren(el("p", { className: "empty" }, "No items here."));
  $("list").replaceChildren(...items.map((item, i) => {
    const feed = feeds.find(f => f.id === item.feed_id);
    const mode = feed?.view || $("mode").value;
    const body = bodyOf(item);
    const thin = body.textContent.trim().length < 300 && !body.querySelector("img[src]:not([src=''])");
    const meta = [item.feed_title, item.author, new Date(item.published * 1000).toLocaleDateString()];
    const node = el("article", { className: (item.read ? "read " : "") + (i === current ? "open" : "") },
      el("button", { className: "title", onclick: () => select(i) },
        iconFor(feed, item.feed_title),
        el("span", {}, item.title,
          el("small", {}, meta.filter(Boolean).join(", ")))));
    if (i === current || mode === "full" || (mode === "auto" && !thin)) {
      const usePage = i === current && item.link && (mode === "page" || (mode === "auto" && thin));
      const link = safeUrl(item.link);
      node.append(usePage ? pageOf(item) : body,
        el("div", { className: "actions" },
          el("button", { className: "toggle", onclick: () => setRead(item, !item.read) }, item.read ? "Mark unread" : "Mark read"),
          el("button", { onclick: () => share(item.title, link) }, "Share"),
          link ? el("a", { href: link, target: "_blank", rel: "noopener noreferrer" }, "Open original") : "",
          feed ? viewPicker(feed) : ""));
    } else if (mode === "preview") node.append(preview(item, i));
    node.onclick = e => {
      if (!item.read && !e.target.closest("button,select,label")) setRead(item, true);
    };
    return node;
  }));
}

function select(i) {
  if (i < 0 || i >= items.length) return;
  current = i;
  drawList();
  if (!items[i].read) setRead(items[i], true);
  $("list").children[i].scrollIntoView({ block: "start" });
  lastTop = $("list").scrollTop;
}

let lastTop = 0;
$("list").addEventListener("scroll", () => {
  const list = $("list"), top = list.scrollTop, down = top > lastTop;
  lastTop = top;
  if (!down) return;
  const edge = list.getBoundingClientRect().top;
  const atEnd = top + list.clientHeight >= list.scrollHeight - 2;
  [...list.children].forEach((node, i) => {
    if (items[i] && !items[i].read && (atEnd || node.getBoundingClientRect().bottom <= edge + 1))
      setRead(items[i], true);
  });
});

function apply(item, read) {
  if (Boolean(item.read) === read) return;
  item.read = read;
  const feed = feeds.find(f => f.id === item.feed_id);
  if (feed) feed.unread += read ? -1 : 1;
  drawTree();
  const node = $("list").children[items.indexOf(item)];
  if (!node) return;
  node.classList.toggle("read", read);
  const toggle = node.querySelector(".toggle");
  if (toggle) toggle.textContent = read ? "Mark unread" : "Mark read";
}

function setRead(item, read) {
  apply(item, read);
  pending++;
  queue = queue.then(() => api(`/api/items/${item.id}/read`, "POST", { read }))
    .catch(err => {
      if (Boolean(item.read) === read) apply(item, !read);
      say(err.message);
    })
    .finally(() => pending--);
}

async function share(title, url) {
  if (!url) return say("This item has no link");
  try {
    if (navigator.share) return await navigator.share({ title, url });
  } catch (err) {
    if (err.name === "AbortError") return;
  }
  try { await navigator.clipboard.writeText(url); say("Link copied"); }
  catch { prompt("Copy link", url); }
}

document.addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.target.matches("input,textarea,select") || $("app").hidden) return;
  if (e.key === "j") select(current + 1);
  if (e.key === "k") select(current - 1);
  if (e.key === "m" && items[current]) setRead(items[current], !items[current].read);
});

$("login").onsubmit = async e => {
  e.preventDefault();
  try {
    const res = await fetch(API_BASE_URL + "/accounts/ClientLogin", {
      method: "POST", body: new URLSearchParams({ Email: $("user").value, Passwd: $("pass").value })
    });
    if (!res.ok) return say("Wrong username or password");
    token = (await res.text()).match(/^Auth=(.+)$/m)[1];
    localStorage.setItem("token", token);
    $("pass").value = "";
    await start();
  } catch { say("Cannot reach the server"); }
};
$("add").onsubmit = async e => {
  e.preventDefault();
  say("Adding feed");
  await change("/api/feeds", "POST", { url: $("url").value, folder: $("folder").value });
  e.target.reset();
};
$("import").onchange = async e => {
  const file = e.target.files[0];
  if (!file) return;
  e.target.disabled = true;
  say("Importing OPML…", true);
  try {
    const { added } = await api("/api/opml", "POST", await file.text());
    say(`Imported ${added} new feeds. Articles are still being fetched.`);
    await refresh(); await open(view);
    [10, 30, 60].forEach(s => setTimeout(() => token && run(refresh()), s * 1000));
  } catch (err) { say(err.message); }
  e.target.disabled = false;
  e.target.value = "";
};
$("export").onclick = () => run(api("/api/opml").then(xml => {
  const href = URL.createObjectURL(new Blob([xml], { type: "text/xml" }));
  el("a", { href, download: "subscriptions.opml" }).click();
  setTimeout(() => URL.revokeObjectURL(href), 1000);
}));
$("mode").onchange = () => {
  localStorage.setItem("mode", $("mode").value);
  $("mode").blur(); drawList();
};
$("order").onchange = () => {
  localStorage.setItem("order", $("order").value);
  $("order").blur(); run(open(view));
};
$("manage").onchange = () => run(open(view));
$("menu").onclick = () => {
  document.body.classList.toggle("nav-open");
  $("list").scrollTop = lastTop;
};
$("logout").onclick = signOut;
setInterval(() => token && run(refresh()), 300000);
document.addEventListener("visibilitychange", () => !document.hidden && token && run(refresh()));
run(start());
