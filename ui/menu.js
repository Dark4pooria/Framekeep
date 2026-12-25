"use strict";
/* The window's own right-click menu. The browser's is switched off, as most of what it offers makes no sense here. */
const menu = (() => {
  const box = $("menu"), CTRL = /Mac/.test(navigator.platform) ? "⌘" : "Ctrl+";
  let buttons = [], at = -1, opener = null, close = () => {};
  box.addEventListener("mousedown", (e) => e.preventDefault()); // the field keeps the keyboard, and with it what's selected

  /* items: { icon, label, keys, off, run }, or null for a line. from: what to give the keyboard back to, when the
     menu itself takes it. Otherwise a field keeps its selection on show, as with any other program's menu. */
  function open(items, x, y, from = null) {
    const again = from && from === opener; // a second click on the same button only closes it
    close();
    if (again) return;
    opener = from;
    const control = new AbortController(), { signal } = control;
    buttons = [];
    at = -1;
    box.replaceChildren(...items.map((item) => {
      if (!item) return document.createElement("hr");
      const button = make("button", { type: "button", role: "menuitem", tabIndex: -1, disabled: Boolean(item.off) }, icon(item.icon), make("span", { textContent: item.label }));
      if (item.keys) button.append(make("kbd", { textContent: item.keys }));
      button.addEventListener("click", () => { close(); item.run(); });
      button.addEventListener("pointermove", () => { if (!item.off) mark(buttons.indexOf(button)); });
      if (!item.off) buttons.push(button);
      return button;
    }));
    const mark = (i) => {
      buttons[at]?.classList.remove("at");
      at = i;
      buttons[at]?.classList.add("at");
      if (from) buttons[at]?.focus();
    };
    (document.querySelector("dialog[open]") ?? document.body).append(box); // a dialog is above everything that isn't in it
    box.hidden = false;
    const { width, height } = box.getBoundingClientRect(); // it opens the other way where there's no room
    box.style.left = `${Math.max(6, x + width > innerWidth - 6 ? x - width : x)}px`;
    box.style.top = `${Math.max(6, y + height > innerHeight - 6 ? Math.min(y, innerHeight - 6) - height : y)}px`;
    close = () => {
      control.abort();
      box.hidden = true;
      opener = null;
      close = () => {};
      from?.focus();
    };
    const shut = () => close();
    addEventListener("pointerdown", (e) => { if (!box.contains(e.target) && !(e.button === 0 && from?.contains(e.target))) close(); }, { signal, capture: true });
    addEventListener("keydown", (e) => {
      const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
      if (!step && !["Home", "End", "Enter", " ", "Escape", "Tab"].includes(e.key)) return ["Control", "Shift", "Alt", "Meta"].includes(e.key) ? null : close();
      e.preventDefault();
      e.stopImmediatePropagation();
      if (step) mark((at + step + buttons.length + (at < 0 && step < 0 ? 1 : 0)) % buttons.length);
      else if (e.key === "Home" || e.key === "End") mark(e.key === "Home" ? 0 : buttons.length - 1);
      else if ((e.key === "Enter" || e.key === " ") && at >= 0) buttons[at].click();
      else close();
    }, { signal, capture: true });
    addEventListener("blur", (e) => { if (e.target === window) close(); }, { signal });
    addEventListener("resize", shut, { signal });
    addEventListener("wheel", (e) => { if (!box.contains(e.target)) close(); }, { signal, capture: true, passive: true });
    if (from) mark(0);
  }

  function forField(field) {
    const some = field.selectionStart !== field.selectionEnd, isLink = field.id === "link";
    const command = (name) => () => { document.execCommand(name); };
    return [
      { icon: "scissors", label: "Cut", keys: `${CTRL}X`, off: !some, run: command("cut") },
      { icon: "copy", label: "Copy", keys: `${CTRL}C`, off: !some, run: command("copy") },
      { icon: "paste", label: "Paste", keys: `${CTRL}V`, run: attempt(async () => {
        const text = await ask("clipboard");
        if (isLink) return pasteLink(text);
        if (!text) return toast("The clipboard has no text.");
        if (field.maxLength > 0) field.setRangeText("");
        const room = field.maxLength > 0 ? field.maxLength - field.value.length : text.length;
        field.setRangeText(text.replace(/\s+/g, " ").slice(0, room), field.selectionStart, field.selectionEnd, "end");
        field.dispatchEvent(new Event("input", { bubbles: true }));
      }) },
      null,
      { icon: "section", label: "Select all", keys: `${CTRL}A`, off: !field.value, run: () => field.select() },
    ];
  }

  function copy(text) { // straight from the page, so that nothing new has to be let in to the clipboard
    const was = document.activeElement, field = make("textarea", { className: "unseen", value: text });
    (document.querySelector("dialog[open]") ?? document.body).append(field);
    field.select();
    document.execCommand("copy");
    field.remove();
    was?.focus?.();
  }

  addEventListener("contextmenu", (e) => {
    e.preventDefault();
    if (box.contains(e.target)) return;
    const { target, clientX: x, clientY: y } = e, field = target.closest("input[type=text], input[type=search]"), words = String(getSelection()).trim();
    if (field) {
      if (document.activeElement !== field) field.focus();
      return open(forField(field), x, y);
    }
    if (document.querySelector("dialog[open]")) return;
    const row = target.closest(".row");
    if (row) return jobMenu(Number(row.dataset.id), x, y);
    if (words && getSelection().containsNode(target, true)) return open([{ icon: "copy", label: "Copy", keys: `${CTRL}C`, run: () => copy(words) }], x, y);
    if (target.closest("#link-form, #start, .list")) open([{ icon: "paste", label: "Paste a link", keys: `${CTRL}V`, run: paste }], x, y);
  });

  return { open, copy, close: () => close() };
})();
