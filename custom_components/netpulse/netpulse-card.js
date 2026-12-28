(() => {
  const themes = [
    "Original",
    "Original kompakt",
    "Minilinje",
    "Signal",
    "Nordlys",
    "Instrument",
    "Terminal",
    "Papir",
    "Ravglas",
    "Spektrum",
  ];
  const themesEn = [
    "Original", "Original compact", "Mini line", "Signal", "Northern lights",
    "Instrument", "Terminal", "Paper", "Amber glass", "Spectrum",
  ];
  const esc = (x) =>
    String(x ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll('"', "&quot;");
  const num = (n, d, a = 0, b = 100) =>
    Number.isFinite(n) ? Math.min(b, Math.max(a, n)) : d;
  const valid = (x) => /^#[0-9a-f]{6}$/i.test(x);
  const sensors = (h) =>
    Object.keys(h?.states || {}).filter(
      (k) =>
        k.startsWith("sensor.") &&
        (h.states[k].attributes?.netpulse_speed ||
          ("last_success" in (h.states[k].attributes || {}) &&
            "download" in h.states[k].attributes)),
    );
  const stub = (h) => ({
    type: "custom:netpulse-card",
    theme: 1,
    connections: sensors(h)
      .slice(0, 2)
      .map((entity) => ({ entity })),
  });
  function icon(type) {
    return `<svg viewBox="0 0 48 48" aria-hidden="true">${type === "satellite" ? '<path d="M25 25L15 42M6 42H35" stroke="#9eafb8" stroke-width="3" stroke-linecap="round"/><path d="M4 10L40 14L30 33Q8 31 4 10" fill="#b9c9cf" stroke="#d2e2e7"/><path d="M23 20L34 6" stroke="#90a5af" stroke-width="3"/><g fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round"><path d="M37 6Q42 8 42 13M39 2Q46 6 46 14"/></g><circle cx="34" cy="6" r="3" fill="currentColor"/>' : '<path d="M24 33V43M15 43H33" stroke="#aab9bf" stroke-width="3"/><rect x="3" y="10" width="42" height="25" rx="5" fill="#394e58" stroke="#94adb6"/><rect x="7" y="14" width="34" height="16" rx="3" fill="#142229"/>' + [12, 20, 28, 36].map((x) => `<circle cx="${x}" cy="22" r="2" fill="currentColor"/>`).join("")}</svg>`;
  }
  const css = `
:host{display:block;container-type:inline-size}
*{box-sizing:border-box}
ha-card{display:block;overflow:hidden;font-family:Roboto,Arial,sans-serif;background:var(--bg);color:var(--fg,#f1f5fa);border:none;box-shadow:none;border-radius:var(--r);font-size:var(--sz);font-variant-numeric:tabular-nums}
main{display:grid;grid-template-columns:repeat(var(--cols),minmax(0,1fr));align-items:stretch}
button{color:inherit;background:transparent;border:0;cursor:pointer;font:inherit;position:relative;display:flex;align-items:center;justify-content:center;text-align:left;gap:.65em;padding:var(--pad,.8em) .45em;min-width:0;overflow:hidden}
button+button:before{content:'';position:absolute;inset:20% auto 20% 0;width:1px;background:currentColor;opacity:.17}
button:hover{background:#849bbc12}
svg{width:var(--icon,39px);color:var(--accent);flex:none}
section{min-width:0;line-height:1.36;z-index:1}
header{display:flex;flex-direction:column;align-items:start;gap:.1em}
b,small,strong,aside{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
b{font-size:1.1em}
small{color:var(--accent);font-weight:650;font-size:.95em}
small:before{content:'';display:inline-block;width:.48em;height:.48em;background:currentColor;border-radius:50%;margin-right:.38em;vertical-align:.12em}
strong,aside{opacity:.72;font-size:.96em}
aside{font-size:.87em;font-weight:500}
i{font-style:normal}em{font-style:normal;font-size:.86em}
.t1,.t2,.t3{--pad:.49em}
:is(.t1,.t2,.t3) header{flex-direction:row;align-items:center;gap:.48em}
:is(.t1,.t2,.t3) b{font-size:1em}
:is(.t1,.t2,.t3) small{font-size:.82em}
:is(.t1,.t2,.t3) svg{width:var(--icon,27px)}
.t2 button{gap:.35em}
.t2 section{display:flex;flex-direction:column}
.t2 header{justify-content:space-between}
.t2 aside{font-size:.76em}
.t3 button{box-shadow:inset 0 -2px var(--accent)}
.t3 strong{color:var(--accent);opacity:1;font-family:monospace;font-size:.86em}
.t4 button{background:radial-gradient(ellipse at 10% 110%,#09cda643,transparent 70%),radial-gradient(ellipse at 100% -30%,#8963ed60,transparent 75%)}
.t4 svg{filter:drop-shadow(0 0 6px var(--accent))}
.t4 strong,.t5 strong,.t7 strong{opacity:1}
.t5 button{flex-direction:column;text-align:center;gap:.2em}
.t5 header,.t7 header,.t9 header{flex-direction:row;align-items:center;justify-content:space-between;gap:.6em}
.t5 strong{font-size:1.24em;letter-spacing:-.035em;margin:.22em 0}
.t5 i:first-child{color:#75d7ff}
.t5 i+i{color:#eab886}
.t6{font-family:monospace;--fg:#8cfbc6}
.t6 button{background:repeating-linear-gradient(#67f99b08 0 1px,transparent 1px 4px)}
.t6 b:before{content:'> '}
.t6 strong{opacity:1}
.t7{--fg:#222f42}
.t7 b{font-family:Georgia,serif}
.t7 strong{border-top:1px solid #27334c30;padding-top:.32em;margin-top:.32em}
.t8 button{background:linear-gradient(165deg,#ffc37528,transparent 48%);box-shadow:inset 0 0 0 1px #ffc57827}
.t8 strong{color:#ffcb83;opacity:1;font:600 .86em/1.7 monospace}
.t9 main{grid-template-columns:1fr}
.t9 button{padding:var(--pad,.55em) 1em;justify-content:start}
.t9 section{display:grid;grid-template-columns:1fr 1.15fr;align-items:center;width:100%;column-gap:1em}
.t9 aside{grid-column:2}
.t9 button+button:before{inset:0 4% auto;width:92%;height:1px}
.meter{height:5px;border-radius:2px;display:flex;gap:3px;margin:.45em 0}
.meter span{background:var(--accent);width:100%;opacity:.14}
.meter span.lit{opacity:1}
strong{white-space:normal;text-wrap:balance;overflow:visible}
i,em{white-space:nowrap}
.t2 header{gap:1em}
.t2 aside{display:inline}
.t2 button{padding-block:var(--pad,.26em)}
.t9 .meter{align-self:center}
aside{white-space:normal;text-wrap:balance}
@container(max-width:440px){button{gap:.38em}svg{max-width:28px}ha-card{font-size:min(var(--sz),2.85cqw)}}
@container(max-width:355px){main{grid-template-columns:1fr}ha-card{font-size:var(--sz)}button+button:before{inset:0 10% auto;height:1px;width:80%}.t9 section{display:block}.t9 header{justify-content:start}}
`;
  const colors = [
    "#303237",
    "#303237",
    "#1a2029",
    "#152332",
    "#151b34",
    "#202b37",
    "#091c17",
    "#f5f2eb",
    "#31251d",
    "#172330",
  ];
  class Card extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
    }
    static getConfigElement() {
      return document.createElement("netpulse-editor");
    }
    static getStubConfig(h) {
      return stub(h);
    }
    setConfig(c) {
      this.c = c;
      this.prev = null;
      this.draw();
    }
    set hass(h) {
      this.h = h;
      this.draw();
    }
    getCardSize() {
      return [1, 2, 3].includes(this.c?.theme) ? 1 : 2;
    }
    draw() {
      if (!this.c || !this.h) return;
      const c = this.c,
        t = num(c.theme, 1, 0, 9) | 0,
        links = c.connections?.slice(0, 2) || [],
        h = this.h;
      const refs = links.flatMap((x) => [
        h.states[x.entity],
        h.states[x.status],
      ]);
      refs.push(h.language);
      if (
        this.prev &&
        refs.length === this.prev.length &&
        refs.every((x, i) => x === this.prev[i])
      )
        return;
      this.prev = refs;
      const bg = valid(c.background) ? c.background : colors[t];
      const style = `--bg:color-mix(in srgb,${bg} ${num(c.opacity, 100)}%,transparent);--cols:${links.length || 1};--sz:${num(c.size, 13, 9, 22)}px;--r:${num(c.radius, 10)}px;${c.padding != null ? "--pad:" + num(c.padding, 10) + "px;" : ""}${c.icon_size != null ? "--icon:" + num(c.icon_size, 32) + "px;" : ""}`;
      const html = links
        .map((x, i) => {
          const s = refs[i * 2],
            a = s?.attributes || {},
            raw = refs[i * 2 + 1]?.state || "unknown";
          const da = h.language?.startsWith("da");
          const status = x.status ? raw : a.status || "unknown";
          const state = status.toLowerCase(),
            ok = ["aktiv", "active", "on", "online", "ok"].includes(state);
          const accent = ok
            ? t === 7
              ? "#157153"
              : "#52df96"
            : state === "standby"
              ? t === 7
                ? "#235fb3"
                : "#75b6ff"
              : ["offline", "off", "failed"].includes(state)
                ? "#ff696c"
                : t === 7
                  ? "#725e33"
                  : "#d4b989";
          const label =
            {
              unknown: da ? "Ukendt" : "Unknown",
              unavailable: da ? "Utilgængelig" : "Unavailable",
              ok: "Test OK",
              failed: da ? "Testfejl" : "Test failed",
              skipped: da ? "Sprunget over" : "Skipped",
            }[state] || status;
          const f = (n) =>
            Number.isFinite(n)
              ? String(Number(n.toFixed(num(c.decimals, 2, 0, 2))))
              : "—";
          const when = new Date(a.last_success || "");
          const date = Number.isFinite(+when)
            ? new Intl.DateTimeFormat("en-GB", {
                timeZone: h.config?.time_zone,
                day: "2-digit",
                month: "2-digit",
                hour: "2-digit",
                minute: "2-digit",
              })
                .format(when)
                .replace(",", "")
            : "";
          const name =
            x.name ||
            s?.attributes?.friendly_name?.replace(/ (Speed|Hastighed)$/i, "") ||
            "NetPulse";
          const metric = `<i>↓ ${f(a.download)}</i> <i>↑ ${f(a.upload)}</i> <em>Mbit/s</em>`;
          const details = [
            c.ping !== false
              ? (a.ping == null ? "—" : Math.round(a.ping)) + " ms"
              : "",
            c.time !== false ? date : "",
          ]
            .filter(Boolean)
            .join(" · ");
          const warning =
            a.download_degraded || a.upload_degraded ||
            ["skipped", "failed"].includes(a.status) ||
            ["unknown", "unavailable"].includes(s?.state);
          const meter =
            t === 5 || t === 9
              ? `<div class="meter" title="Download / ${num(x.max, 1000, 1, 100000)} Mbit/s">${Array.from({ length: 20 }, (_, j) => `<span class="${j * 5 < (100 * a.download) / num(x.max, 1000, 1, 100000) ? "lit" : ""}"></span>`).join("")}</div>`
              : "";
          return `<button style="--accent:${accent}" data-index="${i}" title="${esc(name + " · " + details)}">${c.icons === false || [2, 6, 7].includes(t) ? "" : icon(x.icon || "fiber")}<section><header><b>${esc(name)}</b>${c.status === false ? "" : `<small>${esc(label)}</small>`}</header><strong>${warning ? "⚠ " : ""}${metric}</strong>${meter}<aside>${esc(details)}</aside>${c.quality ? `<aside>J ${f(a.jitter)} ms · ${f(a.loss)}%</aside>` : ""}</section></button>`;
        })
        .join("");
      this.shadowRoot.innerHTML = `<style>${css}</style><ha-card class="t${t}" style="${style}"><main>${html || (h.language?.startsWith("da") ? "<button>Vælg en NetPulse-sensor</button>" : "<button>Select a NetPulse sensor</button>")}</main></ha-card>`;
      this.shadowRoot.querySelectorAll("button").forEach(
        (el, i) =>
          (el.onclick = () => {
            if (links[i]?.entity)
              this.dispatchEvent(
                new CustomEvent("hass-more-info", {
                  detail: { entityId: links[i].entity },
                  bubbles: true,
                  composed: true,
                }),
              );
          }),
      );
    }
  }
  class Editor extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
    }
    set hass(h) {
      const first = !this.h || h.language !== this.h.language;
      this.h = h;
      if (first) this.render();
    }
    setConfig(c) {
      if (JSON.stringify(this.c) === JSON.stringify(c)) return;
      this.c = structuredClone(c);
      this.render();
    }
    save(redraw = false) {
      if (redraw) this.render();
      this.dispatchEvent(
        new CustomEvent("config-changed", {
          detail: { config: structuredClone(this.c) },
          bubbles: true,
          composed: true,
        }),
      );
    }
    render() {
      if (!this.h || !this.c) return;
      const root = this.shadowRoot,
        c = this.c,
        da = this.h.language?.startsWith("da"),
        l = (a, b) => (da ? a : b);
      const opened = [...root.querySelectorAll("details")].map((e) => e.open);
      const group = (i, title, body) =>
        `<details ${(opened[i] ?? i === 0) ? "open" : ""}><summary>${title}</summary>${body}</details>`;
      const field = (key, label, value, list) =>
        `<label>${label}<input data-key="${key}" value="${esc(value)}" ${list ? 'list="' + list + '"' : ""}></label>`;
      const range = (key, title, min, max, d) =>
        `<label>${title} <output>${c[key] ?? d}</output><input type="range" min="${min}" max="${max}" data-key="${key}" value="${c[key] ?? d}"></label>`;
      const links = (c.connections ??= []);
      root.innerHTML = `<style>
:host{display:block;color:var(--primary-text-color,#edf4fa);font:14px Roboto,Arial,sans-serif;--line:var(--divider-color,#ffffff22);--blue:var(--primary-color,#66c6ff)}
*{box-sizing:border-box}
details{border:1px solid var(--line);border-radius:12px;margin:9px 0;padding:0 12px 10px}
details:not([open]){padding-bottom:0}
summary{padding:15px 2px;font-weight:600;cursor:pointer}
summary::marker{color:var(--blue)}
details[open]{border-color:color-mix(in srgb,var(--blue) 45%,var(--line));background:color-mix(in srgb,var(--blue) 4%,transparent)}
details[open] summary{color:var(--blue)}
button[data-theme]{text-align:left;padding:11px 9px}
button[aria-pressed=true]::after{content:"✓";float:right}
:focus-visible{outline:2px solid var(--blue);outline-offset:2px}
label{display:block;font-size:12px;margin:8px 0}
input,select,button{display:block;color:inherit;background:color-mix(in srgb,currentColor 5%,transparent);border:1px solid var(--line);border-radius:8px;width:100%;min-width:0;padding:9px;font:inherit;margin-top:5px}
option{background:var(--card-background-color,#242933)}
button,select{cursor:pointer}button:hover,button[aria-pressed=true]{color:var(--blue);border-color:var(--blue);background:color-mix(in srgb,var(--blue) 12%,transparent)}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px 8px}
input[type=range],input[type=color]{padding:0;accent-color:var(--blue);height:26px}
input[type=checkbox]{accent-color:var(--blue);display:inline;width:16px;vertical-align:middle;margin:0 6px 0 0}
output{float:right;color:var(--blue)}
article{border-top:1px solid var(--line);padding:8px 0}
.remove{color:#ff8185}
</style>
${group(0, l("Tema", "Theme"), `<div class="grid">${(da ? themes : themesEn).map((n, i) => `<button data-theme="${i}" aria-pressed="${(c.theme ?? 1) === i}">${n}</button>`).join("")}</div>`)}
${group(1, l("Forbindelser", "Connections") + " · " + links.length + "/2", links.map((x, i) => `<article data-index="${i}">${field("entity", l("Hastighedssensor", "Speed sensor"), x.entity, "speeds")}${field("status", l("Statussensor · valgfri", "Status sensor · optional"), x.status, "states")}<div class="grid">${field("name", l("Navn", "Name"), x.name)}<label>${l("Ikon", "Icon")}<select data-key="icon"><option value="fiber">Fiber</option><option value="satellite" ${x.icon === "satellite" ? "selected" : ""}>${l("Satellit", "Satellite")}</option></select></label></div>${field("max", l("Skala", "Scale") + " · Mbit/s", x.max ?? 1000)}<button class="remove" data-remove="${i}">${l("Fjern forbindelse", "Remove connection")}</button></article>`).join("") + (links.length < 2 ? `<button id="add">＋ ${l("Tilføj forbindelse", "Add connection")}</button>` : ""))}
${group(
  2,
  l("Visning", "Display"),
  `<div class="grid">${Object.entries({
    icons: l("Ikoner", "Icons"),
    status: "Status",
    ping: "Ping",
    time: l("Tidspunkt", "Time"),
    quality: l("Jitter og tab", "Jitter and loss"),
  })
    .map(
      ([k, n]) =>
        `<label><input type="checkbox" data-key="${k}" ${(c[k] ?? k !== "quality") ? "checked" : ""}>${n}</label>`,
    )
    .join("")}</div>${range("decimals", l("Decimaler", "Decimals"), 0, 2, 2)}`,
)}
${group(3, l("Størrelse og baggrund", "Size and background"), `<div class="grid">${range("size", l("Tekst", "Text"), 9, 22, 13)}${range("icon_size", l("Ikon", "Icon"), 12, 64, 32)}${range("padding", l("Indre afstand", "Padding"), 0, 30, 9)}${range("radius", l("Afrunding", "Radius"), 0, 40, 10)}${range("opacity", l("Opacitet", "Opacity"), 0, 100, 100)}<label>${l("Baggrund", "Background")}<input type="color" data-key="background" value="${valid(c.background) ? c.background : colors[c.theme ?? 1]}"></label></div><button id="reset">${l("Nulstil udseende", "Reset appearance")}</button>`)}
<datalist id="speeds"></datalist><datalist id="states"></datalist>`;
      for (const [id, items] of [
        ["speeds", sensors(this.h)],
        [
          "states",
          Object.keys(this.h.states).filter((k) =>
            /^(sensor|binary_sensor|input_boolean)\./.test(k),
          ),
        ],
      ]) {
        const list = root.getElementById(id);
        root.querySelectorAll('[list="' + id + '"]').forEach(
          (el) =>
            (el.onfocus = () => {
              if (!list.children.length)
                list.innerHTML = items
                  .map((k) => `<option value="${esc(k)}"></option>`)
                  .join("");
            }),
        );
      }
      root.querySelectorAll("[data-theme]").forEach(
        (b) =>
          (b.onclick = () => {
            c.theme = +b.dataset.theme;
            this.save(true);
          }),
      );
      root.querySelectorAll("[data-remove]").forEach(
        (b) =>
          (b.onclick = () => {
            links.splice(+b.dataset.remove, 1);
            this.save(true);
          }),
      );
      const add = root.getElementById("add");
      if (add)
        add.onclick = () => {
          links.push({
            entity:
              sensors(this.h).find((k) => !links.some((x) => x.entity === k)) ||
              "",
          });
          this.save(true);
        };
      root.getElementById("reset").onclick = () => {
        for (const k of [
          "size",
          "padding",
          "radius",
          "opacity",
          "background",
          "icon_size",
        ])
          delete c[k];
        this.save(true);
      };
      root.querySelectorAll("[data-key]").forEach((el) => {
        const key = el.dataset.key;
        el[
          el.type === "range" || el.type === "color" ? "oninput" : "onchange"
        ] = () => {
          const item = el.closest("article"),
            obj = item ? links[+item.dataset.index] : c;
          obj[key] =
            el.type === "checkbox"
              ? el.checked
              : el.type === "range" || key === "max"
                ? +el.value
                : el.value.trim();
          if (el.type === "range") el.previousElementSibling.value = el.value;
          this.save();
        };
      });
    }
  }
  if (!customElements.get("netpulse-card")) {
    customElements.define("netpulse-editor", Editor);
    customElements.define("netpulse-card", Card);
    window.customCards = window.customCards || [];
    window.customCards.push({
      type: "netpulse-card",
      name: "NetPulse",
      description: "NetPulse · 1–2 WAN",
      preview: true,
    });
  }
  window.netpulseThemeNames = themesEn;
})();
