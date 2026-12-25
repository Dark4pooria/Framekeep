"use strict";
/* The downloads: the list, what the picked one is doing, and how fast it all goes. */
let selected = null, newest = 0, shown = "all", leaf = "progress", folded = false; // selected: what the tools and the pane are about
let facts = { free: null, videos: 0 };

const percent = (part) => `${Math.floor(part * 100)}%`;
const megabytes = (n) => (n / 1e6).toFixed(1);
const pace = (n) => (n ? `${megabytes(n)} MB/s` : "");
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
function amount(got, size) { // in the unit of the whole, so that the two can be compared
  if (!size) return bytes(got);
  return size >= 1e9 ? `${(got / 1e9).toFixed(1)} of ${bytes(size)}` : `${Math.round(got / 1e6)} of ${bytes(size)}`;
}
function duration(seconds) {
  const s = Math.max(1, Math.round(seconds));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor(s / 60) % 60}m`;
}
const sum = (numbers) => numbers.reduce((a, b) => a + b, 0);
const gotOf = (job) => sum((job.parts ?? []).map((part) => part.got));
const sizeOf = (job) => ((job.parts ?? []).every((part) => part.size) ? sum((job.parts ?? []).map((part) => part.size)) : 0);
const subtitled = (job) => Boolean(job.language && !job.sound_only);
const madeOf = (job) => `${clock((job.progress ?? 0) * job.length)} of ${clock(job.length)}`;

/* What it's doing, in a word or two: the picture for it, the words and their colour */
function stateOf(job) {
  switch (job.state) {
    case "waiting": return ["waiting", "Waiting", ""];
    case "downloading": return job.held ? ["waiting", `Waiting for ${job.site_name}`, "video"]
      : subtitled(job) && !job.has_subtitles ? ["subtitles", "Getting subtitles", "words"] : ["coming", "Downloading", "video"];
    case "ready": return ["waiting", "Next in line", ""];
    case "burning": return job.edited ? ["file", "Saving", "file"] : subtitled(job) ? ["subtitles", "Adding subtitles", "words"]
      : ["file", job.sound_only ? "Making the MP3" : job.converting ? "Converting" : "Saving", "file"];
    case "done": return ["saved", "Saved", "good"];
    case "cancelled": return ["cancelled", "Cancelled", ""];
    default: return ["trouble", "Not saved", "alert"];
  }
}
const qualityOf = (job) => (job.sound_only ? "MP3" : qualityName(job.quality));
const subtitlesOf = (job) => (subtitled(job) ? job.language : "None");

/* What can be done with it */
const FILTERS = [["all", "All", () => true], ["active", "In progress", (job) => job.state === "downloading" || job.state === "burning"], ["waiting", "Waiting", (job) => job.state === "waiting" || job.state === "ready"],
  ["saved", "Saved", (job) => job.state === "done"], ["stopped", "Stopped", (job) => job.state === "failed" || job.state === "cancelled"]];
const NONE = { active: "Nothing is in progress.", waiting: "Nothing is waiting.", saved: "Nothing is saved yet.", stopped: "Nothing was stopped." };
const isActive = (job) => ACTIVE.has(job.state);
const canRetry = (job) => job.state === "failed" || job.state === "cancelled";
const ACTIONS = {
  play: ["play", "Play", (job) => job.state === "done"],
  edit: ["scissors", "Edit", (job) => job.state === "done" && !job.sound_only],
  show_in_folder: ["folder", "Show in folder", (job) => job.state === "done"],
  retry: ["again", "Try again", canRetry],
  cancel: ["stop", "Stop", isActive],
  remove: ["delete", "Remove from the list", (job) => !isActive(job)],
};
const TOOLS = { "job-play": "play", "job-stop": "cancel", "job-again": "retry", "job-edit": "edit", "job-folder": "show_in_folder", "job-remove": "remove" };

const act = attempt(async (command, job) => {
  if (command === "sign_in") return signIn(job.site);
  if (command === "edit") return editor.openJob(job.id);
  await ask(command, job.id);
  await refresh();
});
function jobMenu(id, x, y, from) {
  pickJob(id);
  const job = picked(), can = (...commands) => commands.filter((command) => ACTIONS[command][2](job)).map((command) => ({ icon: ACTIONS[command][0], label: ACTIONS[command][1], run: () => act(command, job) }));
  const groups = [[...(job.error_code === "signin" ? [{ icon: job.site, label: `Sign in to ${ACCOUNTS[job.site]}`, run: () => act("sign_in", job) }] : []), ...can("play", "edit", "show_in_folder", "retry", "cancel")],
    job.link ? [{ icon: "link", label: "Copy the link", run: () => { menu.copy(job.link); toast("The link is copied."); } }] : [], can("remove")].filter((group) => group.length);
  menu.open(groups.flatMap((group, i) => (i ? [null, ...group] : group)), x, y, from);
}

/* The list */
function makeRow(job) {
  const tell = (className) => make("span", { className });
  const row = make("li", {}, make("div", { className: "name" }, make("div", { className: "still" }, ...["latent", "arrived", "finished"].map((className) => make("img", { className, alt: "" }))),
    make("div", {}, make("h3", { textContent: job.title, title: job.title }), make("small"))),
  make("span", { className: "quality", textContent: qualityOf(job) }), make("span", { className: `language${subtitled(job) ? "" : " none"}`, textContent: subtitlesOf(job), title: subtitled(job) ? job.language : "" }),
  make("div", { className: "state" }), make("div", { className: "amount" }, make("p", {}, make("b"), make("span")), make("i", { className: "track" })), tell("pace speed"), tell("pace left"));
  const more = make("button", { type: "button", className: "act", title: "More", ariaLabel: `More for ${job.title}`, ariaHasPopup: "menu" }, icon("dots"));
  more.addEventListener("click", () => { const box = more.getBoundingClientRect(); jobMenu(job.id, box.right - 224, box.bottom + 2, more); });
  row.append(more);
  row.dataset.id = job.id;
  row.addEventListener("click", (e) => { if (!e.target.closest("button")) pickJob(job.id); });
  row.addEventListener("focusin", () => { if (selected !== job.id) { selected = job.id; drawJobs(); } }); // without scrolling, which would move the button away from the mouse
  row.addEventListener("dblclick", (e) => { if (!e.target.closest("button") && picked()?.state === "done") act("play", picked()); });
  return row;
}
function say(el, text) { if (el.textContent !== text) el.textContent = text; }
function develop(frame, job) { // dark, then grey as it downloads, then in colour as it's finished
  const picture = pictures.get(job.video_id) ?? blankPicture(), past = ["ready", "burning", "done"].includes(job.state);
  if (frame.firstElementChild.src !== picture) frame.querySelectorAll("img").forEach((img) => { img.src = picture; });
  frame.style.setProperty("--arrived", past ? 1 : job.state === "downloading" ? job.progress ?? 0 : 0);
  frame.style.setProperty("--finished", job.state === "done" ? 1 : job.state === "burning" ? job.progress ?? 0 : 0);
}
function fillRow(row, job) {
  const active = isActive(job), working = job.state === "downloading" || job.state === "burning", part = job.state === "done" ? 1 : active ? job.progress ?? 0 : 0;
  develop(row.querySelector(".still"), job);
  const about = job.state === "failed" ? job.error : listed(job.edited ? "Your edit" : job.site_name, job.length && clock(job.length)), small = row.querySelector("small");
  if (small.textContent !== about) { small.textContent = about; small.title = job.state === "failed" ? about : ""; }
  const [sign, words, tone] = stateOf(job), state = row.querySelector(".state");
  if (state.dataset.words !== words) {
    state.dataset.words = state.title = words;
    state.className = `state tone-${tone || "none"}`;
    state.replaceChildren(icon(sign), make("span", { textContent: words }));
  }
  say(row.querySelector(".amount b"), working && job.progress != null ? percent(job.progress) : "");
  say(row.querySelector(".amount span"), job.state === "done" ? (job.size ? bytes(job.size) : "") : job.state === "downloading" ? (gotOf(job) ? amount(gotOf(job), sizeOf(job)) : "") : job.state === "burning" && job.length ? madeOf(job) : "");
  row.querySelector(".track").style.setProperty("--part", part);
  row.querySelector(".track").style.setProperty("--tone", job.state === "done" ? "" : `var(--${tone === "words" ? "words-on" : tone || "video"})`);
  if (active) {
    say(row.querySelector(".speed"), job.state === "downloading" ? pace(job.speed) : "");
    say(row.querySelector(".left"), working && job.left != null ? duration(job.left) : "");
  }
  const key = `${job.state} ${job.error_code}`;
  if (row.dataset.key === key) return; // buttons stay in place while progress updates
  row.dataset.key = key;
  row.className = `row ${job.state}`;
  row.querySelector(".acts")?.remove();
  for (const cell of row.querySelectorAll(".pace")) cell.hidden = !active;
  if (active) return;
  const button = (className, label, command, inside) => {
    const el = make("button", { type: "button", className, title: label, ariaLabel: `${label}: ${job.title}` }, inside);
    el.addEventListener("click", () => act(command, job));
    return el;
  };
  row.lastElementChild.before(make("div", { className: "acts" }, ...(job.error_code === "signin" ? [button("button go", "Sign in", "sign_in", "Sign in")] : []),
    ...["play", "edit", "show_in_folder", "retry"].filter((command) => ACTIONS[command][2](job)).map((command) => button("act", ACTIONS[command][1], command, icon(ACTIONS[command][0])))));
}

function drawJobs() {
  const list = $("jobs"), seen = new Set(), wanted = FILTERS.find(([key]) => key === shown)[2];
  for (const job of state.jobs) { // oldest first, each added in front, so the newest leads
    seen.add(String(job.id));
    let row = list.querySelector(`[data-id="${job.id}"]`);
    if (!row) list.prepend(row = makeRow(job));
    if (job.id === selected) row.setAttribute("aria-current", "true"); else row.removeAttribute("aria-current");
    row.hidden = !wanted(job);
    fillRow(row, job);
  }
  for (const row of [...list.children]) if (!seen.has(row.dataset.id)) row.remove();
  if (page === "downloads" && view === "queue" && $("queue").hidden === state.jobs.length > 0) drawPage();
  drawFilters();
  drawTools();
  drawDetails();
  drawGauge();
}

function drawFilters() {
  const size = sum(state.jobs.map((job) => (job.state === "done" ? job.size : 0))), active = state.jobs.filter(FILTERS[1][2]).length;
  say($("queue-sum"), listed(plural(state.jobs.length, "video"), active && `${active} in progress`, size && `${bytes(size)} saved`));
  if (!$("filters").children.length) $("filters").append(...FILTERS.map(([key, label]) => {
    const button = make("button", { type: "button" }, label, make("i"));
    button.dataset.show = key;
    button.addEventListener("click", () => { shown = key; drawJobs(); });
    return button;
  }));
  FILTERS.forEach(([key, , fits], i) => {
    const button = $("filters").children[i];
    button.setAttribute("aria-pressed", key === shown);
    say(button.lastElementChild, String(state.jobs.filter(fits).length));
  });
  $("none-here").hidden = visible().length > 0;
  say($("none-here"), NONE[shown] ?? "");
}

/* The tools in the bar are about the picked download, which is the newest until another is clicked */
const picked = () => state.jobs.find((job) => job.id === selected);
const visible = () => state.jobs.filter(FILTERS.find(([key]) => key === shown)[2]).reverse(); // as on screen, the newest first
function pickJob(id) {
  selected = id;
  drawJobs();
  $("jobs").querySelector("[aria-current]")?.scrollIntoView({ block: "nearest" });
}
function drawTools() {
  const job = picked();
  for (const [id, command] of Object.entries(TOOLS)) {
    const label = ACTIONS[command][1];
    $(id).disabled = !job || !ACTIONS[command][2](job);
    $(id).ariaLabel = job ? `${label}: ${job.title}` : label;
  }
}

/* The pane below the list: every step of the picked download, its speed so far, and where it went */
function lanesOf(job) { // [kind, icon, name, how far, words]
  if (job.edited) return [["file", "file", "Save as MP4", job.state === "done" ? 1 : job.progress ?? 0, job.state === "done" ? bytes(job.size) : job.state === "burning" ? madeOf(job) : "Next"]];
  const past = ["ready", "burning", "done"].includes(job.state), burning = job.state === "burning", done = job.state === "done", kinds = (job.parts ?? []).map((part) => part.kind);
  const lanes = (kinds.length ? kinds : job.sound_only ? ["sound"] : ["video", "sound"]).map((kind) => {
    const { part, got, size } = job.parts?.find((other) => other.kind === kind) ?? { part: 0, got: 0, size: 0 }, whole = past || part >= 1;
    return [kind === "sound" ? "sound" : "video", kind === "sound" ? "sound" : "film", { video: "Video", sound: "Sound", both: "Video and sound" }[kind], whole ? 1 : part,
      whole ? listed(got && bytes(got), "done") : got ? amount(got, size) : "Next"];
  });
  const share = job.progress ?? 0, ending = job.sound_only ? "Save as MP3" : "Save as MP4";
  if (subtitled(job)) {
    lanes.push(["words", "subtitles", `${job.language} subtitles`, done ? 1 : burning ? share : 0, done ? "Added" : burning ? madeOf(job) : job.has_subtitles ? "Ready" : job.state === "downloading" ? "Getting them" : "Next"]);
    lanes.push(["file", "file", ending, done ? 1 : 0, done ? bytes(job.size) : burning && share >= 0.999 ? "Finishing" : "Next"]);
  } else lanes.push(["file", "file", ending, done ? 1 : burning ? share : 0, done ? bytes(job.size) : burning ? percent(share) : "Next"]);
  return lanes;
}
function fillTiles(list, tiles) {
  const key = tiles.map(([name]) => name).join();
  if (list.dataset.key !== key) {
    list.dataset.key = key;
    list.replaceChildren(...tiles.map(([name]) => make("div", {}, make("dt", { textContent: name }), make("dd"))));
  }
  tiles.forEach(([, value], i) => { const el = list.children[i].lastElementChild; if (el.textContent !== value) el.textContent = el.title = value; });
}
function drawDetails() {
  const job = picked();
  $("details").hidden = !job;
  if (!job) return;
  $("details").classList.toggle("folded", folded);
  $("details-body").hidden = folded;
  $("details-fold").ariaLabel = $("details-fold").title = folded ? "Show the details" : "Hide the details";
  $("details-fold").setAttribute("aria-expanded", !folded);
  for (const name of ["progress", "speed", "info"]) {
    $(`leaf-${name}`).setAttribute("aria-selected", leaf === name);
    $(`leaf-${name}`).tabIndex = leaf === name ? 0 : -1;
    $(`sheet-${name}`).hidden = leaf !== name;
  }
  const lanes = lanesOf(job), behind = lanes.filter(([, , , part]) => part >= 1).length;
  say($("picked-name"), job.title);
  say($("picked-step"), isActive(job) && lanes.length > 1 ? `Step ${Math.min(behind + 1, lanes.length)} of ${lanes.length}` : "");
  if (folded) return;
  if (leaf === "progress") drawProgress(job, lanes);
  else if (leaf === "speed") drawSpeed(job);
  else drawInfo(job);
}
function drawProgress(job, lanes) {
  develop($("developing"), job);
  $("developing-caption").hidden = !subtitled(job);
  $("developing-caption").classList.toggle("at-top", job.position === "top");
  $("developing").style.setProperty("--share", SHARE[job.text_size] ?? SHARE.medium);
  const stopped = canRetry(job);
  $("steps").hidden = stopped;
  $("trouble").hidden = !stopped;
  if (stopped) {
    say($("trouble-text"), job.state === "failed" ? job.error || "It couldn’t be saved." : "You stopped this one. Nothing of it was kept.");
    $("trouble-action").textContent = job.error_code === "signin" ? `Sign in to ${ACCOUNTS[job.site]}` : "Try again";
    $("trouble-action").onclick = () => act(job.error_code === "signin" ? "sign_in" : "retry", job);
  } else {
    const key = lanes.map(([, , name]) => name).join(), current = isActive(job) ? lanes.findLastIndex(([, , , part]) => part > 0 && part < 1) : -1;
    if ($("steps").dataset.key !== key) {
      $("steps").dataset.key = key;
      $("steps").replaceChildren(...lanes.map(([, sign, name]) => make("li", {}, icon(sign), make("span", { textContent: name, title: name }), make("i", { className: "track" }), make("span"))));
    }
    lanes.forEach(([kind, , , part, words], i) => {
      const el = $("steps").children[i];
      el.className = `step ${kind}${i === current ? " at" : ""}${part || words === "Ready" ? "" : " ahead"}`;
      el.querySelector(".track").style.setProperty("--part", part);
      say(el.lastElementChild, words);
    });
  }
  const engine = stopped ? "" : job.gpu ? (mac ? "Video engine" : "Graphics card") : job.gpu === false ? "Processor" : "";
  fillTiles($("tiles"), [job.state === "done" ? ["Size", bytes(job.size)] : isActive(job) ? ["Time left", job.left != null ? duration(job.left) : "–"] : ["Length", job.length ? clock(job.length) : "–"], ["Quality", qualityOf(job)],
    !job.edited ? ["Subtitles", subtitlesOf(job)] : stopped ? ["Site", "Your edit"] : ["Length", clock(job.length)], engine ? [job.state === "done" ? "Converted on" : "Converting on", engine] : ["Saved as", job.sound_only ? "MP3" : "MP4"]]);
}

/* Speed: what was measured since each download began. A long one keeps every second reading, so it never grows past 400. */
const speeds = new Map(), all = { log: [], peak: 0, now: 0 };
function measure() {
  const time = performance.now() / 1000;
  for (const job of state.jobs) {
    if (job.state !== "downloading") continue;
    let of = speeds.get(job.id);
    if (!of || of.over) speeds.set(job.id, of = { log: [], peak: 0, total: 0, count: 0 }); // a new one, or another try
    of.log.push([time, job.speed ?? 0]);
    of.peak = Math.max(of.peak, job.speed ?? 0);
    if (job.speed) { of.total += job.speed; of.count++; } // apart from the log, which thins out what's long ago
    if (of.log.length > 400) of.log = of.log.filter((_, i) => i % 2 === 0); // the first and the last of 401 stay
  }
  for (const [id, of] of speeds) {
    const job = state.jobs.find((other) => other.id === id);
    if (!job) speeds.delete(id); else if (job.state !== "downloading") of.over = true;
  }
  all.now = sum(state.jobs.map((job) => (job.state === "downloading" ? job.speed ?? 0 : 0)));
  all.peak = Math.max(all.peak, all.now);
  if (all.now || all.log.at(-1)?.[1]) all.log.push([time, all.now]);
  if (all.log.length > 60) all.log.shift();
}
function drawGraph(svg, log, peak, height) {
  const [start, end] = [log[0]?.[0] ?? 0, log.at(-1)?.[0] ?? 1], points = log.map(([time, speed]) => [((time - start) / (end - start || 1)) * 100, height - (speed / (peak || 1)) * height * 0.94]);
  let line = "";
  if (points.length > 1) {
    line = `M${points[0].map((n) => n.toFixed(2))}`;
    for (let i = 1; i < points.length; i++) {
      const [before, after] = [points[i - 1], points[i]], middle = ((before[0] + after[0]) / 2).toFixed(2);
      line += `C${middle},${before[1].toFixed(2)} ${middle},${after[1].toFixed(2)} ${after.map((n) => n.toFixed(2))}`;
    }
  }
  svg.querySelector(".edge").setAttribute("d", line);
  svg.querySelector(".area").setAttribute("d", line && `${line}L100,${height}L0,${height}Z`);
}
function drawSpeed(job) {
  const { log = [], peak = 0, total = 0, count = 0 } = speeds.get(job.id) ?? {}, spent = log.length > 1 ? log.at(-1)[0] - log[0][0] : 0, some = log.length > 2 && peak > 0;
  drawGraph($("speed-graph"), some ? log : [], peak / 0.94, 100);
  say($("speed-none"), some ? "" : job.edited ? "An edit is made on this computer, so nothing is downloaded." : isActive(job) && !["ready", "burning"].includes(job.state) ? "The speed shows here once the download is going." : "This one was too quick to measure.");
  say($("speed-top"), some ? pace(peak) : "");
  say($("speed-from"), some ? "0:00" : "");
  say($("speed-to"), some ? clock(spent) : "");
  fillTiles($("speed-tiles"), [["Now", job.state === "downloading" && job.speed ? pace(job.speed) : "–"], ["Average", count ? pace(total / count) : "–"], ["Fastest", peak ? pace(peak) : "–"], ["Downloaded", gotOf(job) ? bytes(gotOf(job)) : "–"]]);
}
function drawInfo(job) {
  const lines = [["Name", job.title], ["Site", job.edited ? "Your edit" : job.site_name], ["Length", job.length ? clock(job.length) : ""], ["Link", job.link], ["Quality", qualityOf(job)], ["Subtitles", job.edited ? "" : subtitlesOf(job)],
    ["Size", job.size ? bytes(job.size) : ""], ["File", job.file], ["Folder", job.folder]].filter(([, value]) => value), key = JSON.stringify(lines);
  if ($("info").dataset.key === key) return; // or what's being selected in it would let go
  $("info").dataset.key = key;
  $("info").replaceChildren(...lines.map(([name, value]) => make("div", {}, make("dt", { textContent: name }), make("dd", { textContent: value, title: value }))));
}

/* The speed card in the sidebar, and the line along the bottom */
function drawGauge() {
  const count = (key) => state.jobs.filter(FILTERS.find(([other]) => other === key)[2]).length, active = state.jobs.filter((job) => job.state === "downloading").length, burning = state.jobs.filter((job) => job.state === "burning");
  say($("gauge-active"), active ? `${active} active` : "Idle");
  $("gauge-active").classList.toggle("idle", !active);
  say($("gauge-now"), megabytes(all.now));
  say($("gauge-waiting"), count("waiting") ? `${count("waiting")} waiting` : "None waiting");
  say($("gauge-peak"), all.peak ? `Peak ${pace(all.peak)}` : "");
  drawGraph($("gauge-graph"), all.log, all.peak, 42);
  say($("status-speed").lastElementChild, `${megabytes(all.now)} MB/s`);
  say($("status-doing"), burning.length ? `${burning.length} ${stateOf(burning[0])[1].toLowerCase().replace("mp3", "MP3")}` : "");
}
let weighed = 0;
async function weigh() { // how much room is left, and how many videos there are
  weighed = performance.now();
  facts = await ask("folder_facts").catch(() => facts);
  $("status-free").hidden = facts.free == null;
  if (facts.free != null) {
    const free = facts.free / (mac ? 1e9 : 2 ** 30); // as each system itself counts
    $("status-free").lastElementChild.textContent = `${free < 10 ? free.toFixed(1) : Math.floor(free).toLocaleString()} GB free`;
    $("status-free").classList.toggle("short", free < 3);
  }
  $("video-count").textContent = facts.videos || "";
}

async function refresh() {
  clearTimeout(timer);
  const news = await ask("state"), before = visible(), was = before.indexOf(picked()), saved = (jobs) => jobs.filter((job) => job.state === "done").length, more = saved(news.jobs) !== saved(state.jobs);
  state = news;
  const last = state.jobs.at(-1)?.id ?? 0;
  if (last > newest) {
    selected = newest = last;
    shown = "all";
    $("jobs").parentElement.scrollTop = 0;
  } else if (!picked()) selected = (visible()[Math.min(was, visible().length - 1)] ?? state.jobs.at(-1))?.id ?? null; // it's gone: the one that took its place
  measure();
  drawJobs();
  drawAccounts();
  editor.follow(state.jobs);
  const active = state.jobs.some(isActive);
  if (more || (active && performance.now() - weighed > 15000)) weigh();
  // Only keep checking while something can change, so an idle app uses no CPU.
  if (active) { clearTimeout(timer); timer = setTimeout(attempt(refresh), 400); }
}

for (const [id, command] of Object.entries(TOOLS)) $(id).addEventListener("click", () => act(command, picked()));
$("details-fold").addEventListener("click", () => { folded = !folded; drawDetails(); });
const LEAVES = ["progress", "speed", "info"];
for (const name of LEAVES) $(`leaf-${name}`).addEventListener("click", () => { leaf = name; folded = false; drawDetails(); });
document.querySelector(".leaves").addEventListener("keydown", (e) => {
  const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  if (!step) return;
  e.preventDefault();
  leaf = LEAVES[(LEAVES.indexOf(leaf) + step + LEAVES.length) % LEAVES.length];
  drawDetails();
  $(`leaf-${leaf}`).focus();
});
addEventListener("keydown", (e) => {
  if ($("queue").hidden || e.target.matches("input") || (e.key !== "ArrowUp" && e.key !== "ArrowDown")) return;
  e.preventDefault();
  const rows = visible(), next = rows[rows.indexOf(picked()) + (e.key === "ArrowUp" ? -1 : 1)];
  if (!next) return;
  pickJob(next.id);
  $("job-said").textContent = `${next.title}, ${stateOf(next)[1]}`;
  if (e.target.closest(".row")) $("jobs").querySelector("[aria-current] button")?.focus();
});
