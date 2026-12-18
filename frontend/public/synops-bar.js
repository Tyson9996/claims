/* <synops-bar app="claims"></synops-bar>
   Shared SynOps Health top bar. Framework-agnostic web component.
   Apps are reached from the Agent Catalog (no app tabs here); the bar shows the platform brand,
   the current app's name and a link back to the catalog. App names/URLs come from <portal>/apps.json. */
(function () {
  if (customElements.get("synops-bar")) return;

  const SCRIPT_SRC = (document.currentScript && document.currentScript.src) || "";
  const PORTAL = window.SYNOPS_PORTAL_URL || (SCRIPT_SRC ? new URL("..", SCRIPT_SRC).href.replace(/\/$/, "") : "");

  const FALLBACK = [
    { id: "catalog", name: "Agent Catalog", url: PORTAL + "/" },
    { id: "intake", name: "Intelligent Intake", url: PORTAL + "/intake/" },
    { id: "pc", name: "Policy Codification", url: PORTAL + "/pc/" },
    { id: "brain", name: "SynOps Brain", url: PORTAL + "/brain/" },
    { id: "claims", name: "Claims Audit", url: PORTAL + "/claims-dtp/claims" },
    { id: "dtp", name: "DTP Catalyst", url: PORTAL + "/claims-dtp/dtp-inventory" },
    { id: "cd", name: "Contract Drafting", url: PORTAL + "/cd/" },
    { id: "ar", name: "AR Reconciliation", url: PORTAL + "/ar/" }
  ];

  let appsPromise = null;
  function loadApps() {
    if (!appsPromise) {
      appsPromise = (PORTAL ? fetch(PORTAL + "/apps.json", { cache: "no-store" }).then(r => (r.ok ? r.json() : Promise.reject())) : Promise.reject())
        .then(j => (Array.isArray(j.apps) && j.apps.length ? j.apps : FALLBACK))
        .catch(() => FALLBACK);
    }
    return appsPromise;
  }

  const CSS = `
    :host{display:block;font-family:Graphik,"Segoe UI",Arial,sans-serif;--h:var(--sx-bar-h,56px)}
    .bar{height:var(--h);display:flex;align-items:center;gap:16px;padding:0 20px;background:#fff;border-bottom:1px solid #E6E0EE;box-sizing:border-box}
    a{color:inherit;text-decoration:none}
    .brand{display:flex;align-items:center;gap:10px;white-space:nowrap}
    .gt{color:#A100FF;font-weight:900;font-size:24px;line-height:1}
    .bn{font-weight:700;font-size:15px;color:#1A1A1A}
    .sep{width:1px;height:22px;background:#E6E0EE}
    .an{font-weight:600;font-size:14px;color:#7500C0;white-space:nowrap}
    .sp{flex:1}
    .back{display:flex;align-items:center;gap:6px;padding:7px 13px;border:1px solid #E6E0EE;border-radius:999px;font-size:13px;color:#460073;white-space:nowrap;transition:.15s}
    .back:hover{background:#F7F2FC;border-color:#BE82FF}
    .av{width:32px;height:32px;border-radius:50%;background:#460073;color:#fff;display:grid;place-items:center;font-size:12px;font-weight:600;flex:none}
    .slot{display:flex;align-items:center;gap:8px}
  `;

  class SynOpsBar extends HTMLElement {
    static get observedAttributes() { return ["app", "initials", "appname"]; }
    constructor() { super(); this.attachShadow({ mode: "open" }); }
    connectedCallback() { this.render(); }
    attributeChangedCallback() { if (this.isConnected) this.render(); }
    async render() {
      const apps = await loadApps();
      const cur = this.getAttribute("app") || "";
      const me = apps.find(a => a.id === cur);
      const catalog = apps.find(a => a.id === "catalog") || FALLBACK[0];
      const initials = this.getAttribute("initials") || "BC";
      const custom = this.getAttribute("appname");
      const meName = custom || (me && me.name);
      const inApp = (me && me.id !== "catalog") || !!custom;
      this.shadowRoot.innerHTML = `<style>${CSS}</style>
        <div class="bar" part="bar">
          <a class="brand" href="${catalog.url || "/"}" title="SynOps Health · Agent Catalog">
            <span class="gt">&gt;</span><span class="bn">SynOps Health</span>
          </a>
          ${inApp ? `<span class="sep"></span><span class="an">${meName}</span>` : ""}
          <span class="sp"></span>
          <div class="slot"><slot></slot></div>
          ${inApp ? `<a class="back" href="${catalog.url || "/"}"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 18l-6-6 6-6"/></svg>Agent Catalog</a>` : ""}
          <div class="av" title="Signed in">${initials}</div>
        </div>`;
    }
  }
  customElements.define("synops-bar", SynOpsBar);
})();
