"use strict";
/* The editor: one row of clips that always touch, so there are never gaps to close. A clip is a stretch of a
   video, which itself is never changed. What's drawn glides to where it belongs after every edit. */
const editor = (() => {
  const PAD = 28, GAP = 3, FILM = 70, WAVE = 56, RULER = 28; // pixels; the heights are also in editor.css
  const CLOSEST = 320, SHORTEST = 0.08, LOUDEST = 4, SNAP = 8;
  const PLAIN = "#b4b4b4", FADES = [[0, "Off"], [0.5, "½ s"], [1, "1 s"], [2, "2 s"]];
  const lane = $("lane"), film = $("film"), ruler = $("ruler");
  const isMac = /Mac/.test(navigator.platform), CTRL = isMac ? "⌘" : "Ctrl+";
  const clamp = (n, low, high) => Math.min(high, Math.max(low, n));

  const sources = new Map(); // ID -> what the app says of it, plus its sheet of pictures, peaks and tint
  let clips = [], title = "", named = false, picked = null, section = null, time = 0, lastKey = 0;
  let past = [], future = [], touched = false, loading = null;
  let open = false, job = null, opening = 0;

  /* Time */
  const span = (clip) => clip.end - clip.start;
  const placeOf = (i) => clips.slice(0, i).reduce((sum, clip) => sum + span(clip), 0);
  const total = () => placeOf(clips.length);
  const sourceOf = (clip) => sources.get(clip.source);
  const toFrame = (clip, seconds) => { const { fps } = sourceOf(clip); return Math.round(seconds * fps) / fps; };
  function at(t) { // the clip at a moment, where it begins and how far into it that is
    let place = 0;
    for (let i = 0; i < clips.length; i++) {
      const length = span(clips[i]);
      if (t < place + length - 1e-6 || i === clips.length - 1) return { i, clip: clips[i], place, into: clamp(t - place, 0, length) };
      place += length;
    }
    return null;
  }
  const exact = (s) => { const hundredths = Math.round(s * 100); return `${clock(hundredths / 100)}.${String(hundredths % 100).padStart(2, "0")}`; };
  const roughly = (s) => (s < 60 ? `${(Math.round(s * 10) / 10).toFixed(1)} s` : clock(s));

  function mainSource() { // the one on screen the longest; the others are fitted to it (engine/editing.py)
    const lengths = new Map();
    for (const clip of clips) lengths.set(clip.source, (lengths.get(clip.source) ?? 0) + span(clip));
    return sources.get([...lengths].reduce((a, b) => (b[1] > a[1] ? b : a))[0]);
  }

  /* Changing things, with a way back */
  const snapshot = () => ({ clips, picked, time });
  function remember(before) { past.push(before); if (past.length > 300) past.shift(); future = []; touched = true; }
  function edit(work, { still = false } = {}) {
    const before = snapshot();
    work();
    if (clips === before.clips) return false;
    remember(before);
    settle(still);
    return true;
  }
  function adjust(work) { // the sound: nothing moves, so it can go on playing
    const before = snapshot();
    work();
    if (clips.every((clip, i) => clip === before.clips[i])) return;
    remember(before);
    drawAll();
    keep();
  }
  function travel(from, to) {
    if (!from.length) return;
    to.push(snapshot());
    ({ clips, picked, time } = from.pop());
    section = null;
    touched = true;
    settle();
  }
  function settle(still = false) { // everything that follows from different clips
    if (playing) pause();
    if (!clips.some((clip) => clip.key === picked)) picked = null;
    rescale();
    if (!still) glide();
    seek(time);
    drawAll();
    keep();
  }

  let keeping = 0;
  function keep() { // so that the timeline is still there after a crash
    clearTimeout(keeping);
    keeping = setTimeout(() => { ask("keep_edit", plain(), named ? title : "").catch(() => {}); }, 700);
  }
  const plain = () => clips.map(({ key, ...clip }) => clip);

  /* Cutting */
  function splitAt(t) {
    const found = at(t);
    if (!found) return null;
    const { i, clip, into } = found, cut = toFrame(clip, clip.start + into);
    if (cut - clip.start < SHORTEST || clip.end - cut < SHORTEST) return null;
    const right = { ...clip, key: ++lastKey, start: cut, fade_in: 0 };
    clips = [...clips.slice(0, i), { ...clip, end: cut, fade_out: 0 }, right, ...clips.slice(i + 1)];
    return right;
  }
  function split() {
    if (section) return edit(() => { const { from, to } = section; section = null; splitAt(to); picked = splitAt(from)?.key ?? null; }, { still: true });
    const done = edit(() => {
      const right = splitAt(time);
      if (right) { picked = right.key; time = placeOf(clips.indexOf(right)); } // cuts fall between two frames, and the line with them
    }, { still: true });
    if (!done) toast("Move the white line to where you want the cut, then press Split.");
  }
  function cutSection(keepOnly) {
    const { from, to } = section, before = snapshot();
    splitAt(to);
    splitAt(from);
    rescale();
    place(); // the new pieces are where they were, and the rest closes up from there
    let start = 0, seam = 0;
    clips = clips.filter((clip) => {
      const middle = start + span(clip) / 2;
      start += span(clip);
      if (middle < from) seam = start;
      return (middle > from && middle < to) === keepOnly;
    });
    section = null;
    picked = null;
    time = keepOnly ? 0 : seam;
    remember(before);
    settle();
  }
  function remove() {
    if (section) return cutSection(false);
    const i = clips.findIndex((clip) => clip.key === picked);
    if (i < 0) return toast("Click the clip you want to delete, or select a section of it first.");
    const start = placeOf(i);
    edit(() => { clips = clips.filter((clip) => clip.key !== picked); time = start; picked = null; });
  }
  function move(key, to) { // `to` counts the places between clips
    const from = clips.findIndex((clip) => clip.key === key);
    if (to === from || to === from + 1) return;
    edit(() => {
      const clip = clips[from], rest = clips.filter((other) => other !== clip);
      rest.splice(to > from ? to - 1 : to, 0, clip);
      clips = rest;
      picked = key;
      time = placeOf(clips.indexOf(clip));
    });
  }

  /* Videos coming in */
  function adopt(views) {
    for (const view of views) {
      const source = sources.get(view.id) ?? {}, before = { ...source };
      sources.set(view.id, Object.assign(source, view));
      if (view.stills && !before.stills) loadSheet(source);
      if (view.peaks && !before.peaks) loadPeaks(source);
      if (view.playable && before.playable === false) { forgetDecks(view.id); seek(time); }
    }
  }
  async function loadSheet(source) {
    if (!source.stills?.count) return;
    const sheet = new Image();
    sheet.crossOrigin = "anonymous";
    sheet.src = `${source.address}/stills`;
    await sheet.decode().catch(() => {});
    if (!sheet.naturalWidth) return;
    source.sheet = sheet;
    const tiny = make("canvas", { width: 32, height: 18 });
    tiny.getContext("2d").drawImage(sheet, 0, 0, 32, 18); // the whole video at once
    source.tint = strongestColour(tiny) || PLAIN;
    drawAll();
  }
  async function loadPeaks(source) {
    const answer = await fetch(`${source.address}/peaks`).catch(() => null);
    source.wave = answer?.ok ? new Uint8Array(await answer.arrayBuffer()) : new Uint8Array();
    drawAll();
  }
  let watching = 0;
  const watch = async () => { // the app prepares pictures, sound waves and light copies in the background
    clearTimeout(watching);
    adopt(await ask("open_videos").catch(() => []));
    drawWait();
    if ([...sources.values()].some((source) => !source.settled)) watching = setTimeout(watch, 400);
  };

  function add({ opened, problems }, { alone = false } = {}) {
    if (opened.length) {
      adopt(opened);
      const fresh = opened.map((view) => ({ key: ++lastKey, source: view.id, start: 0, end: view.duration, volume: 1, fade_in: 0, fade_out: 0 }));
      const had = clips.length;
      edit(() => {
        clips = alone ? fresh : [...clips, ...fresh];
        time = alone ? 0 : placeOf(clips.length - fresh.length);
        picked = clips.length > 1 ? fresh[0].key : null;
      });
      section = null;
      if (alone) { title = ""; named = false; }
      if (zoom) { gliding = null; paintTimeline(); reveal(time); } // there's nowhere to scroll to before the new clip is in its place
      watch();
      if (alone && had) toast("Opened as a new edit.", { label: "Bring back the last one", run: () => travel(past, future) });
      else if (had) toast(`Added to the end of your edit.`);
    }
    if (problems.length) toast(problems.join(" "));
  }
  const busy = (work) => attempt(async (...args) => { // opening takes a moment, and shows it
    opening++;
    drawWait();
    try { return await work(...args); } finally { opening--; drawWait(); }
  });
  const choose = busy(async () => add(await ask("choose_videos")));
  // An edit from another day makes room. One that's being worked on gets the video at its end.
  const openWith = (name) => busy(async (id) => { await enter(); add(await ask(name, id), { alone: !touched }); });
  const openJob = openWith("open_finished"), openRecent = openWith("open_recent");

  async function enter() {
    $("link").blur(); // so that the keys are for the editor
    openPage("editor");
    await load();
  }
  const load = () => (loading ??= (async () => {
    const last = await ask("last_edit").catch(() => null);
    if (!last?.clips.length) return;
    adopt(last.opened);
    clips = last.clips.map((clip) => ({ ...clip, key: ++lastKey }));
    named = Boolean(last.name);
    title = last.name;
    settle(true);
    watch();
    if (last.problems.length) toast(last.problems.join(" "));
  })());

  /* What's playing. Two players take turns: while one shows a clip, the other waits at the start of the next. */
  const decks = [$("deck-a"), $("deck-b")].map((el) => ({ el, source: null, want: null, gain: null }));
  let front = decks[0], playing = false, now = 0, sound = null, listening = 1;
  const back = () => decks.find((deck) => deck !== front);

  function aim(deck, clip, seconds) {
    const source = sourceOf(clip);
    if (!source.playable) { release(deck); return; }
    deck.want = clamp(seconds + 0.25 / source.fps, 0, Math.max(0, source.duration - 0.5 / source.fps)); // inside the frame, not on its edge
    deck.ready = false;
    if (deck.source !== source.id) {
      deck.source = source.id;
      deck.el.src = `${source.address}/video`;
    }
    pump(deck);
  }
  function pump(deck) { // one step at a time: while it's still looking for a frame, only the newest wish is kept
    const { el } = deck;
    if (el.readyState < 1 || el.seeking) return;
    if (deck.want !== null && Math.abs(el.currentTime - deck.want) > 0.0005) { const { want } = deck; deck.want = null; el.currentTime = want; return; }
    deck.want = null;
    if (el.readyState < 2 || deck.ready) return;
    deck.ready = true;
    if (deck !== front) return;
    bringForward();
    glow(playing ? 0.25 : 1);
    drawWait();
    if (playing) queueNext();
  }
  function release(deck) {
    deck.source = deck.want = null;
    if (deck.el.hasAttribute("src")) { deck.el.removeAttribute("src"); deck.el.load(); }
    deck.el.classList.remove("on");
  }
  const forgetDecks = (id) => decks.filter((deck) => deck.source === id).forEach(release);
  const bringForward = () => decks.forEach((deck) => deck.el.classList.toggle("on", deck === front));

  function seek(t) {
    time = clamp(t, 0, total());
    const here = at(time);
    if (!here) { decks.forEach(release); return; }
    now = here.i;
    // The very end shows the last frame, not the one after it.
    present(here.clip, here.clip.start + Math.min(here.into, span(here.clip) - 1 / sourceOf(here.clip).fps));
    clearTimeout(seek.later);
    if (!playing) seek.later = setTimeout(queueNext, 300);
  }
  function present(clip, seconds) {
    if (front.source !== clip.source) {
      if (playing) front.el.pause();
      front = back();
      if (playing) start(front);
    }
    aim(front, clip, seconds);
    drawWait();
  }
  function queueNext() { // not before the front one has its picture: until then, the other is still being looked at
    if (!front.ready) return;
    for (let i = now + 1; i < clips.length; i++) {
      if (!follows(clips[i - 1], clips[i])) return aim(back(), clips[i], clips[i].start);
    }
  }
  const follows = (before, after) => before.source === after.source && Math.abs(after.start - before.end) < 0.002;
  const start = (deck) => deck.el.play().catch(() => {});

  function play() {
    if (!clips.length || playing) return;
    if (time >= total() - 0.03) seek(0);
    setUpSound();
    playing = true;
    queueNext();
    start(front);
    drawPlay();
    requestAnimationFrame(tick);
  }
  function pause() {
    playing = false;
    decks.forEach((deck) => deck.el.pause());
    drawPlay();
  }
  function advance() {
    const before = clips[now], next = clips[now + 1];
    if (!next) return false;
    now++;
    if (!follows(before, next)) {
      front.el.pause();
      front = back();
      if (front.source !== next.source) aim(front, next, next.start);
      start(front);
      if (front.ready) { bringForward(); queueNext(); }
    }
    time = placeOf(now);
    return true;
  }
  function beat() {
    const clip = clips[now], { el } = front;
    if (front.source !== clip.source) { // not ready to be shown, so there's nothing to play either
      if (!sourceOf(clip).playable) pause();
      return;
    }
    if (front.want !== null || el.seeking) return;
    if (el.currentTime > clip.end - 0.008 || el.ended) {
      if (!advance()) { pause(); seek(total()); }
    } else time = placeOf(now) + Math.max(0, el.currentTime - clip.start);
    if (front.gain) front.gain.gain.value = playing ? loudnessAt(clips[now], time - placeOf(now)) : 1;
  }
  function tick() {
    if (!playing) return;
    beat();
    drawTime();
    followNeedle();
    drawLevel();
    glow(0.25);
    requestAnimationFrame(tick);
  }
  const loudnessAt = (clip, into) => clip.volume * (clip.fade_in ? clamp(into / clip.fade_in, 0, 1) : 1)
    * (clip.fade_out ? clamp((span(clip) - into) / clip.fade_out, 0, 1) : 1);

  function setUpSound() { // the boost goes past what a player allows by itself, with the peaks held back as in the saved video
    if (!sound) {
      const context = new AudioContext(), limiter = context.createDynamicsCompressor(), meter = context.createAnalyser(), out = context.createGain();
      for (const [name, value] of Object.entries({ threshold: -1, knee: 0, ratio: 20, attack: 0.002, release: 0.06 })) limiter[name].value = value;
      meter.fftSize = 1024;
      limiter.connect(meter).connect(out).connect(context.destination);
      for (const deck of decks) {
        deck.gain = context.createGain();
        context.createMediaElementSource(deck.el).connect(deck.gain).connect(limiter);
      }
      sound = { context, meter, out, readings: new Float32Array(1024), level: 0 };
    }
    sound.out.gain.value = listening ** 2; // how loud half sounds
    if (sound.context.state === "suspended") sound.context.resume();
  }

  for (const deck of decks) {
    for (const event of ["loadedmetadata", "loadeddata", "seeked", "canplay"]) deck.el.addEventListener(event, () => pump(deck));
    deck.el.addEventListener("timeupdate", () => { if (playing && document.hidden) beat(); });
    const cannot = () => { // the window can't play this one after all, so ask for a light copy
      const source = sources.get(deck.source);
      if (!source?.playable || source.copying !== null) return;
      release(deck);
      source.playable = false;
      ask("make_copy", source.id).then(watch, () => {});
    };
    deck.el.addEventListener("error", cannot);
    deck.el.addEventListener("loadeddata", () => { if (!deck.el.videoWidth) cannot(); });
  }

  /* The sidebar takes its colour from the frame on screen, also while it plays */
  let lit = 0;
  function glow(strength) {
    if (!open || !front.el.videoWidth || (strength < 1 && performance.now() - lit < 90)) return;
    lit = performance.now();
    cancelAnimationFrame(fading);
    lightWith(front.el, strength);
  }

  /* Where things are. `drawn` is what's on screen now, on its way to where it belongs. */
  let scale = 20, zoom = 0, trim = null, gliding = null;
  const drawn = new Map(); // clip -> { x, w }
  const fitting = () => Math.min(CLOSEST, Math.max(1, lane.clientWidth - PAD * 2 - 76) / Math.max(total(), 0.1));
  const scaleAt = (z) => fitting() * (CLOSEST / fitting()) ** z;
  function rescale() { // the whole edit keeps fitting. Zoomed in, the scale stays as it is.
    if (zoom) zoom = clamp(Math.log(scale / fitting()) / Math.log(CLOSEST / fitting() || 2), 0, 1) || 0;
    if (!zoom) scale = fitting();
  }
  function targets() {
    const out = new Map();
    let x = 0;
    for (const clip of clips) {
      if (trim?.side === "start" && clip.key === trim.clip.key) x += (clip.start - trim.clip.start) * scale; // the edge stays under the pointer
      out.set(clip.key, { x, w: span(clip) * scale });
      x += span(clip) * scale;
    }
    return out;
  }
  function place() {
    const to = targets(), part = gliding ? clamp((performance.now() - gliding.since) / 280, 0, 1) : 1, eased = 1 - (1 - part) ** 3;
    for (const key of drawn.keys()) if (!to.has(key)) drawn.delete(key);
    for (const [key, { x, w }] of to) {
      const from = gliding?.from.get(key);
      drawn.set(key, from && part < 1 ? { x: from.x + (x - from.x) * eased, w: from.w + (w - from.w) * eased } : { x, w });
    }
    if (part === 1) gliding = null;
  }
  function glide() {
    if (still.matches || document.hidden) return;
    const from = new Map();
    let edge = 0;
    for (const clip of clips) {
      const was = drawn.get(clip.key) ?? { x: edge, w: 0 }; // a new clip grows out of where it's put
      from.set(clip.key, was);
      edge = was.x + was.w;
    }
    gliding = { from, since: performance.now() };
  }
  const toX = (t) => {
    const here = at(t), box = here && drawn.get(here.clip.key);
    return PAD + (box ? box.x + (here.into / span(here.clip)) * box.w : 0);
  };
  const toTime = (x) => clamp((x - PAD) / scale, 0, total());

  /* Drawing */
  let drawing = 0;
  const drawAll = () => { drawing ||= requestAnimationFrame(() => { drawing = 0; paint(); }); };
  function paint() {
    const any = clips.length > 0;
    $("bench").hidden = any;
    $("bring-back").hidden = !past.length;
    for (const id of ["screen", "clip-panel", "desk"]) $(id).hidden = !any;
    $("edit-tools").hidden = !open;
    for (const id of ["split", "mark", "delete", "new-edit"]) $(id).disabled = !any;
    drawBadge();
    if (!any) {
      if (open && drawn.size) fadeTo(dusk);
      fill(false);
      drawn.clear();
      for (const [id, from] of [["undo", past], ["redo", future]]) $(id).disabled = !from.length;
      $("marked").hidden = true;
      return;
    }
    paintTimeline();
    drawTools();
    drawPanel();
  }
  function paintTimeline() {
    if (!open || !clips.length) return;
    place();
    const last = drawn.get(clips.at(-1).key), width = PAD + last.x + last.w;
    film.style.width = `${Math.max(width + 76, lane.clientWidth)}px`;
    $("more").style.left = `${width + 10}px`;
    drawRuler();
    drawClips();
    drawSection();
    drawTime();
    if (gliding) drawAll();
  }

  const stripes = new Map(); // clip -> its element
  const ratio = () => Math.max(1, window.devicePixelRatio);
  function fitCanvas(canvas, width, height) {
    const w = Math.round(width * ratio()), h = Math.round(height * ratio());
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    const brush = canvas.getContext("2d");
    brush.setTransform(ratio(), 0, 0, ratio(), 0, 0);
    brush.clearRect(0, 0, width, height);
    return brush;
  }

  const STEPS = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200];
  function drawRuler() {
    const width = lane.clientWidth, left = lane.scrollLeft, brush = fitCanvas(ruler, width, RULER);
    ruler.style.width = `${width}px`;
    const last = drawn.get(clips.at(-1).key), pace = trim ? scale : (last.x + last.w) / total(); // follows the glide
    const step = STEPS.find((s) => s * pace >= 84) ?? STEPS.at(-1), parts = step === 15 || step === 30 || step === 0.2 ? 3 : 5;
    brush.font = `11px ${getComputedStyle(document.body).fontFamily}`;
    brush.textBaseline = "middle";
    for (let n = Math.max(0, Math.floor((left - PAD) / pace / step)); ; n++) {
      const x = PAD + n * step * pace - left;
      if (x > width) break;
      brush.fillStyle = "rgb(228 231 238 / .34)";
      brush.fillRect(Math.round(x), RULER - 9, 1, 9);
      brush.fillStyle = "#b7b9c0";
      brush.fillText(step < 1 ? `${clock(n * step + 1e-6)}.${Math.round(n * step * 10) % 10}` : clock(n * step), x + 6, 11);
      brush.fillStyle = "rgb(228 231 238 / .24)";
      for (let i = 1; i < parts; i++) brush.fillRect(Math.round(x + (i * step * pace) / parts), RULER - 5, 1, 5);
    }
  }

  function makeStripe(clip) {
    const el = make("div", { className: "clip", tabIndex: 0 }, make("canvas"),
      make("div", { className: "tag" }, make("b"), make("span"), make("i")),
      make("span", { className: "grip start" }), make("span", { className: "grip end" }));
    el.setAttribute("role", "button");
    Object.assign(el.dataset, { key: clip.key, part: "clip" });
    el.querySelector(".start").dataset.part = "start";
    el.querySelector(".end").dataset.part = "end";
    el.addEventListener("focus", () => { if (el.matches(":focus-visible")) pick(clip.key); });
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") pick(clip.key); });
    $("clips").append(el);
    stripes.set(clip.key, el);
    return el;
  }
  function drawClips() {
    for (const [key, el] of stripes) if (!drawn.has(key)) { el.remove(); stripes.delete(key); }
    const from = lane.scrollLeft - 240, to = lane.scrollLeft + lane.clientWidth + 240, inOrder = $("clips").children, focused = document.activeElement;
    clips.forEach((clip, i) => {
      const el = stripes.get(clip.key) ?? makeStripe(clip), { x, w } = drawn.get(clip.key), source = sourceOf(clip);
      const width = Math.max(2, w - GAP), left = PAD + x;
      el.style.left = `${left}px`;
      el.style.width = `${width}px`;
      el.style.setProperty("--tint", source.tint ?? PLAIN);
      if (inOrder[i] !== el) $("clips").insertBefore(el, inOrder[i]); // Tab goes through them in this order
      el.setAttribute("aria-pressed", clip.key === picked);
      el.classList.toggle("picked", clip.key === picked);
      el.classList.toggle("trimmed", trim?.clip.key === clip.key);
      el.classList.toggle("narrow", width < 64);
      el.classList.toggle("tight", width < (clip.volume === 1 ? 110 : 150));
      el.classList.toggle("tighter", width < 110 && clip.volume !== 1);
      el.classList.toggle("waiting", !source.sheet && !(source.stills && !source.stills.count));
      const said = `Clip ${i + 1} of ${clips.length}: ${source.name}, ${roughly(span(clip))}`;
      if (el.ariaLabel !== said) { el.ariaLabel = said; el.title = source.name; }
      const [name, long, volume] = el.querySelectorAll(".tag > *");
      name.textContent = source.name;
      long.textContent = roughly(span(clip));
      volume.textContent = clip.volume === 1 ? "" : clip.volume ? `${Math.round(clip.volume * 100)}%` : "Muted";
      const shown = [Math.max(0, from - left), Math.min(width, to - left)], canvas = el.firstChild;
      canvas.hidden = shown[1] <= shown[0];
      if (canvas.hidden) return;
      canvas.style.left = `${shown[0]}px`;
      canvas.style.width = `${shown[1] - shown[0]}px`;
      const brush = fitCanvas(canvas, shown[1] - shown[0], FILM + WAVE);
      drawFilmstrip(brush, clip, source, w / span(clip), ...shown);
      drawWave(brush, clip, source, w / span(clip), ...shown);
    });
    if (focused !== document.activeElement && focused.isConnected) { // moving a clip takes the focus off it, and getting it back would pick it
      const was = picked;
      focused.focus({ preventScroll: true });
      picked = was;
    }
  }
  function drawFilmstrip(brush, clip, source, pace, from, to) {
    const { sheet, stills } = source;
    if (!sheet) return;
    const width = (FILM * stills.width) / stills.height;
    // Pictures sit at fixed moments of the video, so trimming a clip uncovers them instead of pushing them along.
    for (let n = Math.floor((clip.start * pace + from) / width); ; n++) {
      const x = n * width - clip.start * pace;
      if (x >= to) break;
      const i = clamp(Math.round(((n + 0.5) * width) / pace / stills.step), 0, stills.count - 1);
      brush.drawImage(sheet, (i % stills.columns) * stills.width, Math.floor(i / stills.columns) * stills.height, stills.width, stills.height, x - from, 0, width + 0.5, FILM);
    }
  }
  function drawWave(brush, clip, source, pace, from, to) {
    const { wave } = source, bottom = FILM + WAVE;
    brush.fillStyle = source.tint ?? PLAIN;
    if (!wave?.length) { brush.globalAlpha = 0.5; brush.fillRect(0, bottom - 1.5, to - from, 1.5); brush.globalAlpha = 1; return; }
    const step = 3, over = [], base = bottom - 4, tall = WAVE - 10;
    brush.beginPath();
    // Bars sit at fixed moments of the video too, so they stay as they are while the timeline moves.
    for (let x = Math.ceil((clip.start * pace + from) / step) * step - clip.start * pace + 1; x <= to; x += step) {
      const into = x / pace, first = (clip.start + into) * 50, last = first + (step / pace) * 50;
      let peak = 0;
      if (last - first < 1) { // closer than the readings: draw the line between two of them
        const i = Math.floor(first);
        peak = (wave[i] ?? 0) + ((wave[i + 1] ?? wave[i] ?? 0) - (wave[i] ?? 0)) * (first - i);
      } else for (let i = Math.floor(first); i < last; i++) if (wave[i] > peak) peak = wave[i];
      const size = (peak / 255) * Math.sqrt(loudnessAt(clip, into));
      if (size > 1.001) over.push(x);
      const height = Math.max(0.1, Math.min(1, size) * tall);
      brush.moveTo(x - from, base);
      brush.lineTo(x - from, base - height);
    }
    brush.strokeStyle = brush.fillStyle;
    brush.lineWidth = 2;
    brush.lineCap = "round";
    brush.globalAlpha = 0.88;
    brush.stroke();
    brush.globalAlpha = 1;
    brush.fillStyle = "#ff8f7d"; // where the peaks are held back
    for (const x of over) brush.fillRect(x - from - 1, base - tall - 1, 2, 3);
  }

  function drawSection() {
    $("section").hidden = !section;
    $("marked").hidden = !section;
    $("mark").setAttribute("aria-pressed", Boolean(section));
    if (!section) return;
    const from = toX(section.from), to = toX(section.to);
    $("section").style.left = `${from}px`;
    $("section").style.width = `${to - from}px`;
    $("marked-text").textContent = `${exact(section.from)} to ${exact(section.to)} (${roughly(section.to - section.from)})`;
  }
  function drawTime() {
    $("needle").style.left = `${trim ? trim.needle : toX(time)}px`;
    $("now").textContent = exact(time);
    $("seek").value = time / (total() || 1);
    $("seek").style.setProperty("--part", `${(time / (total() || 1)) * 100}%`);
    $("seek").setAttribute("aria-valuetext", exact(time));
  }
  function followNeedle() {
    const x = toX(time);
    if (x > lane.scrollLeft + lane.clientWidth - 48 || x < lane.scrollLeft) reveal(time);
  }
  function reveal(t) { lane.scrollTo({ left: Math.max(0, toX(t) - lane.clientWidth * 0.15), behavior: still.matches ? "auto" : "smooth" }); }

  function drawLevel() {
    const { meter, readings } = sound;
    meter.getFloatTimeDomainData(readings);
    let loudest = 0;
    for (const reading of readings) loudest = Math.max(loudest, Math.abs(reading));
    sound.level = Math.max(Math.min(1, Math.sqrt(loudest)), sound.level * 0.93);
    $("level").style.setProperty("--level", sound.level);
  }
  function drawPlay() {
    $("play").replaceChildren(icon(playing ? "pause" : "play"));
    $("play").ariaLabel = playing ? "Pause" : "Play";
    $("play").title = `${playing ? "Pause" : "Play"} (Space)`;
    if (!playing) $("level").style.setProperty("--level", 0);
  }
  function drawWait() {
    const here = at(time), source = here && sourceOf(here.clip);
    let words = "";
    if (opening) words = "Opening the video…";
    else if (source?.problem) words = source.problem;
    else if (source && !source.playable) words = `Getting this video ready to show${source.copying ? `, ${Math.floor(source.copying * 100)}%` : "…"}`;
    $("wait").hidden = !words;
    if ($("wait").textContent !== words) $("wait").textContent = words;
    $("choose-videos").disabled = opening > 0;
    $("choose-videos").textContent = opening ? "Opening…" : "Open a video…";
  }
  function drawTools() {
    $("undo").disabled = !past.length;
    $("redo").disabled = !future.length;
    $("zoom").value = zoom;
    const part = zoom * 100;
    $("zoom").style.setProperty("--part", `${part}%`);
    $("whole").textContent = exact(total());
    $("film-facts").textContent = listed(plural(clips.length, "clip"), clock(total()));
    const main = mainSource();
    $("screen").style.setProperty("--ratio", clamp(main.width / main.height, 0.4, 3));
  }

  /* The panel on the right: the sound of the picked clip, or of them all */
  const concerned = () => clips.filter((clip) => picked === null || clip.key === picked);
  const withSound = (some, sound) => clips.map((clip) => (some.includes(clip) && Object.entries(sound).some(([key, value]) => clip[key] !== value) ? { ...clip, ...sound } : clip));
  const sliderToVolume = (p) => (p <= 50 ? p / 50 : 1 + ((p - 50) / 50) * (LOUDEST - 1));
  const volumeToSlider = (v) => (v <= 1 ? v * 50 : 50 + ((v - 1) / (LOUDEST - 1)) * 50);

  function drawPanel() {
    const some = concerned(), one = picked !== null && some[0], main = mainSource(), volume = some[0].volume;
    const mixed = some.some((clip) => clip.volume !== volume), audible = some.some((clip) => sourceOf(clip).sound);
    $("clip-title").textContent = $("clip-title").title = one ? sourceOf(one).name : clips.length > 1 ? "All clips" : sourceOf(some[0]).name;
    const facts = one ? [clips.length > 1 && `Clip ${clips.indexOf(one) + 1} of ${clips.length}`, roughly(span(one))] : [clips.length > 1 && `${clips.length} clips`, roughly(total())];
    const about = one ? sourceOf(one) : main;
    $("clip-facts").textContent = listed(...facts, qualityName(Math.min(about.width, about.height)));
    $("sound-part").classList.toggle("off", !audible);
    for (const id of ["volume", "mute", "normal", "boost"]) $(id).disabled = !audible;
    $("volume-text").textContent = mixed ? "Mixed" : volume ? `${Math.round(volume * 100)}%` : "Muted";
    $("volume").setAttribute("aria-valuetext", $("volume-text").textContent);
    const slider = volumeToSlider(volume);
    if (document.activeElement !== $("volume") || !adjusting) $("volume").value = slider;
    $("volume").style.setProperty("--part", `${slider}%`);
    $("mute").setAttribute("aria-pressed", !mixed && volume === 0);
    $("volume-note").textContent = !audible ? "There’s no sound here." : !mixed && volume > 1 ? "The loudest moments are held back." : "";
    $("volume-note").hidden = !$("volume-note").textContent;
    $("fades-part").hidden = !audible;
    const [first, last] = one ? [one, one] : [clips[0], clips.at(-1)];
    for (const [id, seconds] of [["fade-in", first.fade_in], ["fade-out", last.fade_out]]) {
      $(id).querySelectorAll("input").forEach((input) => { input.checked = Number(input.value) === seconds; });
    }
    $("everywhere-part").hidden = !one || clips.length < 2 || clips.every((clip) => clip.volume === one.volume);
  }

  let adjusting = null; // the slider makes one step to undo, however long it's moved about
  $("volume").addEventListener("input", () => {
    adjusting ??= snapshot();
    let p = Number($("volume").value);
    if (Math.abs(p - 50) < 2 && $("volume").matches(":active")) { p = 50; $("volume").value = 50; } // the mouse is drawn to 100%
    clips = withSound(concerned(), { volume: Math.round(sliderToVolume(p) * 100) / 100 });
    drawAll();
  });
  $("volume").addEventListener("change", () => {
    if (adjusting) { remember(adjusting); keep(); }
    adjusting = null;
    drawAll();
  });
  const setVolume = (volume, some = concerned()) => adjust(() => { clips = withSound(some, { volume }); });
  $("volume").addEventListener("dblclick", () => setVolume(1));
  $("normal").addEventListener("click", () => setVolume(1));
  $("mute").addEventListener("click", () => setVolume(concerned().every((clip) => clip.volume === 0) ? 1 : 0));
  $("boost").addEventListener("click", () => {
    const some = concerned().filter((clip) => sourceOf(clip).sound);
    if (some.some((clip) => !sourceOf(clip).wave)) return toast("The sound is still being measured. Try again in a moment.");
    const louder = new Map(some.map((clip) => {
      // Nearly all of the sound fits under the ceiling this way. The few peaks above it are held back.
      const part = sourceOf(clip).wave.slice(Math.floor(clip.start * 50), Math.ceil(clip.end * 50)).sort(), usual = (part[Math.floor(part.length * 0.95)] / 255) ** 2;
      return [clip.key, usual > 0.002 ? clamp(Math.round((0.85 / usual) * 100) / 100, 1, LOUDEST) : 1];
    }));
    if ([...louder.values()].every((volume) => volume < 1.05)) return toast("The sound is already loud. Use the slider to push it further.");
    adjust(() => { for (const [key, volume] of louder) clips = withSound(clips.filter((clip) => clip.key === key), { volume }); });
  });
  $("everywhere").addEventListener("click", () => {
    setVolume(concerned()[0].volume, clips);
    toast("Every clip has the same volume now.");
  });
  for (const id of ["fade-in", "fade-out"]) {
    const which = id.replace("-", "_");
    $(id).append(...FADES.map(([value, text]) => {
      const input = make("input", { type: "radio", name: id, value });
      input.addEventListener("change", () => {
        const some = concerned();
        adjust(() => { clips = withSound([which === "fade_in" ? some[0] : some.at(-1)], { [which]: value }); });
      });
      return make("label", {}, input, make("span", { textContent: text }));
    }));
  }

  /* The pointer on the timeline */
  function pick(key) { if (picked !== key) { picked = key; drawAll(); } }
  const xIn = (e) => e.clientX - film.getBoundingClientRect().left;
  const snapped = (t, marks) => {
    const near = marks.reduce((best, mark) => (Math.abs(mark - t) < Math.abs(best - t) ? mark : best), Infinity);
    return Math.abs(near - t) * scale < SNAP ? near : t;
  };
  const cuts = () => clips.map((_, i) => placeOf(i)).concat(total());

  function drag(e, { move: moved, end, edging = false }) { // keeps going at the sides, where the timeline scrolls along
    film.setPointerCapture(e.pointerId);
    let last = e, running = true;
    const control = new AbortController(), { signal } = control;
    const finish = (cancelled) => { running = false; control.abort(); document.documentElement.classList.remove("dragging", "edging"); end?.(last, cancelled); };
    film.addEventListener("pointermove", (next) => { last = next; moved(next); }, { signal });
    film.addEventListener("pointerup", (next) => { last = next; finish(false); }, { signal });
    film.addEventListener("pointercancel", () => finish(true), { signal });
    addEventListener("keydown", (key) => { key.stopImmediatePropagation(); if (key.key === "Escape") finish(true); }, { signal, capture: true });
    document.documentElement.classList.add(edging ? "edging" : "dragging");
    const side = () => {
      if (!running) return;
      const box = lane.getBoundingClientRect(), over = last.clientX < box.left + 36 ? last.clientX - box.left - 36 : last.clientX > box.right - 36 ? last.clientX - box.right + 36 : 0;
      if (over && zoom) { const was = lane.scrollLeft; lane.scrollLeft += over * 0.4; if (lane.scrollLeft !== was) moved(last); }
      requestAnimationFrame(side);
    };
    side();
  }

  function scrub(e) {
    const to = (event) => { seek(snapped(toTime(xIn(event)), cuts())); drawTime(); };
    const was = playing;
    if (was) pause();
    to(e);
    drag(e, { move: to, end: () => { if (was && time < total() - 0.03) play(); } });
  }
  function startSection(e) { // Shift and drag
    const from = toTime(xIn(e));
    drag(e, {
      move: (event) => {
        const to = snapped(toTime(xIn(event)), [...cuts(), time]);
        if (Math.abs(to - from) * scale > 4) section = { from: Math.min(from, to), to: Math.max(from, to) };
        drawAll();
      },
    });
  }
  function moveEdge(e, edge) {
    if (playing) pause();
    const other = edge === "from" ? "to" : "from", before = time;
    drag(e, {
      edging: true,
      move: (event) => {
        const t = snapped(toTime(xIn(event)), [...cuts(), before]), limit = section[other];
        section = { ...section, [edge]: edge === "from" ? Math.min(t, limit - SHORTEST) : Math.max(t, limit + SHORTEST) };
        seek(edge === "from" ? section.from : section.to - 0.01); // shows the frame that the cut will be at
        drawAll();
      },
    });
  }
  function startTrim(e, key, side) {
    if (playing) pause();
    const i = clips.findIndex((clip) => clip.key === key), clip = clips[i], source = sourceOf(clip), before = snapshot(), from = xIn(e);
    picked = key;
    trim = { clip, side, needle: toX(time) };
    const marks = time > placeOf(i) && time < placeOf(i) + span(clip) ? [clip.start + time - placeOf(i)] : [];
    drawAll();
    drag(e, {
      edging: true,
      move: (event) => {
        const wish = snapped((side === "start" ? clip.start : clip.end) + (xIn(event) - from) / scale, marks);
        const to = toFrame(clip, wish), next = side === "start" ? { ...clip, start: clamp(to, 0, clip.end - SHORTEST) } : { ...clip, end: clamp(to, clip.start + SHORTEST, source.duration) };
        clips = clips.map((old) => (old.key === key ? next : old));
        present(next, side === "start" ? next.start : next.end - 1 / source.fps);
        place();
        const { x, w } = drawn.get(key);
        skimAt(PAD + (side === "start" ? x : x + w), roughly(span(next)));
        drawAll();
      },
      end: (_, cancelled) => {
        const now = clips[i], same = now.start === clip.start && now.end === clip.end;
        $("skim").hidden = true;
        if (cancelled || same) { clips = before.clips; trim = null; seek(before.time); return drawAll(); }
        place();
        trim = null;
        time = side === "start" ? placeOf(i) : placeOf(i) + span(now) - 1 / source.fps;
        remember(before);
        settle();
      },
    });
  }
  function startMove(e, key) { // picks the clip, and carries it once the pointer really moves
    const from = e.clientX, source = sourceOf(clips.find((clip) => clip.key === key));
    let ghost = null, to = 0;
    pick(key);
    drag(e, {
      move: (event) => {
        if (clips.length < 2 || (!ghost && Math.abs(event.clientX - from) < 6)) return;
        if (!ghost) {
          if (playing) pause();
          ghost = make("div", { className: "ghost" }, make("canvas", { width: 320, height: 180 }), make("b", { textContent: source.name }));
          if (source.sheet) {
            const { width, height, columns, step, count } = source.stills, n = clamp(Math.round(clips.find((clip) => clip.key === key).start / step), 0, count - 1), grow = Math.max(320 / width, 180 / height);
            ghost.firstChild.getContext("2d").drawImage(source.sheet, (n % columns) * width, Math.floor(n / columns) * height, width, height,
              (320 - width * grow) / 2, (180 - height * grow) / 2, width * grow, height * grow);
          }
          document.body.append(ghost);
          stripes.get(key).classList.add("carried");
        }
        ghost.style.translate = `${event.clientX - 70}px ${event.clientY - 96}px`;
        const t = toTime(xIn(event));
        to = clips.findIndex((clip, i) => t < placeOf(i) + span(clip) / 2);
        if (to < 0) to = clips.length;
        $("landing").hidden = false;
        $("landing").style.left = `${PAD - GAP / 2 - 1.5 + placeOf(to) * scale}px`;
      },
      end: (event, cancelled) => {
        $("landing").hidden = true;
        stripes.get(key)?.classList.remove("carried");
        if (ghost) { ghost.remove(); if (!cancelled) move(key, to); } else if (!cancelled) { seek(toTime(xIn(event))); drawTime(); }
      },
    });
  }

  film.addEventListener("pointerdown", (e) => {
    if (e.button || e.target.closest("button")) return;
    const part = e.target.closest("[data-part]")?.dataset.part, key = Number(e.target.closest(".clip")?.dataset.key);
    $("skim").hidden = true;
    if (e.shiftKey) return startSection(e);
    if (part === "from" || part === "to") return moveEdge(e, part);
    if (part === "start" || part === "end") return startTrim(e, key, part);
    if (part === "clip" && !section) return startMove(e, key);
    if (part !== "needle" && e.clientY > film.getBoundingClientRect().top + RULER) pick(null);
    scrub(e);
  });

  /* A faint line under the pointer says what moment it's at */
  function skimAt(x, words) {
    $("skim").hidden = false;
    $("skim").style.left = `${x}px`;
    $("skim-text").textContent = words;
  }
  film.addEventListener("pointermove", (e) => {
    if (document.documentElement.matches(".dragging, .edging")) return;
    const x = xIn(e);
    if (e.target.closest("[data-part=start], [data-part=end], [data-part=needle], .section .grip, button") || x < PAD || x > toX(total())) { $("skim").hidden = true; return; }
    skimAt(x, exact(toTime(x)));
  });
  film.addEventListener("pointerleave", () => { if (!trim) $("skim").hidden = true; });

  /* Zooming */
  function setZoom(value, anchor = clamp(toX(time) - lane.scrollLeft, 0, lane.clientWidth)) {
    const t = (lane.scrollLeft + anchor - PAD) / scale;
    zoom = clamp(value, 0, 1);
    scale = scaleAt(zoom);
    gliding = null;
    paintTimeline();
    lane.scrollLeft = PAD + t * scale - anchor;
    drawTools();
  }
  lane.addEventListener("wheel", (e) => {
    if (e.ctrlKey || e.metaKey) { e.preventDefault(); setZoom(zoom - e.deltaY / 1600, e.clientX - lane.getBoundingClientRect().left); } else if (!e.deltaX && zoom) { e.preventDefault(); lane.scrollLeft += e.deltaY; }
  }, { passive: false });
  lane.addEventListener("scroll", drawAll, { passive: true });
  new ResizeObserver(() => { if (open && clips.length) { rescale(); drawAll(); } }).observe(lane);
  $("zoom").addEventListener("input", () => setZoom(Number($("zoom").value)));
  $("zoom-in").addEventListener("click", () => setZoom(zoom + 0.12));
  $("zoom-out").addEventListener("click", () => setZoom(zoom - 0.12));
  $("fit").addEventListener("click", () => setZoom(0));

  /* Buttons and keys */
  function mark() {
    if (section) section = null;
    else {
      const wide = clamp((lane.clientWidth / scale) * 0.12, SHORTEST * 2, total()), from = clamp(time, 0, Math.max(0, total() - wide));
      section = { from, to: from + wide };
      picked = null;
      followNeedle();
    }
    drawAll();
  }
  function markEdge(edge) {
    const { from = 0, to = total() } = section ?? {};
    section = edge === "from" ? { from: time, to: to > time + SHORTEST ? to : total() } : { from: from < time - SHORTEST ? from : 0, to: time };
    if (section.to - section.from < SHORTEST) section = null;
    drawAll();
  }
  const go = (t) => { seek(t); drawTime(); followNeedle(); };
  const jump = (way) => {
    const stops = cuts();
    go(way > 0 ? stops.find((t) => t > time + 0.02) ?? total() : stops.findLast((t) => t < time - 0.02) ?? 0);
  };
  const nudge = (way) => { const here = at(time); if (here) { if (playing) pause(); go(Math.round((time + way / sourceOf(here.clip).fps) * 1e6) / 1e6); } };
  const toggle = () => (playing ? pause() : play());
  const filled = () => document.documentElement.classList.contains("bigger");
  function fill(on) { // the picture gets the whole window, with only the player's buttons below it
    if (filled() === on) return;
    document.documentElement.classList.toggle("bigger", on);
    $("bigger").setAttribute("aria-pressed", on);
    $("bigger").replaceChildren(icon(on ? "smaller" : "bigger"));
    if (!on) followNeedle();
  }
  const KEYS = {
    " ": toggle, k: toggle, s: split, i: () => markEdge("from"), o: () => markEdge("to"), Delete: remove, Backspace: remove,
    ArrowLeft: () => nudge(-1), ArrowRight: () => nudge(1), ArrowUp: () => jump(-1), ArrowDown: () => jump(1), Home: () => go(0), End: () => go(total()),
    "+": () => setZoom(zoom + 0.12), "=": () => setZoom(zoom + 0.12), "-": () => setZoom(zoom - 0.12),
    f: () => fill(!filled()), Escape: () => { if (filled()) return fill(false); if (section) section = null; else picked = null; drawAll(); },
  };
  addEventListener("keydown", (e) => {
    if (!open || !clips.length && !past.length || document.querySelector("dialog[open]")) return;
    const typing = e.target.matches("input:not([type=range]):not([type=radio]), textarea, select"), key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (typing) return;
    if ((e.ctrlKey || e.metaKey) && !e.altKey) {
      const run = key === "z" ? (e.shiftKey ? () => travel(future, past) : () => travel(past, future)) : key === "y" ? () => travel(future, past) : key === "s" ? openSave : null;
      if (run) { e.preventDefault(); run(); }
      return;
    }
    if (!clips.length || (e.target.matches("input:not(#seek)") && /^(Arrow|Home|End)/.test(key))) return;
    if (e.altKey && picked !== null && (key === "ArrowLeft" || key === "ArrowRight")) {
      e.preventDefault();
      const i = clips.findIndex((clip) => clip.key === picked);
      return move(picked, clamp(key === "ArrowLeft" ? i - 1 : i + 2, 0, clips.length));
    }
    if (e.altKey) return;
    if (key === " " && e.target.matches("button, .clip") && e.target.matches(":focus-visible")) { if (!e.target.matches(".clip")) return; }
    if (e.shiftKey && (key === "ArrowLeft" || key === "ArrowRight")) { e.preventDefault(); return go(time + (key === "ArrowLeft" ? -5 : 5)); }
    if (KEYS[key]) { e.preventDefault(); KEYS[key](); }
  });
  // A button that was clicked lets go of the keyboard, so that Space plays instead of pressing it again.
  for (const id of ["rail", "cutting", "edit-tools"]) $(id).addEventListener("click", (e) => { if (e.detail) e.target.closest("button, input[type=range], input[type=radio]")?.blur(); }, true); // before its picture changes, which takes away what was clicked

  const HINTS = { undo: `${CTRL}Z`, redo: isMac ? "⇧⌘Z" : "Ctrl+Y", split: "S", mark: "I and O", delete: isMac ? "⌫" : "Delete", "to-start": "↑", "to-end": "↓", "frame-back": "←", "frame-on": "→", "open-save": `${CTRL}S`, bigger: "F" };
  for (const [id, keys] of Object.entries(HINTS)) $(id).title = `${$(id).ariaLabel ?? $(id).textContent.trim()} (${keys})`;
  for (const [id, run] of Object.entries({
    play: toggle, split, mark, delete: remove, "cut-section": () => cutSection(false), "keep-section": () => cutSection(true), undo: () => travel(past, future), redo: () => travel(future, past),
    "to-start": () => jump(-1), "to-end": () => jump(1), "frame-back": () => nudge(-1), "frame-on": () => nudge(1), add: choose, more: choose, "choose-videos": choose, "bring-back": () => travel(past, future),
    bigger: () => fill(!filled()), "see-videos": () => openPage("videos"),
  })) $(id).addEventListener("click", () => run());

  /* The long slider under the picture, and how loud it plays */
  let resume = false;
  $("seek").addEventListener("pointerdown", () => { resume = playing; if (playing) pause(); });
  $("seek").addEventListener("input", () => go(Number($("seek").value) * total()));
  for (const event of ["pointerup", "pointercancel"]) $("seek").addEventListener(event, () => { if (resume && time < total() - 0.03) play(); resume = false; });
  function listen() {
    listening = Number($("listen").value);
    $("listen").style.setProperty("--part", `${listening * 100}%`);
    if (sound) sound.out.gain.value = listening ** 2;
  }
  $("listen").addEventListener("input", listen);

  /* My videos: the newest in the folder that downloads are saved to */
  let shelved = "";
  const openVideos = attempt(async () => {
    const found = await ask("recent_videos"), key = JSON.stringify(found) + settings.folder;
    $("recent-note").hidden = !found.length;
    $("no-videos").hidden = found.length > 0;
    if (key === shelved) return;
    shelved = key;
    const cards = found.map(({ key: id, name }) => {
      const button = make("button", { type: "button", title: name }, make("span", { className: "still" }, make("img", { alt: "" }), make("i")), make("b", { textContent: name }));
      button.addEventListener("click", () => openRecent(id));
      return button;
    });
    $("recent").replaceChildren(...cards.map((card) => make("li", {}, card)));
    for (const [i, card] of cards.entries()) { // one at a time, to go easy on the computer
      const about = await ask("recent_picture", found[i].key).catch(() => null);
      if (shelved !== key) return;
      if (!about?.duration) { card.parentElement.remove(); continue; }
      const picture = card.querySelector("img");
      picture.src = about.picture || blankPicture();
      card.addEventListener("pointerenter", () => fadeTo(picture));
      card.querySelector("i").textContent = clock(about.duration);
    }
  });
  /* Saving */
  const usualName = () => `${mainSource().name.slice(0, 100)} (edited)`;
  function poster() { // the frame on screen, to know the video by
    const { el } = front, canvas = make("canvas", { width: 640, height: 360 });
    if (!el.videoWidth) return blankPicture();
    cover(canvas.getContext("2d"), el);
    return canvas.toDataURL("image/jpeg", 0.85);
  }
  function openSave() {
    if (!clips.length) return;
    if (playing) pause();
    const running = job && ACTIVE.has(job.state);
    if (!running) {
      job = null;
      const main = mainSource(), own = Math.min(main.width, main.height), before = Number(chosen("size-of-edit"));
      const sharpest = Math.max(...clips.map(sourceOf).map(({ width, height }) => Math.min(width, height)));
      const sizes = [...(sharpest > own * 1.05 ? [sharpest] : []), own, ...[1440, 1080, 720, 480].filter((size) => size < own * 0.95)].slice(0, 3);
      $("sizes").replaceChildren(...sizes.map((size) => make("label", {}, make("input", { type: "radio", name: "size-of-edit", value: size, checked: size === (sizes.includes(before) ? before : own) }),
        make("span", {}, qualityName(size), make("small", { textContent: size === own ? "As it is" : size < own ? "Smaller file" : "Bigger file" })))));
      $("save-name").value = named ? title : usualName();
      $("save").querySelectorAll("img").forEach((img) => { img.src = poster(); });
    }
    drawFolder();
    drawSave();
    $("save").showModal();
    if (!running) $("save-name").select();
  }
  function drawBadge() { $("edit-busy").textContent = job && ACTIVE.has(job.state) ? `${Math.floor((job.progress ?? 0) * 100)}%` : clips.length || ""; }
  function drawSave() {
    $("save-form").hidden = Boolean(job);
    $("outcome").hidden = !job;
    const frame = $("save-still"), working = job && ACTIVE.has(job.state);
    frame.style.setProperty("--finished", !job || job.state === "done" ? 1 : job.progress ?? 0);
    frame.querySelector(".percent").textContent = working && job.progress != null ? `${Math.floor(job.progress * 100)}%` : "";
    drawBadge();
    $("open-save").textContent = working ? `Saving, ${Math.floor((job.progress ?? 0) * 100)}%` : "Save the video";
    $("save-title").textContent = !job ? "Save the video" : { done: "Your video is ready", failed: "It wasn’t saved", cancelled: "Stopped" }[job.state] ?? "Saving your video";
    if (!job) return;
    $("outcome-text").textContent = job.state === "done" ? `Saved as “${job.file}” in your ${folderName()} folder.` : job.state === "failed" ? job.error : job.state === "cancelled" ? "Nothing was saved."
      : job.state === "ready" ? "It starts as soon as the current one is finished." : "You can close this and carry on. It keeps going in the background.";
    for (const [id, on] of [["play", job.state === "done"], ["show", job.state === "done"], ["stop", working], ["again", job.state === "failed" || job.state === "cancelled"]]) $(`outcome-${id}`).hidden = !on;
  }
  $("save-form").addEventListener("submit", attempt(async (e) => {
    e.preventDefault();
    const name = $("save-name").value.trim() || usualName();
    if (name !== usualName()) { title = name; named = true; }
    $("save-go").disabled = true;
    try {
      job = await ask("save_edit", plain(), Number(chosen("size-of-edit")), name);
      pictures.set(job.video_id, $("save").querySelector("img").src);
      keep();
      await refresh();
    } finally { $("save-go").disabled = false; }
  }));
  $("save-name").addEventListener("keydown", (e) => e.stopPropagation());
  $("open-save").addEventListener("click", openSave);
  $("outcome-play").addEventListener("click", attempt(() => ask("play", job.id)));
  $("outcome-show").addEventListener("click", attempt(() => ask("show_in_folder", job.id)));
  $("outcome-stop").addEventListener("click", attempt(async () => { await ask("cancel", job.id); await refresh(); }));
  $("outcome-again").addEventListener("click", attempt(async () => { await ask("retry", job.id); await refresh(); }));
  $("save-folder").addEventListener("click", () => $("change-folder").click());
  $("save").addEventListener("close", () => { if (job && !ACTIVE.has(job.state)) job = null; });
  function follow(jobs) { // called whenever the queue changes
    const busyOnes = jobs.filter((other) => ACTIVE.has(other.state) && !other.edited);
    const part = busyOnes.length === 1 ? busyOnes[0].progress : null;
    $("download-busy").textContent = part != null ? `${Math.floor(part * 100)}%` : jobs.length || "";
    if (!job) return;
    const before = job.state;
    job = jobs.find((other) => other.id === job.id) ?? null;
    drawSave();
    if (job?.state === "done" && before !== "done" && !$("save").open) toast(`Saved as “${job.file}”.`, { label: "Play it", run: () => attempt(ask)("play", job.id) });
  }

  function shown(yes) { // whenever another page is picked on the left
    open = yes;
    if (!open && playing) pause();
    if (!open) fill(false);
    paint();
    if (open) attempt(load)();
    if (open && clips.length) { rescale(); paintTimeline(); glow(1); } else fadeTo(open ? dusk : light);
  }
  $("new-edit").addEventListener("click", () => {
    edit(() => { clips = []; picked = null; time = 0; });
    title = "";
    named = false;
  });

  /* Links and files dragged in. A browser doesn’t tell a page where a dropped file is, only the app, which then calls `dropped`. */
  let hovering = 0, elsewhere = false; // whether the last file was dropped outside the editor
  const carries = (e, type) => e.dataTransfer?.types.includes(type);
  const welcome = (e) => carries(e, "Files") || carries(e, "text/uri-list") || carries(e, "text/plain");
  const linkIn = (e) => [...e.dataTransfer.getData("text/uri-list").split(/\s+/), e.dataTransfer.getData("text/plain").trim()].find((text) => LINK.test(text));
  addEventListener("dragstart", (e) => e.preventDefault()); // nothing in here is meant to be carried out of it
  addEventListener("dragenter", (e) => {
    if (!welcome(e) || document.querySelector("dialog[open]")) return;
    hovering++;
    $("dropzone").hidden = false;
    $("dropzone-text").textContent = carries(e, "text/uri-list") || !carries(e, "Files") ? "Drop the link to find its video" : clips.length && (open || touched) ? "Drop it to add it to your edit" : "Drop it to edit it";
  });
  addEventListener("dragleave", (e) => { if (welcome(e) && --hovering <= 0) { hovering = 0; $("dropzone").hidden = true; } });
  addEventListener("dragover", (e) => { if (welcome(e)) { e.preventDefault(); e.dataTransfer.dropEffect = document.querySelector("dialog[open]") ? "none" : "copy"; } });
  addEventListener("drop", (e) => {
    e.preventDefault();
    hovering = 0;
    $("dropzone").hidden = true;
    if (document.querySelector("dialog[open]")) return;
    const link = linkIn(e);
    if (link) return lookUp(link);
    if (!e.dataTransfer.files.length) return toast("There’s no link in that.");
    if (!inWindow) return;
    elsewhere = !open;
    opening++;
    drawWait();
    window.pywebview._jsApiCallback("pywebviewEventHandler", { event: e, nodeId: "document" }, "eventHandler"); // see app.py
  });
  const dropped = attempt(async (answer) => {
    opening = Math.max(0, opening - 1);
    await enter();
    add(answer, { alone: elsewhere && !touched });
    drawWait();
  });

  drawPlay();
  listen();
  return { shown, openVideos, openJob, dropped, follow };
})();
