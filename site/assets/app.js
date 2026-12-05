"use strict";

/* Shadow Slave reader — vanilla JS, no build step. */

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const KEYS = {
  lang: "ss:lang",
  theme: "ss:theme",
  scale: "ss:scale",
  font: "ss:font",
  progress: "ss:progress",
};

const app = $("#app");

const state = {
  index: null,
  lang: localStorage.getItem(KEYS.lang) || "en",
  theme: localStorage.getItem(KEYS.theme) || (window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"),
  scale: parseFloat(localStorage.getItem(KEYS.scale)) || 1,
  font: localStorage.getItem(KEYS.font) || "serif",
  progress: readJSON(KEYS.progress, null),
  order: [],
  byN: new Map(),
  volByN: new Map(),
  current: null,
  tts: { active: false, chunks: [], i: 0, lang: "en" },
};

/* ---------- Small helpers ---------- */

function readJSON(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch (_) {
    return fallback;
  }
}

function writeJSON(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch (_) {
    /* storage may be unavailable */
  }
}

function esc(value) {
  return String(value == null ? "" : value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function pad4(n) {
  return String(n).padStart(4, "0");
}

function stripPrefix(title) {
  const stripped = String(title || "").replace(
    /^(?:Chapter|Capítulo|Capitulo)\s+\d+\s*[:.\-–]\s*/i,
    ""
  );
  return stripped.trim() || String(title || "");
}

function volName(vol) {
  if (!vol) return "";
  return state.lang === "es" && vol.name_es ? vol.name_es : vol.name;
}

let toastTimer = null;
function toast(message) {
  const el = $("#toast");
  if (!el) return;
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.hidden = true;
  }, 3200);
}

/* ---------- Theme / typography ---------- */

function applyTheme() {
  document.documentElement.dataset.theme = state.theme;
}

function applyReadingStyle() {
  document.documentElement.dataset.font = state.font;
  document.documentElement.style.setProperty("--reader-scale", String(state.scale));
}

function toggleTheme() {
  state.theme = state.theme === "dark" ? "light" : "dark";
  localStorage.setItem(KEYS.theme, state.theme);
  applyTheme();
  updateToolbar();
}

function toggleFont() {
  state.font = state.font === "serif" ? "sans" : "serif";
  localStorage.setItem(KEYS.font, state.font);
  applyReadingStyle();
  updateToolbar();
}

function changeScale(delta) {
  const next = Math.round((state.scale + delta) * 10) / 10;
  state.scale = Math.min(1.8, Math.max(0.8, next));
  localStorage.setItem(KEYS.scale, String(state.scale));
  applyReadingStyle();
  updateToolbar();
}

/* ---------- Routing ---------- */

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "");
  const [pathPart, query] = raw.split("?");
  const params = new URLSearchParams(query || "");
  const segs = pathPart.split("/").filter(Boolean);
  return { segs, params };
}

function setLang(lang) {
  if (lang !== "en" && lang !== "es") return;
  state.lang = lang;
  localStorage.setItem(KEYS.lang, lang);
  const { segs } = parseHash();
  if (segs[0] === "chapter" && segs[1]) {
    const target = `#/chapter/${segs[1]}?lang=${lang}`;
    if (location.hash !== target) {
      location.hash = target;
      updateToolbar();
      return;
    }
  }
  updateToolbar();
  render();
}

/* ---------- Data ---------- */

function buildDerived() {
  state.order = state.index.chapters.map((c) => c.n).sort((a, b) => a - b);
  state.byN = new Map(state.index.chapters.map((c) => [c.n, c]));
  state.volByN = new Map();
  for (const vol of state.index.volumes) {
    for (const n of vol.chapters) state.volByN.set(n, vol);
  }
}

async function fetchChapter(n, lang) {
  try {
    const res = await fetch(`data/ch/${lang}/${pad4(n)}.json`, { cache: "no-store" });
    if (!res.ok) return null;
    return await res.json();
  } catch (_) {
    return null;
  }
}

/* ---------- Rendering ---------- */

async function render() {
  if (!state.index) return;
  stopTTS();
  state.current = null;

  const { segs, params } = parseHash();
  const qlang = params.get("lang");
  if (qlang === "en" || qlang === "es") {
    state.lang = qlang;
    localStorage.setItem(KEYS.lang, qlang);
  }
  updateToolbar();

  if (segs[0] === "chapter" && segs[1] !== undefined) {
    await renderReader(parseInt(segs[1], 10));
  } else if (segs[0] === "volume" && segs[1]) {
    renderVolume(segs[1]);
  } else {
    renderHome();
  }
}

function chapterLink(n) {
  const c = state.byN.get(n);
  if (!c) return "";
  const title = (state.lang === "es" ? c.es : c.en) || c.en || c.es || `Capítulo ${n}`;
  let tag = "";
  if (state.lang === "es" && !c.es) {
    tag = '<span class="tag missing">solo EN</span>';
  } else if (state.lang === "en" && !c.en) {
    tag = '<span class="tag missing">solo ES</span>';
  }
  return (
    `<li><a class="chapter-link" href="#/chapter/${n}?lang=${state.lang}">` +
    `<span class="cn">${n}</span>` +
    `<span class="ct">${esc(stripPrefix(title))}</span>${tag}</a></li>`
  );
}

function renderHome() {
  const meta = state.index.meta;
  const cover = meta.cover
    ? `<img class="cover" src="${esc(meta.cover)}" alt="Portada de ${esc(meta.title)}" />`
    : "";
  const cont = state.progress
    ? `<a class="continue" href="#/chapter/${state.progress.n}?lang=${state.progress.lang || state.lang}">Continuar leyendo · cap. ${state.progress.n}</a>`
    : "";

  app.innerHTML =
    `<section class="hero">` +
    cover +
    `<div class="hero-info">` +
    `<h1>${esc(meta.title)}</h1>` +
    `<p class="author">${esc(meta.author)}</p>` +
    `<p class="desc">${esc(meta.description)}</p>` +
    `<div class="stats"><span>${meta.counts.en} capítulos EN</span><span>${meta.counts.es} capítulos ES</span></div>` +
    cont +
    `<div class="disclaimer-card">${esc(meta.disclaimer)}</div>` +
    `</div></section>` +
    `<div class="searchbar"><input id="search" type="search" placeholder="Buscar por número o título…" autocomplete="off" aria-label="Buscar capítulo" /></div>` +
    `<div id="search-results"></div>` +
    `<div id="volumes" class="volumes"></div>`;

  renderVolumes();
  bindSearch();
}

function renderVolumes() {
  const container = $("#volumes");
  if (!container) return;
  container.innerHTML = state.index.volumes
    .map(
      (vol) =>
        `<details class="volume" data-vol="${esc(vol.id)}">` +
        `<summary>` +
        `<span class="vname">${esc(volName(vol))}</span>` +
        `<span class="vrange">cap. ${vol.start}–${vol.end}</span>` +
        `<span class="vbadge">ES ${vol.es_count}/${vol.chapters.length}</span>` +
        `</summary>` +
        `<ul class="chapter-list" data-filled="0"></ul>` +
        `</details>`
    )
    .join("");

  const details = $$("details.volume", container);
  details.forEach((det) => {
    det.addEventListener("toggle", () => {
      if (det.open) fillVolume(det);
    });
  });
  if (details[0]) {
    details[0].open = true;
    fillVolume(details[0]);
  }
}

function fillVolume(det) {
  const list = $(".chapter-list", det);
  if (!list || list.dataset.filled === "1") return;
  const vol = state.index.volumes.find((v) => v.id === det.dataset.vol);
  if (!vol) return;
  list.innerHTML = vol.chapters.map(chapterLink).join("");
  list.dataset.filled = "1";
}

function bindSearch() {
  const input = $("#search");
  const results = $("#search-results");
  const volumes = $("#volumes");
  if (!input || !results || !volumes) return;

  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    if (!q) {
      results.innerHTML = "";
      volumes.style.display = "";
      return;
    }
    volumes.style.display = "none";
    const matches = state.index.chapters
      .filter((c) => {
        if (String(c.n) === q) return true;
        const title = (state.lang === "es" ? c.es || c.en : c.en || c.es) || "";
        return title.toLowerCase().includes(q);
      })
      .slice(0, 200);

    if (!matches.length) {
      results.innerHTML = '<p class="empty">Sin resultados.</p>';
      return;
    }
    results.innerHTML =
      `<p class="result-count">${matches.length} resultado(s)</p>` +
      `<ul class="result-list">${matches.map((c) => chapterLink(c.n)).join("")}</ul>`;
  });
}

function renderVolume(id) {
  const vol = state.index.volumes.find((v) => v.id === id);
  if (!vol) {
    app.innerHTML = '<div class="empty">Volumen no encontrado. <a href="#/">Volver</a></div>';
    return;
  }
  app.innerHTML =
    `<div class="page-head">` +
    `<a class="back" href="#/">← Biblioteca</a>` +
    `<h1>${esc(volName(vol))}</h1>` +
    `<span class="tag">cap. ${vol.start}–${vol.end}</span>` +
    `</div>` +
    `<ul class="chapter-list page-list">${vol.chapters.map(chapterLink).join("")}</ul>`;
}

function renderBlocks(blocks) {
  return (blocks || [])
    .map(([kind, text]) => {
      if (kind === "hr") {
        return '<div class="scene-break" role="separator" aria-hidden="true">* * *</div>';
      }
      if (kind === "blockquote") {
        return `<blockquote><p>${esc(text)}</p></blockquote>`;
      }
      return `<p>${esc(text)}</p>`;
    })
    .join("");
}

async function renderReader(n) {
  const entry = state.byN.get(n);
  if (!entry) {
    app.innerHTML = `<div class="empty">Capítulo ${n} no encontrado. <a href="#/">Volver</a></div>`;
    return;
  }

  const tryOrder = state.lang === "es" ? ["es", "en"] : ["en", "es"];
  let loaded = null;
  for (const lang of tryOrder) {
    if (!entry[lang]) continue;
    const data = await fetchChapter(n, lang);
    if (data) {
      loaded = { data, lang };
      break;
    }
  }
  if (!loaded) {
    app.innerHTML = `<div class="empty">No hay contenido disponible para el capítulo ${n}. <a href="#/">Volver</a></div>`;
    return;
  }

  const { data, lang } = loaded;
  let notice = "";
  if (lang !== state.lang) {
    notice =
      state.lang === "es"
        ? "Este capítulo aún no está traducido al español. Mostrando el original en inglés."
        : "Este capítulo solo está disponible en español.";
  }

  const vol = state.volByN.get(n);
  const idx = state.order.indexOf(n);
  const prev = idx > 0 ? state.order[idx - 1] : undefined;
  const next = idx >= 0 && idx < state.order.length - 1 ? state.order[idx + 1] : undefined;

  const saved = readJSON(KEYS.progress, null);
  const restoreRatio = saved && saved.n === n && saved.lang === lang ? saved.ratio || 0 : 0;
  state.current = { n, lang };
  state.progress = { n, lang, ratio: restoreRatio };
  writeJSON(KEYS.progress, state.progress);

  const crumb = vol
    ? `<a class="crumb" href="#/volume/${esc(vol.id)}">${esc(volName(vol))}</a>`
    : `<a class="crumb" href="#/">Biblioteca</a>`;

  app.innerHTML =
    `<div class="reader">` +
    `<div class="reader-top">` +
    crumb +
    `<div class="reader-lang" role="group" aria-label="Idioma del capítulo">` +
    `<button type="button" data-set-lang="en" class="${lang === "en" ? "active" : ""}" ${entry.en ? "" : "disabled"}>EN</button>` +
    `<button type="button" data-set-lang="es" class="${lang === "es" ? "active" : ""}" ${entry.es ? "" : "disabled"}>ES</button>` +
    `</div></div>` +
    (notice ? `<div class="notice">${esc(notice)}</div>` : "") +
    `<h1 class="chapter-title">${esc(data.title)}</h1>` +
    `<article class="reader-body" id="reader-body">${renderBlocks(data.blocks)}</article>` +
    `<nav class="reader-nav">` +
    (prev !== undefined
      ? `<a href="#/chapter/${prev}?lang=${state.lang}">← Cap. ${prev}</a>`
      : "<span></span>") +
    `<a class="to-vol" href="${vol ? `#/volume/${esc(vol.id)}` : "#/"}">Índice</a>` +
    (next !== undefined
      ? `<a href="#/chapter/${next}?lang=${state.lang}">Cap. ${next} →</a>`
      : "<span></span>") +
    `</nav></div>`;

  $$("[data-set-lang]", app).forEach((btn) =>
    btn.addEventListener("click", () => setLang(btn.dataset.setLang))
  );

  window.scrollTo({ top: 0 });
  if (restoreRatio > 0) {
    requestAnimationFrame(() => {
      const max = document.documentElement.scrollHeight - window.innerHeight;
      if (max > 0) window.scrollTo({ top: max * restoreRatio });
    });
  }
  updateTTSButton();
}

/* ---------- Toolbar ---------- */

function bindToolbar() {
  $$(".lang-toggle button").forEach((btn) =>
    btn.addEventListener("click", () => setLang(btn.dataset.lang))
  );
  const themeBtn = $("#btn-theme");
  const fontBtn = $("#btn-font");
  const incBtn = $("#btn-font-inc");
  const decBtn = $("#btn-font-dec");
  const ttsBtn = $("#btn-tts");
  if (themeBtn) themeBtn.addEventListener("click", toggleTheme);
  if (fontBtn) fontBtn.addEventListener("click", toggleFont);
  if (incBtn) incBtn.addEventListener("click", () => changeScale(0.1));
  if (decBtn) decBtn.addEventListener("click", () => changeScale(-0.1));
  if (ttsBtn) ttsBtn.addEventListener("click", toggleTTS);
}

function updateToolbar() {
  $$(".lang-toggle button").forEach((btn) =>
    btn.classList.toggle("active", btn.dataset.lang === state.lang)
  );
  const themeBtn = $("#btn-theme");
  if (themeBtn) {
    themeBtn.textContent = state.theme === "dark" ? "☀" : "🌙";
    themeBtn.title = state.theme === "dark" ? "Tema claro" : "Tema oscuro";
  }
  const fontBtn = $("#btn-font");
  if (fontBtn) {
    fontBtn.classList.toggle("active", state.font === "sans");
    fontBtn.title = state.font === "serif" ? "Tipografía sin serifa" : "Tipografía con serifa";
  }
  updateTTSButton();
}

/* ---------- Text to speech ---------- */

function updateTTSButton() {
  const btn = $("#btn-tts");
  if (!btn) return;
  btn.classList.toggle("active", state.tts.active);
  btn.textContent = state.tts.active ? "⏹" : "🔊";
  btn.title = state.tts.active ? "Detener lectura" : "Leer en voz alta";
}

function toggleTTS() {
  if (state.tts.active) {
    stopTTS();
    return;
  }
  const body = document.getElementById("reader-body");
  if (!body) {
    toast("Abre un capítulo para escuchar.");
    return;
  }
  if (!("speechSynthesis" in window)) {
    toast("Tu navegador no soporta lectura en voz alta.");
    return;
  }
  const text = $$("p", body)
    .map((p) => p.textContent.trim())
    .filter(Boolean)
    .join(" ");
  if (!text) {
    toast("No hay texto para leer.");
    return;
  }
  const lang = state.current ? state.current.lang : state.lang;
  state.tts = { active: true, chunks: splitForSpeech(text), i: 0, lang };
  updateTTSButton();
  speakNext();
}

function splitForSpeech(text) {
  const sentences = text.match(/[^.!?…]+[.!?…]+["'»”)]?|\S[^.!?…]*$/g) || [text];
  const chunks = [];
  let buffer = "";
  for (const raw of sentences) {
    const sentence = raw.trim();
    if (!sentence) continue;
    if (buffer && (buffer + " " + sentence).length > 240) {
      chunks.push(buffer);
      buffer = sentence;
    } else {
      buffer = buffer ? `${buffer} ${sentence}` : sentence;
    }
  }
  if (buffer) chunks.push(buffer);
  return chunks;
}

function pickVoice(lang) {
  if (!window.speechSynthesis) return null;
  const prefix = lang.slice(0, 2).toLowerCase();
  const voices = window.speechSynthesis.getVoices();
  return voices.find((v) => v.lang && v.lang.toLowerCase().startsWith(prefix)) || null;
}

function speakNext() {
  const tts = state.tts;
  if (!tts.active) return;
  if (tts.i >= tts.chunks.length) {
    stopTTS();
    return;
  }
  const utterance = new SpeechSynthesisUtterance(tts.chunks[tts.i++]);
  utterance.lang = tts.lang === "es" ? "es-ES" : "en-US";
  const voice = pickVoice(utterance.lang);
  if (voice) utterance.voice = voice;
  utterance.rate = 1;
  utterance.onend = () => {
    if (state.tts.active && state.tts === tts) speakNext();
  };
  utterance.onerror = () => {
    if (state.tts.active) stopTTS();
  };
  window.speechSynthesis.speak(utterance);
}

function stopTTS() {
  if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  state.tts = { active: false, chunks: [], i: 0, lang: state.lang };
  updateTTSButton();
}

/* ---------- Keyboard ---------- */

function goNeighbor(delta) {
  const { segs } = parseHash();
  const n = parseInt(segs[1], 10);
  const idx = state.order.indexOf(n);
  if (idx < 0) return;
  const target = state.order[idx + delta];
  if (target !== undefined) {
    location.hash = `#/chapter/${target}?lang=${state.lang}`;
  }
}

document.addEventListener("keydown", (event) => {
  const target = event.target;
  if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)) {
    return;
  }
  const { segs } = parseHash();
  if (segs[0] !== "chapter" || segs[1] === undefined) return;
  if (event.key === "ArrowLeft") {
    event.preventDefault();
    goNeighbor(-1);
  } else if (event.key === "ArrowRight") {
    event.preventDefault();
    goNeighbor(1);
  } else if (event.key === "Escape") {
    location.hash = "#/";
  }
});

/* ---------- Progress on scroll ---------- */

let scrollTimer = null;
window.addEventListener(
  "scroll",
  () => {
    if (!state.current || scrollTimer) return;
    scrollTimer = setTimeout(() => {
      scrollTimer = null;
      if (!state.current) return;
      const max = document.documentElement.scrollHeight - window.innerHeight;
      const ratio = max > 0 ? Math.min(1, Math.max(0, window.scrollY / max)) : 0;
      state.progress = { n: state.current.n, lang: state.current.lang, ratio };
      writeJSON(KEYS.progress, state.progress);
    }, 250);
  },
  { passive: true }
);

/* ---------- Init ---------- */

async function init() {
  applyTheme();
  applyReadingStyle();

  try {
    const res = await fetch("data/index.json", { cache: "no-cache" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    state.index = await res.json();
  } catch (err) {
    app.innerHTML =
      `<div class="empty">No se pudo cargar el índice del sitio (${esc(err.message || err)}).<br>` +
      `Genera el sitio con <code>python build_site.py</code>.</div>`;
    return;
  }

  buildDerived();
  bindToolbar();
  updateToolbar();

  const disclaimer = $("#disclaimer");
  if (disclaimer && state.index.meta.disclaimer) {
    disclaimer.textContent = state.index.meta.disclaimer;
  }

  window.addEventListener("hashchange", render);
  render();
}

document.addEventListener("DOMContentLoaded", init);
