"use strict";
const $ = (id) => document.getElementById(id);
const SHARE = { small: 4.2, medium: 5.4, large: 7.0 }; // matches SIZES in engine/subtitles.py
const GROUPS = [["uploaded", "Made for this video"], ["auto", "Auto-generated"], ["translated", "Auto-translated"]];
const ALSO_CALLED = { fa: "farsi", zh: "mandarin cantonese", es: "castilian", fil: "tagalog" }; // extra search words
const ACCOUNTS = { youtube: "YouTube", bilibili: "BiliBili" };
const ACTIVE = new Set(["waiting", "downloading", "ready", "burning"]);
const SVG = "http://www.w3.org/2000/svg";

let settings = {}, mac = false, appVersion = "", video = null, track = null, listing = null, state = { jobs: [] }, timer = 0, lookup = 0;
let selected = null, newest = 0; // the download that the buttons along the bottom are about
const pictures = new Map(); // video ID -> small picture, for the list of downloads

/* Talking to the app */
const inWindow = location.protocol === "file:";
const ready = !inWindow || window.pywebview?.api?.start ? Promise.resolve()
  : new Promise((done) => window.addEventListener("pywebviewready", done, { once: true }));

async function ask(name, ...args) {
  await ready;
  const answer = inWindow ? await window.pywebview.api[name](...args)
    : await (await fetch(`/api/${name}`, { method: "POST", headers: { "X-Framekeep": "1" }, body: JSON.stringify(args) })).json();
  if (!answer.ok) throw Object.assign(new Error(answer.error.message), { code: answer.error.code });
  return answer.data;
}

function toast(text, action) { // action: { label, run }
  $("toast-text").textContent = text;
  $("toast-action").hidden = !action;
  if (action) { $("toast-action").textContent = action.label; $("toast-action").onclick = () => { $("toast").hidden = true; action.run(); }; }
  $("toast").hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { $("toast").hidden = true; }, action ? 9000 : 6000);
}
/* Run something and show the problem if it fails */
const attempt = (work) => async (...args) => { try { return await work(...args); } catch (e) { toast(e.message); } };

/* Small helpers */
function make(tag, props = {}, ...children) {
  const el = Object.assign(document.createElement(tag), props);
  el.append(...children);
  return el;
}
function icon(name) { // drawn in index.html
  const svg = document.createElementNS(SVG, "svg"), use = document.createElementNS(SVG, "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", `#icon-${name}`);
  svg.append(use);
  return svg;
}
const clock = (s) => [s >= 3600 && Math.floor(s / 3600), Math.floor(s / 60) % 60, Math.floor(s % 60)]
  .filter((n) => n !== false).map((n, i) => (i ? String(n).padStart(2, "0") : n)).join(":");
const qualityName = (h) => (h === 2160 ? "4K" : h ? `${h}p` : "Original");
const bytes = (n) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`);
const chosen = (name) => document.querySelector(`[name=${name}]:checked`)?.value;

function nativeName(key, name) {
  const code = key.replace(/-orig$/, "").split("-")[0];
  try {
    const own = new Intl.DisplayNames([code], { type: "language" }).of(code);
    return own && own !== code && !name.toLowerCase().startsWith(own.toLowerCase()) ? own : "";
  } catch { return ""; }
}

/* The film barcode: a whole film squeezed into stripes, one per moment.
   Each scene is a length, then its shots as the colours at the top, middle and bottom of the frame. */
const FILM = [
  [34, ["#26315f", "#8b5a80", "#2a2433"], ["#3b4a86", "#d98a7c", "#40303c"]],
  [26, ["#8fb4cf", "#d8cfae", "#9a7440"], ["#a9c6d6", "#e6c98c", "#7c5a35"]],
  [30, ["#2c4a3a", "#3f6b45", "#1c2a1d"], ["#7f9f7a", "#35563c", "#1a2a20"]],
  [24, ["#3a2415", "#b06f2d", "#2a1a10"], ["#1d130d", "#e0a04c", "#3b2414"]],
  [32, ["#1c2b45", "#17506b", "#0b1c2c"], ["#76b8c4", "#1f7f93", "#0e3d52"]],
  [22, ["#0c0f1d", "#7a2455", "#10101c"], ["#0b1226", "#1f8a96", "#0b0d18"]],
  [28, ["#c9d3dc", "#e8eaec", "#9aa9b8"], ["#aebccb", "#dfe5ea", "#76889c"]],
  [20, ["#3a0f0c", "#d4502a", "#240a08"], ["#2a0d0a", "#f0a03a", "#5a1a10"]],
  [27, ["#5c6f9b", "#e6a58a", "#4a3b50"], ["#f0c9a0", "#c56b6f", "#3a2c42"]],
];

function drawFilm(canvas, width, height, stripe) {
  canvas.width = width;
  canvas.height = height;
  let seed = 7;
  const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; }; // the same film every time
  const brush = canvas.getContext("2d"), total = FILM.reduce((sum, [length]) => sum + length, 0);
  let x = 0;
  for (const [length, ...shots] of FILM) {
    const end = x + (width * length) / total;
    let shot = shots[0], light = 0;
    for (; x < end; x += stripe) {
      if (random() < 0.16) { shot = shots[Math.floor(random() * shots.length)]; light = random() * 0.3 - 0.15; }
      const paint = brush.createLinearGradient(0, 0, 0, height);
      shot.forEach((colour, i) => paint.addColorStop([0, 0.35 + random() * 0.3, 1][i], colour));
      const glow = light + random() * 0.14 - 0.07;
      brush.fillStyle = paint;
      brush.fillRect(x, 0, stripe + 1, height);
      brush.fillStyle = glow > 0 ? `rgb(255 255 255 / ${glow})` : `rgb(0 0 0 / ${-glow * 1.6})`;
      brush.fillRect(x, 0, stripe + 1, height);
    }
  }
}
let blank = "";
function blankPicture() { // stands in for a video without a picture of its own
  if (!blank) { const c = document.createElement("canvas"); drawFilm(c, 480, 270, 5); blank = c.toDataURL("image/jpeg", 0.8); }
  return blank;
}

/* What's on screen: the page picked on the left. Downloads shows one of five things in its turn. */
const PAGES = { downloads: "Downloads", editor: "Editor", videos: "My videos", youtube: "YouTube", bilibili: "BiliBili", sites: "All sites", settings: "Settings" };
let page = "downloads", view = "queue", said = {}; // the view is queue, finding, notice, listing or video
const still = matchMedia("(prefers-reduced-motion: reduce)");

function drawPage() {
  const inside = page === "downloads" ? view : page, empty = inside === "queue" && !state.jobs.length;
  const shown = {
    start: empty || inside === "finding" || inside === "notice", queue: inside === "queue" && !empty, listing: inside === "listing", viewer: inside === "video",
    videos: inside === "videos", account: inside in ACCOUNTS, sites: inside === "sites", settings: inside === "settings", cutting: inside === "editor",
  };
  for (const [id, on] of Object.entries(shown)) $(id).hidden = !on;
  document.documentElement.dataset.page = page;
  for (const button of document.querySelectorAll(".side [data-page]")) {
    if (button.dataset.page === page) button.setAttribute("aria-current", "page"); else button.removeAttribute("aria-current");
  }
  $("page-title").textContent = PAGES[page];
  $("link-form").hidden = page === "sites";
  $("site-field").hidden = page !== "sites";
  $("back").hidden = page !== "downloads" || view === "queue";
  $("back").lastElementChild.textContent = listing && view !== "listing" ? "Back to the list" : "Back";
  if (!shown.start) return;
  const { text, action } = empty ? { text: "Drop a video link here", action: { label: "Paste link", run: paste } } : said;
  $("start").className = `empty ${empty ? "" : inside}`;
  $("start-text").textContent = text;
  $("start-action").hidden = !action;
  if (action) { $("start-action").textContent = action.label; $("start-action").onclick = action.run; }
  $("start-more").hidden = !empty;
}

function openPage(next) {
  if (page === next) { if (next === "downloads") show("queue"); return; }
  page = next;
  drawPage();
  editor.shown(page === "editor");
  if (page in ACCOUNTS) { drawAccounts(); attempt(refresh)(); } // a site can end a sign-in at any time
  if (page === "videos") editor.openVideos();
  if (page === "sites") openSites();
  if (page === "settings") openSettings();
}

function show(next) { // on the Downloads page, whether or not that's the one open now
  if (next === "queue") lookup++; // whatever is still being looked for isn't wanted any more
  if (next === "queue" && view !== "queue") $("link").value = "";
  view = next;
  drawPage();
  shine(view === "video" ? light : dusk);
  if (page !== "downloads") return;
  // What had the focus may have gone, so it moves to what there is to look at.
  const at = document.activeElement, lost = at === document.body || !at.getClientRects().length;
  const now = view === "video" ? "title" : view === "listing" ? "listing-title" : !lost ? null : $("queue").hidden ? "start" : "queue";
  if (now) $(now).focus({ preventScroll: true });
}

/* Fill a canvas with a picture, cropping what doesn't fit */
function cover(brush, picture) {
  const { width, height } = brush.canvas, w = picture.naturalWidth || picture.videoWidth || picture.width, h = picture.naturalHeight || picture.videoHeight || picture.height;
  const scale = Math.max(width / w, height / h);
  brush.drawImage(picture, (width - w * scale) / 2, (height - h * scale) / 2, w * scale, h * scale);
}

/* The open video colours the sidebar, as if it stood behind it. Without one, that's the sky at dusk. */
const small = () => Object.assign(document.createElement("canvas"), { width: 32, height: 18 });
const dusk = small(), shade = small().getContext("2d"), lamp = $("room").getContext("2d");
{
  const brush = dusk.getContext("2d"), sky = brush.createLinearGradient(0, 0, 3, 18);
  ["#f6b9b4", "#f8cdb4", "#d9dbe6", "#c9d8ea", "#f4e2bd", "#e6e5ea"].forEach((colour, i) => sky.addColorStop(i / 5, colour));
  brush.fillStyle = sky;
  brush.fillRect(0, 0, 32, 18);
}
let light = dusk, fading = 0;
function lightWith(picture, strength) {
  shade.globalCompositeOperation = "copy";
  cover(shade, picture);
  shade.globalCompositeOperation = "lighten"; // a dark picture would drown the words in front of it
  shade.fillStyle = "#8a8a8a";
  shade.fillRect(0, 0, 32, 18);
  shade.globalCompositeOperation = "source-over"; // and turn it all grey
  shade.globalAlpha = 0.4;
  shade.drawImage(dusk, 0, 0);
  shade.globalAlpha = 1;
  lamp.globalAlpha = strength;
  lamp.drawImage(shade.canvas, 0, 0);
}
function shine(picture) {
  light = picture;
  if (page !== "editor") fadeTo(picture); // the editor has a light of its own
}
function fadeTo(picture) {
  cancelAnimationFrame(fading);
  let left = still.matches || document.hidden ? 1 : 30;
  const step = () => {
    lightWith(picture, left === 1 ? 1 : 0.14);
    if (--left) fading = requestAnimationFrame(step);
  };
  step();
}

function openDownloads(next) {
  if (page !== "downloads") openPage("downloads");
  show(next);
}

async function lookUp(link, item = 0) {
  link = link.trim();
  if (!link) return $("link").focus();
  const mine = ++lookup;
  if (!item && !listing?.entries.some((e) => e.link === link)) listing = null;
  $("link").value = link;
  said = { text: "Finding the video…" };
  openDownloads("finding");
  try {
    const found = await ask("look_up", link, item);
    if (mine !== lookup) return;
    if (found.entries) { listing = { ...found, link }; showListing(); } else showVideo(found);
  } catch (e) {
    if (e.code === "signin") attempt(refresh)(); // the sign-in may just have been found to have ended
    if (mine !== lookup) return;
    said = { text: e.message, action: e.code === "signin" ? signInButton(/bilibili\.tv/i.test(link) ? "bilibili" : "youtube", link)
      : e.code === "link" ? null : { label: "Try again", run: () => lookUp(link, item) } };
    show("notice");
  }
}

/* A link with several videos */
function showListing() {
  video = null;
  show("listing");
  $("link").value = listing.link;
  $("listing-title").textContent = listing.title === "Untitled" ? `Videos from ${listing.site_name}` : listing.title;
  $("listing-note").textContent = listing.more ? `The first ${listing.entries.length} are shown. Pick one to download.`
    : `${listing.entries.length} videos at this link. Pick one to download.`;
  $("entries").replaceChildren(...listing.entries.map((entry, i) => {
    const title = entry.title || `Video ${i + 1}`;
    const button = make("button", { type: "button", title }, make("span", { textContent: i + 1 }), make("b", { textContent: title }),
      make("span", { textContent: entry.duration ? clock(entry.duration) : "" }));
    button.addEventListener("click", () => lookUp(entry.link, entry.item));
    return make("li", {}, button);
  }));
}

/* One video */
function showVideo(found) {
  video = found;
  found.qualities.length = Math.min(found.qualities.length, 6); // best first; nobody misses 144p
  light = dusk; // until its own picture is here
  show("video");
  $("title").textContent = $("title").title = found.title;
  $("facts").replaceChildren(...[found.site_name, found.channel !== found.title && found.channel, found.duration && clock(found.duration)]
    .filter(Boolean).map((textContent) => make("span", { textContent })));
  const heights = found.qualities.map((q) => q.height), moving = heights.length > 0;
  $("kind").hidden = !moving || found.sound === null;
  document.querySelector(`[name=kind][value=${moving ? "video" : "sound"}]`).checked = true;
  const start = heights.find((h) => h <= settings.quality) ?? heights.at(-1);
  $("qualities").replaceChildren(...found.qualities.map((q) => {
    const input = make("input", { type: "radio", name: "quality", value: q.height, checked: q.height === start });
    input.addEventListener("change", drawChoices);
    return make("label", {}, input, make("span", {}, qualityName(q.height), make("small")));
  }));
  $("search").value = "";
  track = usualTrack(found.tracks);
  setShape(found.width, found.height);
  $("thumb").src = blankPicture();
  drawAccounts();
  drawChoices();
  listTracks();
  document.querySelector("#tracks :checked")?.closest("label").scrollIntoView({ block: "center" });
  loadPicture(found);
}

function setShape(width, height) {
  const ratio = width && height ? Math.min(2.4, Math.max(0.5, width / height)) : 16 / 9;
  $("picture").style.setProperty("--ratio", ratio);
  $("picture").classList.toggle("tall", ratio < 1);
}

async function loadPicture(found) {
  const address = await ask("picture", found.id).catch(() => "");
  const img = new Image();
  img.src = address || blankPicture();
  await img.decode().catch(() => { img.src = blankPicture(); return img.decode(); });
  const shrink = (width, height) => {
    const c = make("canvas", { width, height });
    cover(c.getContext("2d"), img);
    return c;
  };
  pictures.set(found.id, shrink(392, 220).toDataURL("image/jpeg", 0.85));
  drawJobs();
  if (video !== found || view !== "video" || !address) return;
  $("thumb").src = img.src;
  if (!found.width || !found.height) setShape(img.naturalWidth, img.naturalHeight);
  shine(shrink(32, 18));
}

/* A picture's main hue, at a fixed lightness so it always stands out on a dark clip */
function strongestColour(canvas) {
  const { data } = canvas.getContext("2d").getImageData(0, 0, canvas.width, canvas.height), hues = new Array(24).fill(0);
  const linear = (c) => ((c /= 255) <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  for (let i = 0; i < data.length; i += 4) {
    const [r, g, b] = [linear(data[i]), linear(data[i + 1]), linear(data[i + 2])];
    const l = Math.cbrt(0.4122 * r + 0.5363 * g + 0.0815 * b), m = Math.cbrt(0.2119 * r + 0.6807 * g + 0.1074 * b), s = Math.cbrt(0.0883 * r + 0.2817 * g + 0.63 * b);
    const a = 1.978 * l - 2.4286 * m + 0.4506 * s, bb = 0.0259 * l + 0.7828 * m - 0.8087 * s;
    const chroma = Math.hypot(a, bb), hue = (Math.atan2(bb, a) * 180 / Math.PI + 360) % 360;
    if (chroma > 0.04) hues[Math.floor(hue / 15)] += chroma;
  }
  const strength = Math.max(...hues);
  return strength < 1.2 ? "" : `oklch(0.84 0.115 ${hues.indexOf(strength) * 15 + 7.5})`;
}

/* Everything on the right that depends on what's picked */
function drawChoices() {
  const sound = chosen("kind") === "sound", subtitled = video.site !== "bilibili"; // its subtitles aren't wanted
  const burning = !sound && track, quality = Number(chosen("quality"));
  $("quality-part").hidden = sound;
  $("subtitles-part").hidden = sound || !subtitled;
  $("sound-note").hidden = !sound;
  $("sound-note").textContent = (video.qualities.length ? "Saved as an MP3" : "There’s only sound at this link. It’s saved as an MP3")
    + (video.sound ? `, from a ${bytes(video.sound)} download.` : ".");
  [...$("qualities").children].forEach((label, i) => {
    const q = video.qualities[i], size = burning ? q.bytes_burning : q.bytes;
    label.querySelector("small").textContent = size ? bytes(size) : "";
  });
  const size = chosen("size"), position = chosen("position");
  $("caption").hidden = !burning;
  $("caption").classList.toggle("at-top", position === "top");
  $("picture").style.setProperty("--share", SHARE[size]);
  $("looks").hidden = !track;
  $("download").textContent = sound ? "Download as MP3" : track ? `Download with ${track.name} subtitles`
    : quality ? `Download in ${qualityName(quality)}` : "Download the video";
}

/* Languages */
function usualTrack(tracks) {
  const base = (t) => t.key.split("-")[0];
  const pick = (code) => tracks.find((t) => base(t) === code && t.kind === settings.kind) || tracks.find((t) => base(t) === code);
  return (settings.language && pick(settings.language)) || pick(navigator.language.split("-")[0])
    || tracks.find((t) => t.kind === "uploaded") || tracks.find((t) => t.kind === "auto") || null;
}

function trackRow(t) {
  const input = make("input", { type: "radio", name: "track", checked: t === track });
  input.addEventListener("change", () => { track = t; drawChoices(); });
  const row = make("label", {}, input, make("span", { textContent: t ? t.name : "No subtitles" }));
  const own = t && nativeName(t.key, t.name);
  if (own) row.append(make("span", { className: "native", textContent: own, dir: "auto" }));
  return row;
}

function listTracks() {
  const any = video.tracks.length > 0, query = $("search").value.trim().toLowerCase();
  $("subtitles-part").classList.toggle("bare", !any);
  $("search").hidden = video.tracks.length < 6;
  if (!any) return $("tracks").replaceChildren(make("p", { className: "none", textContent: "This video comes without any subtitles to add." }));
  const matches = video.tracks.filter((t) => !query || `${t.name} ${nativeName(t.key, t.name)} ${t.key} ${ALSO_CALLED[t.key.split("-")[0]] ?? ""}`.toLowerCase().includes(query));
  const rows = query ? [] : [trackRow(null)];
  for (const [kind, heading] of GROUPS) {
    const group = matches.filter((t) => t.kind === kind);
    if (group.length) rows.push(make("h4", { textContent: heading }), ...group.map(trackRow));
  }
  if (!matches.length) rows.push(make("p", { className: "none", textContent: `No language matches “${$("search").value.trim()}”.` }));
  $("tracks").replaceChildren(...rows);
}

/* Downloads */
const percent = (job) => (job.progress == null ? "" : `${Math.floor(job.progress * 100)}%`);
const speed = (job) => (job.speed ? `${(job.speed / 1e6).toFixed(1)} MB/s` : "");
const listed = (...parts) => parts.filter(Boolean).join(", ");
function status(job) {
  switch (job.state) {
    case "waiting": return "Waiting";
    case "downloading": return job.held ? `Waiting for ${job.site_name}` : listed("Downloading", percent(job), speed(job));
    case "ready": return "Next in line";
    case "burning": return listed(job.edited ? "Saving your edit" : job.language ? `Adding ${job.language} subtitles` : job.sound_only ? "Making the MP3" : job.converting ? "Converting" : "Saving", percent(job));
    case "done": return job.language && !job.sound_only ? `Saved with ${job.language} subtitles` : "Saved";
    case "cancelled": return "Cancelled";
    default: return job.error || "Stopped";
  }
}

const ACTIONS = {
  active: [["close", "Cancel", "cancel"]], done: [["play", "Play", "play"], ["scissors", "Edit", "edit"], ["folder", "Show in folder", "show_in_folder"]],
  failed: [["again", "Try again", "retry"]], cancelled: [["again", "Start again", "retry"]],
};

const act = attempt(async (command, job) => {
  if (command === "sign_in") return signIn(job.site);
  if (command === "edit") return editor.openJob(job.id);
  await ask(command, job.id);
  await refresh();
});
function actionButton(className, name, label, command, job) {
  const button = make("button", { type: "button", className, title: label, ariaLabel: `${label}: ${job.title}` }, name ? icon(name) : label);
  button.addEventListener("click", () => act(command, job));
  return button;
}

function makeRow(job) {
  const row = make("li", {}, make("div", { className: "name" }, make("div", { className: "still" }, ...["latent", "arrived", "finished"].map((className) => make("img", { className, alt: "" }))),
    make("h3", { textContent: job.title, title: job.title })), make("span", { className: "quality", textContent: job.sound_only ? "MP3" : qualityName(job.quality) }),
  make("div", { className: "line" }, make("p", { className: "status" }), make("i", { className: "meter" })), make("div", { className: "acts" }));
  row.dataset.id = job.id;
  row.addEventListener("click", (e) => { if (!e.target.closest("button")) pickJob(job.id); });
  row.addEventListener("focusin", () => { if (selected !== job.id) { selected = job.id; drawJobs(); } }); // without scrolling, which would move the button away from the mouse
  row.addEventListener("dblclick", (e) => { if (!e.target.closest("button") && picked()?.state === "done") act("play", job); });
  return row;
}

function drawJobs() {
  const list = $("jobs"), seen = new Set();
  for (const job of state.jobs) { // oldest first, each added in front, so the newest leads
    seen.add(String(job.id));
    let row = list.querySelector(`[data-id="${job.id}"]`);
    if (!row) list.prepend(row = makeRow(job));
    if (job.id === selected) row.setAttribute("aria-current", "true"); else row.removeAttribute("aria-current");
    const picture = pictures.get(job.video_id) ?? blankPicture(), frame = row.querySelector(".still"), acts = row.querySelector(".acts");
    if (row.querySelector("img").src !== picture) row.querySelectorAll("img").forEach((img) => { img.src = picture; });
    const active = ACTIVE.has(job.state), working = job.state === "burning" || job.state === "ready";
    frame.style.setProperty("--arrived", job.state === "downloading" ? job.progress ?? 0 : working || job.state === "done" ? 1 : 0);
    frame.style.setProperty("--finished", job.state === "done" ? 1 : job.state === "burning" ? job.progress ?? 0 : 0);
    row.querySelector(".meter").hidden = !active || job.progress == null;
    row.querySelector(".meter").style.setProperty("--part", job.progress ?? 0);
    const text = status(job), words = row.querySelector(".status");
    if (words.textContent !== text) words.textContent = text;
    const key = `${job.state} ${job.error_code}`;
    if (row.dataset.key === key || (active && ACTIVE.has(row.dataset.key?.split(" ")[0]))) continue; // keep buttons in place while progress updates
    row.dataset.key = key;
    row.className = `row ${job.state}`;
    row.querySelectorAll("button").forEach((el) => el.remove());
    if (job.error_code === "signin") row.querySelector(".line").append(actionButton("button", "", "Sign in", "sign_in", job));
    const set = (ACTIONS[job.state] ?? ACTIONS.active).filter(([, , command]) => command !== "edit" || !job.sound_only);
    acts.append(...set.map(([name, label, command]) => actionButton("act", name, label, command, job)));
    if (!active) acts.append(actionButton("act", "close", "Remove from the list", "remove", job));
  }
  for (const row of [...list.children]) if (!seen.has(row.dataset.id)) row.remove();
  if (page === "downloads" && view === "queue" && $("queue").hidden === state.jobs.length > 0) drawPage();
  drawDeck();
}

/* The buttons along the bottom: about the picked download, which is the newest until another is clicked */
const picked = () => state.jobs.find((job) => job.id === selected);
const beside = (way) => state.jobs[state.jobs.indexOf(picked()) - way]; // the list is newest first
function pickJob(id) {
  selected = id;
  drawJobs();
  $("jobs").querySelector("[aria-current]")?.scrollIntoView({ block: "nearest" });
}
function drawDeck() {
  const job = picked(), active = job && ACTIVE.has(job.state), done = job?.state === "done", part = active ? job.progress ?? 0 : 0;
  $("job-back").disabled = !job || !beside(-1);
  $("job-on").disabled = !job || !beside(1);
  $("job-play").disabled = $("job-folder").disabled = !done;
  $("job-stop").disabled = !active;
  $("job-name").textContent = job?.title ?? "";
  $("job-trough").style.setProperty("--part", part);
  $("job-trough").ariaValueNow = done ? 100 : Math.floor(part * 100);
  for (const [id, label] of [["job-play", "Play"], ["job-stop", "Stop"], ["job-folder", "Show in folder"]]) $(id).ariaLabel = job ? `${label}: ${job.title}` : label;
  $("job-trough").ariaLabel = job ? `Progress of ${job.title}` : "Progress";
  $("job-time").textContent = !job ? "" : active ? listed(percent(job), speed(job)) || "Waiting" : { done: "Saved", cancelled: "Cancelled" }[job.state] ?? "Not saved";
}

async function refresh() {
  clearTimeout(timer);
  const news = await ask("state"), was = state.jobs.indexOf(picked());
  state = news;
  const last = state.jobs.at(-1)?.id ?? 0;
  if (last > newest) selected = newest = last;
  else if (!picked()) selected = state.jobs[Math.max(0, was - 1)]?.id ?? null; // it's gone: the one that took its place
  drawJobs();
  drawAccounts();
  editor.follow(state.jobs);
  // Only keep checking while something can change, so an idle app uses no CPU.
  if (state.jobs.some((j) => ACTIVE.has(j.state))) { clearTimeout(timer); timer = setTimeout(attempt(refresh), 400); }
}

/* Accounts and settings */
const SIGNED_OUT = {
  youtube: "YouTube usually asks for this before it shares a video. You sign in on Google’s own page, and Framekeep never sees your password. YouTube sometimes restricts accounts used with download tools, so a spare account is safer than your main one.",
  bilibili: "Sign in for up to 720p on bilibili.tv. You sign in on BiliBili’s own page, and Framekeep never sees your password. Use your email: the Google, Facebook and Twitter buttons may not work here.",
};

function drawAccounts() {
  const signedIn = state.signed_in;
  if (!signedIn) return;
  for (const key of Object.keys(ACCOUNTS)) $(`${key}-state`).textContent = signedIn[key] ? "Signed in" : "";
  if (page in ACCOUNTS) {
    $("account-icon").setAttribute("href", `#icon-${page}`);
    $("account-name").textContent = ACCOUNTS[page];
    $("account-button").textContent = signedIn[page] ? "Sign out" : "Sign in";
    $("account-text").textContent = !signedIn[page] ? SIGNED_OUT[page] : page === "youtube" && !mac
      ? "You’re signed in, in a private browser that only Framekeep uses. It keeps your Google sign-in the way any browser does, encrypted for your Windows account. Signing out deletes it."
      : `You’re signed in. Only the ${ACCOUNTS[page]} session is kept, ${mac ? "in your Mac’s Keychain" : "encrypted for your Windows account"}.`;
  }
  const best = video?.qualities[0]?.height, limited = video?.site === "bilibili" && best < 720;
  $("quality-note").hidden = !limited;
  if (!limited) return;
  const button = make("button", { type: "button", className: "text", textContent: signedIn.bilibili ? "Sign in again" : "Sign in to BiliBili" });
  button.addEventListener("click", () => signIn("bilibili", $("link").value));
  $("quality-note").replaceChildren(signedIn.bilibili
    ? `BiliBili offered up to ${best}p. If this video has 720p, your sign-in may have expired. `
    : `BiliBili offers up to ${best}p here while you’re signed out. You may get 720p once you sign in. `, button);
}

const signInButton = (site, link) => ({ label: `Sign in to ${ACCOUNTS[site]}`, run: () => signIn(site, link) });

const signIn = attempt(async (site, retryLink) => {
  const before = state.account_changes;
  await ask("sign_in", site);
  do {
    await new Promise((next) => setTimeout(next, 500));
    await refresh();
  } while (state.signing_in);
  if (state.account_changes === before) return; // closed without signing in
  toast(`Signed in to ${ACCOUNTS[site]}.`);
  if (retryLink) lookUp(retryLink);
});

const openSettings = attempt(async () => {
  $("usual").value = settings.quality;
  const about = await ask("about");
  $("downloader-text").textContent = `Version ${about.downloader}. Update it if links stop working.`;
  $("encoder-text").textContent = about.gpu
    ? `Adding subtitles and changing formats runs on ${mac ? "your Mac’s video engine, so the rest of the Mac" : "your NVIDIA graphics card, so the rest of the PC"} stays free.`
    : `No usable ${mac ? "video engine" : "NVIDIA card"} was found, so converting runs on the processor, limited to a quarter of it.`;
});

/* Sites tried with real links. The search covers everything the downloader knows. */
const TRIED = [
  ["Video", "YouTube, BiliBili, BiliBili (China), Dailymotion, Twitch, Kick, Rumble, Odysee, BitChute, TED, Streamable, Internet Archive, Niconico, OK.ru, VK, Rutube, Tubi, Wikimedia Commons, PeerTube"],
  ["Social", "TikTok, Facebook, X, Instagram, Pinterest, Coub"],
  ["Sound", "SoundCloud, Bandcamp, Mixcloud, Audius, hearthis.at, Jamendo, Apple Podcasts"],
];
const LIMITS = [
  ["Only for signed-in members", "Vimeo, Reddit and some Instagram posts. Framekeep signs in to YouTube and BiliBili only."],
  ["Copy-protected", "Spotify, Deezer, Netflix and most films on Tubi can’t be downloaded."],
];
let known = null;

function drawSites() {
  const query = $("site-search").value.trim().toLowerCase();
  const names = (items) => make("ul", {}, ...items.map((textContent) => make("li", { textContent, title: textContent })));
  if (!query) {
    $("site-list").replaceChildren(
      ...TRIED.flatMap(([heading, items]) => [make("h3", { textContent: heading }), names(items.split(", "))]),
      make("h3", { textContent: "Many more" }), make("p", { textContent: known ? `The downloader knows ${known.length.toLocaleString()} sites. Search to check one, or just try its link.` : "Counting the sites…" }),
      ...LIMITS.flatMap(([heading, textContent]) => [make("h3", { textContent: heading }), make("p", { textContent })]));
    return;
  }
  const all = [...new Map([...TRIED.flatMap(([, items]) => items.split(", ")), ...known ?? []].map((n) => [n.toLowerCase(), n])).values()];
  const found = all.filter((n) => n.toLowerCase().includes(query)).slice(0, 60);
  $("site-list").replaceChildren(found.length ? names(found)
    : make("p", { textContent: `“${$("site-search").value.trim()}” isn’t on the list. Its link may still work, as many sites use a common player.` }));
}

const openSites = attempt(async () => {
  drawSites();
  $("site-search").focus();
  known ??= await ask("sites");
  drawSites();
});

$("link-form").addEventListener("submit", (e) => { e.preventDefault(); lookUp($("link").value); });
$("link").addEventListener("paste", () => setTimeout(() => lookUp($("link").value)));
$("link").addEventListener("focus", () => $("link").select());
const paste = attempt(async () => {
  const text = await ask("clipboard");
  if (!text) return toast("The clipboard has no text. Copy a video link first.");
  await lookUp(text);
});
const LINK = /https?:\/\/[^\s<>"]+|^[\w-]+(\.[\w-]+)+(:\d+)?([/?#]\S*)?$/i; // a link, or a message with one in it
addEventListener("paste", (e) => { // anywhere in the window, without clicking the link box first
  const text = e.clipboardData.getData("text").trim();
  if (document.querySelector("dialog[open]") || !LINK.test(text)) return;
  if (e.target.id === "site-search" && /^https?:/i.test(text)) e.preventDefault(); // a whole link isn't a site's name
  else if (e.target.closest?.("input:not([type=radio]):not([type=range])")) return;
  lookUp(text);
});
for (const button of document.querySelectorAll(".side [data-page]")) button.addEventListener("click", () => openPage(button.dataset.page));
$("back").addEventListener("click", () => {
  lookup++; // as in show
  if (listing && view !== "listing") return showListing();
  listing = null;
  show("queue");
});
$("search").addEventListener("input", listTracks);
document.querySelectorAll("#kind input, #looks input").forEach((i) => i.addEventListener("change", drawChoices));
$("download").addEventListener("click", attempt(async () => {
  const sound = chosen("kind") === "sound";
  $("download").disabled = true;
  try {
    await ask("download", video.id, track?.key ?? null, Number(chosen("quality") ?? 0), chosen("size"), chosen("position"), sound);
    if (track && !sound) Object.assign(settings, { language: track.key.split("-")[0], kind: track.kind });
    await refresh();
    if (listing) showListing(); else show("queue"); // where the next one is picked, or where this one can be seen
    $("queue").scrollTop = 0;
  } finally { $("download").disabled = false; }
}));
for (const [id, command] of [["job-play", "play"], ["job-stop", "cancel"], ["job-folder", "show_in_folder"]]) $(id).addEventListener("click", () => act(command, picked()));
for (const [id, way, other] of [["job-back", -1, "job-on"], ["job-on", 1, "job-back"]]) $(id).addEventListener("click", () => {
  pickJob(beside(way).id);
  $("job-said").textContent = `${picked().title}, ${status(picked())}`;
  if ($(id).disabled) $(other).focus();
});
$("job-list").addEventListener("click", () => openDownloads("queue"));
addEventListener("keydown", (e) => {
  if ($("queue").hidden || e.target.matches("input") || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
  e.preventDefault();
  const next = beside(e.key === "ArrowUp" ? -1 : 1);
  if (!next) return;
  pickJob(next.id);
  if (e.target.closest(".row")) $("jobs").querySelector("[aria-current] button")?.focus();
});
$("change-folder").addEventListener("click", attempt(async () => {
  settings.folder = await ask("choose_folder");
  drawFolder();
}));
$("see-sites").addEventListener("click", () => openPage("sites"));
$("site-search").addEventListener("input", drawSites);
$("account-button").addEventListener("click", attempt(async () => {
  if (!state.signed_in[page]) return signIn(page);
  await ask("sign_out", page);
  await refresh();
}));
$("usual").addEventListener("change", attempt(async () => { settings.quality = await ask("set_usual_quality", Number($("usual").value)); }));
$("update").addEventListener("click", async () => {
  $("update").disabled = true;
  $("downloader-text").textContent = "Updating…";
  try { $("downloader-text").textContent = `Up to date. Version ${await ask("update_downloader")}.`; known = null; }
  catch (e) { $("downloader-text").textContent = e.message; }
  $("update").disabled = false;
});
const UPDATE_STEPS = {
  looking: () => "Looking for a newer version…",
  downloading: (u) => `Getting version ${u.version}, ${Math.floor(u.progress * 100)}%`,
  ready: (u) => `Version ${u.version} is here. It goes in once your downloads are done.`,
  installing: (u) => `Putting version ${u.version} in. Framekeep closes and opens again.`,
};
$("look-for-updates").addEventListener("click", async () => {
  const said = $("app-text"), tell = (text) => { if (said.textContent !== text) said.textContent = text; };
  $("look-for-updates").disabled = true;
  tell(UPDATE_STEPS.looking());
  let working = true;
  const watch = setInterval(async () => {
    const { update } = await ask("state").catch(() => ({}));
    if (working && update) tell(UPDATE_STEPS[update.step](update));
  }, 400);
  let answer;
  try {
    const version = await ask("update_app");
    answer = version ? UPDATE_STEPS.installing({ version }) : `Version ${appVersion} is the newest.`;
  } catch (e) { answer = e.message; }
  working = false;
  clearInterval(watch);
  tell(answer);
  $("look-for-updates").disabled = false;
});

function drawFolder() {
  $("folder").textContent = settings.folder.split(mac ? "/" : "\\").filter(Boolean).at(-1);
  $("change-folder").title = settings.folder;
  editor.drawFolder();
}

addEventListener("DOMContentLoaded", attempt(async () => { // once editor.js is here too
  drawPage();
  lightWith(dusk, 1);
  ({ settings, mac, app_version: appVersion } = await ask("start"));
  $("app-text").textContent = `Version ${appVersion}.`;
  document.documentElement.classList.toggle("mac", mac);
  $("usual").replaceChildren(...[2160, 1440, 1080, 720, 480, 360].map((h) => new Option(qualityName(h), h)));
  drawFolder();
  for (const name of ["size", "position"]) document.querySelector(`[name=${name}][value=${settings[name]}]`).checked = true;
  await refresh();
  $("link").focus();
}));
