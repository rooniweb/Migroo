// =========================================================================
// Migroo frontend — vanilla JS conforme à docs/ui-design-spec.md
// Communique avec le backend FastAPI (REST + SSE).
// =========================================================================
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));
const el = (tag, cls, html) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (html !== undefined) e.innerHTML = html;
  return e;
};
const esc = (s) =>
  String(s ?? "").replace(/[&<>"]/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// ---------- Slugification (cohérente avec backend Python prévu) ----------
function slugify(filename) {
  if (!filename) return "src";
  // 1) retirer extension
  let name = filename.replace(/\.[^.]+$/, "");
  // 2) translit ASCII (retire accents)
  name = name.normalize("NFKD").replace(/[̀-ͯ]/g, "");
  // 3) lowercase + non-alphanum -> tiret
  name = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "");
  // 4) tronquer à ~25 chars sur frontière "-"
  if (name.length > 25) {
    const cut = name.slice(0, 25);
    const lastDash = cut.lastIndexOf("-");
    name = lastDash > 8 ? cut.slice(0, lastDash) : cut;
  }
  return name || "src";
}

function fileTypeIcon(filename) {
  const ext = (filename || "").split(".").pop().toLowerCase();
  return { pdf: "📄", docx: "📝", md: "📄", txt: "📃", pptx: "📊", xlsx: "📊" }[ext] || "📄";
}

// ---------- État global ----------
const state = {
  history: [],
  currentConvId: null,
  busy: false,
};
// Chargement + migration de l'ancien format (1 conversation = 1 échange)
try {
  const raw = JSON.parse(localStorage.getItem("migroo.history") || "[]");
  state.history = raw.map(normalizeConv);
} catch {
  state.history = [];
}

function saveHistory() {
  localStorage.setItem("migroo.history", JSON.stringify(state.history.slice(-50)));
}

// ---------- Authentification ----------
const authState = {
  enabled: false,
  token: localStorage.getItem("migroo.token") || "",
  user: null, // {login, prenom, nom, role, sources}
};

// fetch avec le token de session (header X-Auth-Token)
function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  if (authState.token) headers["X-Auth-Token"] = authState.token;
  return fetch(path, { ...opts, headers });
}

function initials(u) {
  return ((u.prenom?.[0] || "") + (u.nom?.[0] || u.login?.[0] || "?")).toUpperCase();
}

function applyUserToUI() {
  const u = authState.user;
  if (u) {
    $("#user-avatar").textContent = initials(u);
    $("#user-name").textContent = `${u.prenom} ${u.nom}`.trim() || u.login;
    $("#user-dept").textContent = (u.role === "admin" ? "Admin · " : "") + "Sonatel";
    $("#admin-btn").style.display = u.role === "admin" ? "" : "none";
  } else {
    $("#user-avatar").textContent = "—";
    $("#user-name").textContent = "Mode solo";
    $("#user-dept").textContent = "Sonatel";
    $("#admin-btn").style.display = "none";
  }
}

function showLogin(msg) {
  $("#login-overlay").style.display = "flex";
  const err = $("#login-error");
  if (msg) { err.textContent = msg; err.style.display = ""; }
  else err.style.display = "none";
  $("#login-user").focus();
}

function hideLogin() {
  $("#login-overlay").style.display = "none";
}

async function checkAuth() {
  const mode = await fetch("/api/auth-mode").then((r) => r.json()).catch(() => ({ enabled: false }));
  authState.enabled = mode.enabled;
  if (!authState.enabled) { applyUserToUI(); return true; }
  if (authState.token) {
    const me = await api("/api/me").then((r) => (r.ok ? r.json() : null)).catch(() => null);
    if (me && !me.anonymous) {
      authState.user = me.user;
      applyUserToUI();
      return true;
    }
    // token expiré
    authState.token = "";
    localStorage.removeItem("migroo.token");
  }
  showLogin();
  return false;
}

// ---------- Boot ----------
async function boot() {
  try {
    const h = await fetch("/api/health").then((r) => r.json());
    setStatus(h.ready);
  } catch {
    setStatus(false);
  }
  const ok = await checkAuth();
  if (!ok) return; // le login relancera boot()
  loadStats();
  loadDocuments();
  renderHistory();
}

function setStatus(ok) {
  $("#status-dot").className = "dot " + (ok ? "dot-on" : "dot-off");
  if (!ok) $("#model-name").textContent = "indisponible";
}

async function loadStats() {
  try {
    const s = await fetch("/api/stats").then((r) => r.json());
    $("#model-name").textContent = s.llm.model || s.llm.provider || "—";
    $("#tab-doc-count").textContent = s.documents ?? "—";
  } catch (e) {
    console.error("stats", e);
  }
}

async function loadDocuments() {
  const box = $("#docs-list");
  try {
    const d = await api("/api/documents").then((r) => r.json());
    box.innerHTML = "";
    if (!d.documents.length) {
      box.appendChild(el("p", "hint", "Aucun document indexé."));
      return;
    }
    d.documents.forEach((doc) => {
      const item = el("div", "doc-item");
      item.innerHTML =
        `<div class="doc-name">${esc(doc.fichier)}</div>` +
        `<div class="doc-meta">${esc(doc.source)} · ${doc.chunks} chunks</div>`;
      box.appendChild(item);
    });
  } catch (e) {
    box.innerHTML = "";
    box.appendChild(el("p", "hint", "Erreur de chargement."));
  }
}

// ---------- Historique (localStorage) ----------
// Modèle : une conversation = un fil de plusieurs échanges.
// { id, ts, title, exchanges: [{q, a, sources, trace, metrics, ts}] }
function normalizeConv(c) {
  if (Array.isArray(c.exchanges)) return c;
  // Migration de l'ancien format plat (1 conversation = 1 échange)
  return {
    id: c.id,
    ts: c.ts,
    title: c.q,
    exchanges: [{ q: c.q, a: c.a, sources: c.sources, trace: c.trace, metrics: c.metrics, ts: c.ts }],
  };
}

function currentConv() {
  return state.history.find((c) => c.id === state.currentConvId) || null;
}

function renderHistory() {
  const root = $("#history-list");
  root.innerHTML = "";
  if (!state.history.length) {
    root.appendChild(el("p", "hint", "Pose ta première question"));
    root.querySelector("p").style.padding = "0 12px";
    return;
  }
  const now = Date.now();
  const groups = { "AUJOURD'HUI": [], "CETTE SEMAINE": [], "PLUS ANCIEN": [] };
  state.history.slice().reverse().forEach((c) => {
    const age = now - c.ts;
    if (age < 86_400_000) groups["AUJOURD'HUI"].push(c);
    else if (age < 7 * 86_400_000) groups["CETTE SEMAINE"].push(c);
    else groups["PLUS ANCIEN"].push(c);
  });
  for (const [label, items] of Object.entries(groups)) {
    if (!items.length) continue;
    root.appendChild(el("div", "section-label", label));
    items.forEach((c) => {
      const title = c.title || c.exchanges?.[0]?.q || "(sans titre)";
      const n = c.exchanges?.length || 1;
      const it = el("div", "history-item" + (c.id === state.currentConvId ? " active" : ""));
      it.textContent = title.length > 55 ? title.slice(0, 55) + "…" : title;
      it.title = `${title}\n${n} échange${n > 1 ? "s" : ""}`;
      if (n > 1) {
        const badge = el("span", "conv-count", String(n));
        it.appendChild(badge);
      }
      it.onclick = () => loadConversation(c.id);
      root.appendChild(it);
    });
  }
}

function loadConversation(id) {
  const c = state.history.find((x) => x.id === id);
  if (!c) return;
  state.currentConvId = id;
  $("#messages").innerHTML = "";
  $$(".suggested").forEach((s) => s.remove());
  c.exchanges.forEach((ex) => renderOneExchange(ex));
  // Le tiroir droit reflète le dernier échange du fil
  const last = c.exchanges[c.exchanges.length - 1];
  renderSources(last?.sources || []);
  renderPipeline(last?.trace);
  renderHistory();
  scroll();
}

// ---------- Conversation ----------
// Rend UN échange et l'AJOUTE au fil (n'efface jamais les précédents).
function renderOneExchange(ex) {
  const messages = $("#messages");
  messages.querySelector(".welcome")?.remove();

  const userBlock = el("div", "msg user");
  userBlock.innerHTML = `<div class="question-text">${esc(ex.q)}</div>`;
  messages.appendChild(userBlock);

  const ansBlock = el("div", "msg assistant");
  ansBlock.innerHTML = `
    <div class="answer-label">
      <span class="answer-label-icon">✦</span>
      <span class="answer-label-text">RÉPONSE</span>
    </div>
    <div class="answer-text"></div>
  `;
  messages.appendChild(ansBlock);

  ansBlock.querySelector(".answer-text").innerHTML =
    injectCitations(ex.a || "", ex.sources || []);

  if (ex.metrics) renderMetrics(ansBlock, ex.metrics);
  renderExchangeSources(ansBlock, ex.sources || []);
  return ansBlock;
}

function scroll() {
  const m = $("#messages");
  m.scrollTop = m.scrollHeight;
}

// Insère les pilules de citation [N] nom-source dans le texte de réponse.
// Heuristique V1 (sans support backend) : on distribue les sources sur les
// fins de paragraphes pour matérialiser visuellement le lien réponse↔sources.
// (V2 : le backend renverra, pour chaque phrase, l'index des sources qui
//  l'appuient — on remplacera alors cette heuristique par les vraies positions.)
// Pilule inline façon Perplexity : juste le nom slug (le numéro vit dans le tiroir).
function citationPill(idx, slug) {
  return `<a class="citation" data-src="${idx}" title="Source ${idx + 1} · ${esc(slug)}">` +
         `${esc(slug)}</a>`;
}

// Nettoie les marqueurs de citation parasites de certains modèles
// (gpt-oss émet parfois 【4†L1-L4】 — format interne, jamais souhaité ici).
function stripArtifacts(text) {
  return String(text || "")
    .replace(/【[^】]*】/g, "")
    .replace(/‹[^›]*›/g, "")
    .replace(/[ \t]+([.,;:!?])/g, "$1");
}

function splitRow(line) {
  return line.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((c) => c.trim());
}

// Formatage inline — s est DÉJÀ échappé (sécurité XSS)
function mdInline(s) {
  return s
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<em>$2</em>");
}

// Rendu markdown minimal : titres, listes, tableaux, gras, code.
function renderMarkdown(text) {
  const lines = esc(stripArtifacts(text)).split("\n");
  const out = [];
  let i = 0;
  const isTableRow = (l) => /^\s*\|.*\|\s*$/.test(l);

  while (i < lines.length) {
    const line = lines[i];

    // Tableau : ligne d'en-tête suivie d'une ligne de séparation |---|---|
    if (isTableRow(line) && i + 1 < lines.length && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1])) {
      const header = splitRow(line);
      i += 2;
      const rows = [];
      while (i < lines.length && isTableRow(lines[i])) { rows.push(splitRow(lines[i])); i++; }
      out.push(
        '<table class="md-table"><thead><tr>' +
        header.map((h) => `<th>${mdInline(h)}</th>`).join("") +
        "</tr></thead><tbody>" +
        rows.map((r) => "<tr>" + r.map((c) => `<td>${mdInline(c)}</td>`).join("") + "</tr>").join("") +
        "</tbody></table>"
      );
      continue;
    }

    // Titre
    const h = line.match(/^(#{1,4})\s+(.*)$/);
    if (h) {
      const lvl = Math.min(h[1].length + 2, 6);
      out.push(`<h${lvl}>${mdInline(h[2])}</h${lvl}>`);
      i++; continue;
    }

    // Liste à puces
    if (/^\s*[-*]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(`<li>${mdInline(lines[i].replace(/^\s*[-*]\s+/, ""))}</li>`); i++;
      }
      out.push(`<ul>${items.join("")}</ul>`); continue;
    }

    // Liste numérotée
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(`<li>${mdInline(lines[i].replace(/^\s*\d+[.)]\s+/, ""))}</li>`); i++;
      }
      out.push(`<ol>${items.join("")}</ol>`); continue;
    }

    if (!line.trim()) { i++; continue; }

    // Paragraphe : on accumule jusqu'à une ligne vide ou une structure
    const para = [];
    while (
      i < lines.length && lines[i].trim() &&
      !/^\s*[-*]\s+/.test(lines[i]) && !/^#{1,4}\s/.test(lines[i]) &&
      !isTableRow(lines[i]) && !/^\s*\d+[.)]\s+/.test(lines[i])
    ) { para.push(lines[i]); i++; }
    out.push(`<p>${mdInline(para.join(" "))}</p>`);
  }
  return out.join("");
}

// Convertit les marqueurs [1] [2] écrits par le LLM en pastilles cliquables.
// Retourne le nombre de conversions (0 = le modèle n'a pas cité).
function convertModelCitations(root, slugs) {
  const N = slugs.length;
  let count = 0;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const targets = [];
  while (walker.nextNode()) {
    if (/\[\d+\]/.test(walker.currentNode.nodeValue)) targets.push(walker.currentNode);
  }
  targets.forEach((node) => {
    const frag = document.createDocumentFragment();
    let last = 0;
    const re = /\[(\d+)\]/g;
    let m;
    while ((m = re.exec(node.nodeValue)) !== null) {
      const idx = parseInt(m[1], 10) - 1;
      if (idx < 0 || idx >= N) continue; // référence hors périmètre → on laisse tel quel
      frag.appendChild(document.createTextNode(node.nodeValue.slice(last, m.index)));
      const a = document.createElement("a");
      a.className = "citation";
      a.dataset.src = String(idx);
      a.title = `Source ${idx + 1} · ${slugs[idx]}`;
      a.textContent = slugs[idx];
      frag.appendChild(a);
      last = m.index + m[0].length;
      count++;
    }
    if (count) {
      frag.appendChild(document.createTextNode(node.nodeValue.slice(last)));
      node.parentNode.replaceChild(frag, node);
    }
  });
  if (count) dedupeAdjacentCitations(root);
  return count;
}

// Le modèle cite souvent plusieurs extraits d'un MÊME document ([1] et [5]) :
// on n'affiche alors qu'une pastille pour éviter « doc-adoc-a ».
function dedupeAdjacentCitations(root) {
  root.querySelectorAll(".citation").forEach((pill) => {
    let prev = pill.previousSibling;
    // on saute les espaces purs entre deux pastilles
    while (prev && prev.nodeType === Node.TEXT_NODE && !prev.nodeValue.trim()) {
      prev = prev.previousSibling;
    }
    if (prev && prev.nodeType === Node.ELEMENT_NODE &&
        prev.classList?.contains("citation") &&
        prev.textContent === pill.textContent) {
      // supprime la pastille redondante et l'espace qui la précède
      let n = pill.previousSibling;
      pill.remove();
      while (n && n.nodeType === Node.TEXT_NODE && !n.nodeValue.trim()) {
        const p = n.previousSibling; n.remove(); n = p;
      }
    }
  });
}

function injectCitations(text, sources) {
  if (!text) return "";
  const html = renderMarkdown(text);
  if (!sources || !sources.length) return html;

  const slugs = sources.map((s) => slugify(s.fichier));
  const N = slugs.length;
  const holder = document.createElement("div");
  holder.innerHTML = html;

  // 1) Le modèle a cité explicitement ([1], [2]…) → on convertit ses marqueurs.
  //    C'est sémantiquement juste : il sait quelle source appuie quelle phrase.
  if (convertModelCitations(holder, slugs) > 0) return holder.innerHTML;

  // 2) Sinon seulement, repli sur l'heuristique de fin de paragraphe.
  const paras = Array.from(holder.children).filter((n) => n.tagName === "P");
  if (!paras.length) return holder.innerHTML;

  // Répartir les sources sur les paragraphes (round-robin) : chaque paragraphe
  // reçoit un ou plusieurs index de sources.
  const buckets = Array.from({ length: paras.length }, () => []);
  for (let k = 0; k < N; k++) buckets[k % paras.length].push(k);

  paras.forEach((p, i) => {
    const idxs = buckets[i];
    if (!idxs.length) return;
    p.appendChild(document.createTextNode(" "));

    if (idxs.length === 1) {
      // Une seule source → badge nommé
      const idx = idxs[0];
      const a = document.createElement("a");
      a.className = "citation";
      a.dataset.src = String(idx);
      a.title = `Source ${idx + 1} · ${slugs[idx]}`;
      a.textContent = slugs[idx];
      p.appendChild(a);
    } else {
      // Plusieurs sources → numéros en indices ¹²³
      const sup = document.createElement("sup");
      sup.className = "cite-group";
      idxs.forEach((idx) => {
        const a = document.createElement("a");
        a.className = "cite-num";
        a.dataset.src = String(idx);
        a.title = `Source ${idx + 1} · ${slugs[idx]}`;
        a.textContent = String(idx + 1);
        sup.appendChild(a);
      });
      p.appendChild(sup);
    }
  });
  return holder.innerHTML;
}

// Liste compacte des sources affichée sous chaque échange
function renderExchangeSources(container, sources) {
  if (!sources || !sources.length) return;
  const box = el("div", "exchange-sources");
  const items = sources
    .map((s, i) => {
      const slug = slugify(s.fichier);
      const loc = s.emplacement ? `<span class="ex-loc">${esc(s.emplacement)}</span>` : "";
      const tip = s.emplacement
        ? `${s.chemin || s.fichier} — ${s.emplacement}`
        : (s.chemin || s.fichier);
      return (
        `<button type="button" class="ex-src" data-src="${i}" title="${esc(tip)}">` +
        `<span class="ex-num">${i + 1}</span>${esc(slug)}${loc}</button>`
      );
    })
    .join("");
  box.innerHTML =
    `<div class="section-label">SOURCES (${sources.length})</div>` +
    `<div class="exchange-sources-list">${items}</div>`;
  container.appendChild(box);
}

function renderMetrics(container, m) {
  const bar = el("div", "metrics-bar");
  bar.innerHTML = `
    <span class="metric-item">⏱ ${(m.retrieval_ms + m.generation_ms) / 1000} s</span>
    <span class="metric-item">↑ ${m.tokens_out} tokens</span>
    <button class="metric-item clickable" id="copy-btn">⎘ Copier</button>
    <span class="metric-feedback">
      <button class="metric-item clickable" aria-label="Utile">👍</button>
      <button class="metric-item clickable" aria-label="Pas utile">👎</button>
    </span>
  `;
  container.appendChild(bar);
  bar.querySelector("#copy-btn")?.addEventListener("click", () => {
    const text = container.querySelector(".answer-text")?.textContent || "";
    navigator.clipboard?.writeText(text);
  });
}

function renderSources(sources) {
  const box = $("#sources-list");
  box.innerHTML = "";
  if (!sources.length) {
    box.appendChild(el("p", "hint", "Pose une question pour voir les sources."));
    return;
  }
  $(".drawer-title").innerHTML = `<span aria-hidden="true">📎</span> ${sources.length} sources`;
  sources.forEach((s, i) => {
    const slug = slugify(s.fichier);
    const dir = s.chemin ? s.chemin.substring(0, s.chemin.length - s.fichier.length).replace(/[\\/]+$/, "") : "";
    const card = el("div", "source-card");
    card.dataset.idx = i;
    card.dataset.path = s.chemin || "";
    card.innerHTML = `
      <span class="source-pill">
        <span class="num">${i + 1}</span>${esc(slug)}
      </span>
      <div class="source-title">${esc(s.fichier)}</div>
      <div class="source-meta">
        ${s.emplacement ? `<span class="loc-badge">${esc(s.emplacement)}</span>` : ""}
        ${esc(s.source)} · score ${Number(s.score).toFixed(3)}
      </div>
      ${dir ? `<div class="source-path" title="${esc(s.chemin || "")}">📁 ${esc(dir)}</div>` : ""}
      <div class="source-actions">
        <button type="button" class="src-open" data-path="${esc(s.chemin || "")}" title="Ouvrir dans l'explorateur">
          <span aria-hidden="true">📂</span> Ouvrir
        </button>
      </div>
    `;
    box.appendChild(card);
  });
}

// Ouverture explorateur via endpoint backend (Windows : explorer /select,)
async function openInExplorer(path) {
  if (!path) return;
  try {
    const r = await api(`/api/open?path=${encodeURIComponent(path)}`, { method: "POST" });
    if (!r.ok) {
      const data = await r.json().catch(() => ({}));
      alert(data.detail || "Impossible d'ouvrir le fichier.");
    }
  } catch (e) {
    alert("Erreur d'ouverture : " + e.message);
  }
}

function renderPipeline(trace) {
  const box = $("#pipeline-rows");
  box.innerHTML = "";
  if (!trace) {
    box.appendChild(el("p", "hint", "—"));
    return;
  }
  const rows = [
    ["◎ Dense", trace.dense.latency_ms, trace.dense.results.length],
    ["☰ BM25", trace.bm25.latency_ms, trace.bm25.results.length],
    ["⇄ Fusion RRF", trace.fusion.latency_ms, trace.fusion.kept],
  ];
  rows.forEach(([label, ms, n]) => {
    const r = el("div", "pipeline-row");
    r.innerHTML = `
      <span class="label"><span class="icon">${label.charAt(0)}</span>${esc(label.slice(2))}</span>
      <span class="value">${ms} ms · ${n}</span>
    `;
    box.appendChild(r);
  });
}

function renderSuggested(items) {
  // section relances suggérées sous le dernier .msg.assistant
  const last = $$(".msg.assistant").pop();
  if (!last) return;
  let panel = last.nextElementSibling;
  if (!panel || !panel.classList.contains("suggested")) {
    panel = el("div", "suggested");
    panel.innerHTML = `
      <div class="section-label">RELANCES SUGGÉRÉES</div>
      <div class="suggested-list"></div>
    `;
    last.insertAdjacentElement("afterend", panel);
  }
  const list = panel.querySelector(".suggested-list");
  list.innerHTML = "";
  items.forEach((q) => {
    const card = el("div", "suggested-item");
    card.innerHTML = `<span>${esc(q)}</span><span class="plus">+</span>`;
    card.onclick = () => ask(q);
    list.appendChild(card);
  });
}

// ---------- Envoi d'une question (SSE) ----------
function ask(q) {
  if (state.busy || !q.trim()) return;
  state.busy = true;
  $("#send-btn").disabled = true;
  $("#question").value = "";

  // On AJOUTE au fil courant : les échanges précédents restent affichés.
  const messages = $("#messages");
  messages.querySelector(".welcome")?.remove();
  $$(".suggested").forEach((s) => s.remove()); // les relances de l'échange précédent

  const userBlock = el("div", "msg user");
  userBlock.innerHTML = `<div class="question-text">${esc(q)}</div>`;
  messages.appendChild(userBlock);

  const ansBlock = el("div", "msg assistant");
  ansBlock.innerHTML = `
    <div class="answer-label">
      <span class="answer-label-icon">✦</span>
      <span class="answer-label-text">RÉPONSE</span>
    </div>
    <div class="answer-text streaming"></div>
  `;
  messages.appendChild(ansBlock);
  const answerText = ansBlock.querySelector(".answer-text");
  scroll();

  // Reset tiroir (il reflète toujours le dernier échange)
  $("#sources-list").innerHTML = "<p class='hint'>Recherche…</p>";
  $("#pipeline-rows").innerHTML = "<p class='hint'>—</p>";

  // Contexte conversationnel : les 3 derniers échanges DU FIL COURANT
  const conv = currentConv();
  const lastSix = (conv?.exchanges || []).slice(-3).flatMap((ex) => [
    { role: "user", content: ex.q },
    { role: "assistant", content: ex.a },
  ]);

  let answer = "";
  let sources = null;
  let trace = null;
  const hist = encodeURIComponent(JSON.stringify(lastSix));
  // EventSource ne peut pas envoyer de header → le token passe en query param.
  const tok = authState.token ? `&token=${encodeURIComponent(authState.token)}` : "";
  const es = new EventSource(`/api/ask?q=${encodeURIComponent(q)}&history=${hist}${tok}`);

  es.addEventListener("trace", (e) => {
    trace = JSON.parse(e.data);
    renderPipeline(trace);
  });
  es.addEventListener("sources", (e) => {
    sources = JSON.parse(e.data);
    renderSources(sources);
  });
  es.addEventListener("token", (e) => {
    answer += JSON.parse(e.data).t;
    answerText.textContent = answer;
    scroll();
  });
  es.addEventListener("done", (e) => {
    const stats = JSON.parse(e.data);
    answerText.classList.remove("streaming");
    answerText.innerHTML = injectCitations(answer, sources || []);
    renderMetrics(ansBlock, stats);
    renderExchangeSources(ansBlock, sources || []);

    // Suggestions simples — backend pourra les générer plus tard
    renderSuggested([
      "Peux-tu détailler le premier point ?",
      "Quels documents complètent cette réponse ?",
    ]);

    // Persister : nouvel échange rattaché au fil courant (créé si besoin)
    const exchange = { q, a: answer, sources, trace, metrics: stats, ts: Date.now() };
    let conv = currentConv();
    if (!conv) {
      conv = { id: Date.now().toString(36), ts: Date.now(), title: q, exchanges: [] };
      state.history.push(conv);
      state.currentConvId = conv.id;
    }
    conv.exchanges.push(exchange);
    saveHistory();
    renderHistory();

    es.close();
    state.busy = false;
    $("#send-btn").disabled = false;
  });
  es.onerror = () => {
    answerText.classList.remove("streaming");
    if (!answer) {
      const err = el("div", "error", "⚠️ Erreur de connexion au service. Réessaie dans un instant.");
      ansBlock.appendChild(err);
    }
    es.close();
    state.busy = false;
    $("#send-btn").disabled = false;
  };
}

// ---------- Listeners ----------
$("#ask-form").addEventListener("submit", (e) => {
  e.preventDefault();
  ask($("#question").value.trim());
});
// « Nouvelle question » = seul moyen de démarrer un nouveau fil.
$("#new-question-btn").addEventListener("click", () => {
  state.currentConvId = null;
  $("#messages").innerHTML = `
    <div class="welcome">
      <h2>Pose une question sur tes documents</h2>
      <p class="hint">Ex. « Quels sont les points clés de la stratégie de migration ? »</p>
    </div>
  `;
  $$(".suggested").forEach((s) => s.remove());
  $("#sources-list").innerHTML = "<p class='hint'>Pose une question pour voir les sources.</p>";
  $("#pipeline-rows").innerHTML = "<p class='hint'>—</p>";
  renderHistory();
  $("#question").focus();
});
// Clic sur une pilule de citation inline → highlight + scroll la carte source
document.addEventListener("click", (e) => {
  // badge nommé, numéro en indice, ou entrée de la liste sous l'échange
  const pill = e.target.closest(".citation, .cite-num, .ex-src");
  if (!pill) return;
  e.preventDefault();
  const idx = Number(pill.dataset.src);
  $$(".source-card").forEach((c) => c.classList.remove("highlight"));
  const card = document.querySelector(`.source-card[data-idx="${idx}"]`);
  if (card) {
    card.classList.add("highlight");
    card.scrollIntoView({ behavior: "smooth", block: "center" });
  }
});

$("#history-search-input").addEventListener("input", (e) => {
  const q = e.target.value.toLowerCase();
  $$(".history-item").forEach((it) => {
    it.style.display = it.textContent.toLowerCase().includes(q) ? "" : "none";
  });
});

// ---------- Onglets (Réponse / Documents / Pipeline) ----------
// Pour la V1 on toggle simplement le visuel "actif" + la vue à droite.
$$(".tab").forEach((tab) => {
  tab.addEventListener("click", () => {
    $$(".tab").forEach((t) => t.classList.remove("active"));
    tab.classList.add("active");
    const which = tab.dataset.tab;
    // Bascule le tiroir droit : Réponse/Documents → sources, Pipeline → pipeline seul
    const right = $("#sidebar-right");
    if (which === "documents") {
      right.dataset.view = "documents";
    } else if (which === "pipeline") {
      right.dataset.view = "pipeline";
    } else {
      right.dataset.view = "reponse";
    }
  });
});

// ---------- Toggle sidebars (sync avec .app pour le grid responsive) ----------
function toggleSide(side) {
  const aside = $(side === "left" ? "#sidebar-left" : "#sidebar-right");
  const app = $(".app");
  const isCollapsed = aside.classList.toggle("collapsed");
  app.classList.toggle(side === "left" ? "left-collapsed" : "right-collapsed", isCollapsed);
}
$("#toggle-sidebar")?.addEventListener("click", () => toggleSide("left"));
$(".drawer-header .icon-btn")?.addEventListener("click", () => toggleSide("right"));
// Boutons de réouverture quand sidebar pliée (rails)
$("#rail-open-left")?.addEventListener("click", () => toggleSide("left"));
$("#rail-open-right")?.addEventListener("click", () => toggleSide("right"));

// ---------- Bouton "Ouvrir dans l'explorateur" sur une carte source ----------
document.addEventListener("click", (e) => {
  const btn = e.target.closest(".src-open");
  if (!btn) return;
  e.stopPropagation(); // empêche le highlight du parent
  openInExplorer(btn.dataset.path);
});

// ---------- Clic sur une carte source → highlight + scroll inline ----------
document.addEventListener("click", (e) => {
  if (e.target.closest(".src-open")) return; // déjà géré au-dessus
  const card = e.target.closest(".source-card");
  if (!card) return;
  const idx = card.dataset.idx;
  $$(".source-card").forEach((c) => c.classList.remove("highlight"));
  card.classList.add("highlight");
  // Si une pilule de même index existe inline, la mettre en évidence brièvement
  const pill = document.querySelector(`.citation[data-src="${idx}"]`);
  if (pill) {
    pill.scrollIntoView({ behavior: "smooth", block: "center" });
    pill.style.boxShadow = "0 0 0 3px rgba(255,121,0,0.35)";
    setTimeout(() => (pill.style.boxShadow = ""), 1200);
  }
});

// ---------- Boutons de feedback 👍/👎 et Régénérer ----------
document.addEventListener("click", (e) => {
  const btn = e.target.closest(".metric-item.clickable");
  if (!btn) return;
  const label = btn.getAttribute("aria-label") || btn.textContent.trim();
  if (label === "Utile" || label === "Pas utile") {
    btn.style.color = "#FF7900";
    setTimeout(() => (btn.style.color = ""), 800);
  }
});

// =========================================================================
// Connexion
// =========================================================================
$("#login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const r = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ login: $("#login-user").value.trim(), password: $("#login-pass").value }),
  });
  if (!r.ok) {
    showLogin(r.status === 401 ? "Identifiants invalides." : "Erreur de connexion au service.");
    return;
  }
  const data = await r.json();
  authState.token = data.token;
  authState.user = data.user;
  localStorage.setItem("migroo.token", data.token);
  $("#login-pass").value = "";
  hideLogin();
  applyUserToUI();
  loadStats(); loadDocuments(); renderHistory();
});

// =========================================================================
// Modales génériques
// =========================================================================
$$(".modal-close").forEach((b) =>
  b.addEventListener("click", () => { $("#" + b.dataset.close).style.display = "none"; })
);
$$(".overlay").forEach((ov) =>
  ov.addEventListener("click", (e) => {
    if (e.target === ov && ov.id !== "login-overlay") ov.style.display = "none";
  })
);

// =========================================================================
// Paramètres utilisateur
// =========================================================================
function renderPersonalSources() {
  const box = $("#personal-sources");
  const sources = authState.user?.sources || [];
  box.innerHTML = sources.length ? "" : "<p class='hint'>Aucun répertoire personnel.</p>";
  sources.forEach((s) => {
    const row = el("div", "personal-source-row");
    row.innerHTML =
      `<div><div class="ps-name">${esc(s.name || "")}</div>` +
      `<div class="ps-path">${esc(s.path)}</div></div>` +
      `<button class="btn-ghost ps-remove" data-path="${esc(s.path)}">Retirer</button>`;
    box.appendChild(row);
  });
}

let statusPoll = null;
function pollPersonalStatus() {
  clearInterval(statusPoll);
  statusPoll = setInterval(async () => {
    const st = await api("/api/me/index-status").then((r) => r.json()).catch(() => null);
    const lbl = $("#personal-index-status");
    if (!st || st.state === "idle") { lbl.textContent = ""; return; }
    if (st.state === "running") {
      lbl.textContent = `Indexation… ${st.step || ""} ${st.files_done ?? ""}/${st.files_total ?? ""}`;
    } else if (st.state === "done") {
      lbl.textContent = `✓ ${st.files ?? "?"} fichier(s), ${st.chunks ?? "?"} chunks indexés`;
      clearInterval(statusPoll);
      loadDocuments(); loadStats();
    } else if (st.state === "error") {
      lbl.textContent = `⚠ ${st.error || "erreur"}`;
      clearInterval(statusPoll);
    }
  }, 1500);
}

$("#settings-btn").addEventListener("click", () => {
  if (authState.enabled && !authState.user) { showLogin(); return; }
  const u = authState.user;
  if (u) {
    $("#settings-avatar").textContent = initials(u);
    $("#settings-name").textContent = `${u.prenom} ${u.nom}`.trim() || u.login;
    $("#settings-role").textContent = `${u.login} · ${u.role}`;
  } else {
    $("#settings-avatar").textContent = "—";
    $("#settings-name").textContent = "Mode solo (users.yaml absent)";
    $("#settings-role").textContent = "répertoires gérés via config.yaml";
  }
  renderPersonalSources();
  $("#settings-overlay").style.display = "flex";
});

$("#logout-btn").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" }).catch(() => {});
  authState.token = ""; authState.user = null;
  localStorage.removeItem("migroo.token");
  $("#settings-overlay").style.display = "none";
  applyUserToUI();
  if (authState.enabled) showLogin();
});

$("#add-source-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const path = $("#new-source-path").value.trim();
  const name = $("#new-source-name").value.trim();
  if (!path) return;
  const r = await api("/api/me/sources", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path, name }),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) { alert(data.detail || "Erreur lors de l'ajout."); return; }
  authState.user.sources = data.sources;
  $("#new-source-path").value = ""; $("#new-source-name").value = "";
  renderPersonalSources();
  pollPersonalStatus();
});

document.addEventListener("click", async (e) => {
  const btn = e.target.closest(".ps-remove");
  if (!btn) return;
  const r = await api(`/api/me/sources?path=${encodeURIComponent(btn.dataset.path)}`, { method: "DELETE" });
  const data = await r.json().catch(() => ({}));
  if (r.ok) { authState.user.sources = data.sources; renderPersonalSources(); }
});

$("#reindex-me-btn").addEventListener("click", async () => {
  const r = await api("/api/me/reindex", { method: "POST" });
  if (r.ok) pollPersonalStatus();
  else alert((await r.json().catch(() => ({}))).detail || "Erreur.");
});

// =========================================================================
// Administration
// =========================================================================
async function renderAdmin() {
  const body = $("#admin-body");
  body.innerHTML = "<p class='hint'>Chargement…</p>";
  const r = await api("/api/admin/overview");
  if (!r.ok) { body.innerHTML = "<p class='hint'>Accès refusé.</p>"; return; }
  const d = await r.json();
  const owners = Object.entries(d.chunks_by_owner)
    .map(([o, n]) => `<tr><td>${esc(o === "global" ? "🌍 Base globale" : "👤 " + o)}</td><td class="num">${n}</td></tr>`)
    .join("");
  const users = d.users
    .map((u) => `<tr><td>${esc(u.prenom + " " + u.nom)}</td><td>${esc(u.login)}</td><td>${esc(u.role)}</td><td class="num">${(u.sources || []).length}</td></tr>`)
    .join("");
  const p = d.pipeline;
  body.innerHTML = `
    <div class="admin-grid">
      <div>
        <div class="section-label">INDEX (${d.chunks_total} chunks)</div>
        <table class="admin-table"><thead><tr><th>Espace</th><th>Chunks</th></tr></thead><tbody>${owners}</tbody></table>
      </div>
      <div>
        <div class="section-label">UTILISATEURS (${d.users.length})</div>
        <table class="admin-table"><thead><tr><th>Nom</th><th>Login</th><th>Rôle</th><th>Rép. perso</th></tr></thead><tbody>${users}</tbody></table>
        <p class="hint">Gestion des comptes : fichier <code>users.yaml</code> (redémarrer l'API après modification).</p>
      </div>
    </div>
    <div class="section-label" style="margin-top:14px;">PIPELINE</div>
    <table class="admin-table">
      <tbody>
        <tr><td>Embedder</td><td>${esc(p.embedder.model)} (${p.embedder.dim}d, ${esc(p.embedder.device)})</td></tr>
        <tr><td>LLM</td><td>${esc(p.llm.provider)} · ${esc(p.llm.model)}</td></tr>
        <tr><td>Vector store</td><td>${esc(p.vector_store.mode)} · ${esc(p.vector_store.collection)}</td></tr>
        <tr><td>Retrieval</td><td>dense=${p.retrieval.top_k_dense} · bm25=${p.retrieval.top_k_bm25} · final=${p.retrieval.top_k_final}</td></tr>
        <tr><td>Chunking</td><td>${p.chunking.chunk_size} car. · overlap ${p.chunking.chunk_overlap} · hiérarchique</td></tr>
      </tbody>
    </table>`;
}

$("#admin-btn").addEventListener("click", () => {
  $("#admin-overlay").style.display = "flex";
  renderAdmin();
});

$("#reindex-global-btn").addEventListener("click", async () => {
  if (!confirm("Ré-indexer la base globale ? (les documents personnels sont préservés)")) return;
  const r = await api("/api/admin/reindex-global", { method: "POST" });
  $("#admin-status").textContent = r.ok ? "Ré-indexation lancée…" : "Erreur.";
  if (r.ok) setTimeout(renderAdmin, 4000);
});

// ---------- Permettre clic sur le composeur entier pour focus l'input ----------
$(".composer").addEventListener("click", (e) => {
  if (e.target === e.currentTarget) $("#question").focus();
});

boot();
