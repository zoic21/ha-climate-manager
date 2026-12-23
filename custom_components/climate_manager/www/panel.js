// Standalone HA panel. No remote dependencies or HTML interpolation.
const tabs = ["Vue d’ensemble", "Pièces", "Plannings", "Analyse", "Configuration"];
const days = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"];
const labels = new Map(
  Object.entries({
    home: "Confort",
    idle: "Éco",
    night: "Nuit",
    away: "Absent",
    vacances: "Vacances",
    fixed: "Fixe",
    off: "Arrêt",
  }),
);
const sources = {
  schedule: "Planning",
  night: "Mode nuit",
  away: "Absence",
  vacation: "Vacances",
  anticipation: "Retour anticipé",
  window: "Fenêtre ouverte",
  rule: "Règle",
  manual: "Manuel",
  pending: "En attente",
};
const colors = new Map(
  Object.entries({
    home: "#e9964c",
    idle: "#53aa92",
    night: "#849de0",
    away: "#8b96a5",
    vacances: "#bc87c7",
  }),
);
const profileIcons = new Map([
  ["home", "weather-sunny"],
  ["idle", "leaf"],
  ["night", "weather-night"],
  ["away", "home-outline"],
]);
const climateRange = { min: 10, max: 25, step: 0.5 };
const profile = (key) => labels.get(key) || key || "—";
const temp = (n) =>
  n === "off" ? "Arrêt" : typeof n === "number" ? n.toLocaleString("fr-FR") + " °C" : "—";
const clock = (n) => [Math.floor(n / 60), n % 60].map((v) => String(v).padStart(2, "0")).join(":");
const newWeek = () => Array.from({ length: 7 }, () => []);

// Expose the private schedule only to the native condition editor. HA's pickers
// consume the Lit "states" context, while condition rows receive hass directly.
const internalSchedule = {
  entity_id: "schedule.internal",
  state: "unknown",
  attributes: { friendly_name: "Planning de la pièce", icon: "mdi:calendar-clock", target: null },
};
const editorStates = new WeakMap();
function withSchedule(states) {
  if (!editorStates.has(states))
    editorStates.set(
      states,
      new Proxy(states, {
        get: (all, key) => (key === internalSchedule.entity_id ? internalSchedule : all[key]),
        has: (all, key) => key === internalSchedule.entity_id || key in all,
        ownKeys: (all) =>
          internalSchedule.entity_id in all
            ? Reflect.ownKeys(all)
            : [...Reflect.ownKeys(all), internalSchedule.entity_id],
        getOwnPropertyDescriptor: (all, key) =>
          key === internalSchedule.entity_id
            ? { configurable: true, enumerable: true, value: internalSchedule }
            : Reflect.getOwnPropertyDescriptor(all, key),
      }),
    );
  return editorStates.get(states);
}
const editorHass = (hass) =>
  Object.assign(Object.create(hass), { states: withSchedule(hass.states) });

function el(tag, cls, ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}
const row = (...items) => el("div", "row", ...items);
const grid = (...items) => el("div", "grid", ...items);
const note = (text) => el("p", "muted", text);
const card = (title, ...items) => el("ha-card", "", el("h2", "", title), ...items);
function dayTrack(slots) {
  const track = el("div", "track");
  for (const s of slots) {
    const segment = el("span");
    const caption = typeof s.target === "number" ? temp(s.target) : profile(s.target);
    segment.title = clock(s.start) + " – " + clock(s.end) + " · " + caption;
    Object.assign(segment.style, {
      left: s.start / 14.4 + "%",
      width: (s.end - s.start) / 14.4 + "%",
      background: colors.get(s.target) || "#ad81cc",
    });
    track.append(segment);
  }
  return track;
}

function icon(name, slot) {
  const item = el("ha-icon");
  item.icon = name;
  item.setAttribute("aria-hidden", "true");
  if (slot) item.slot = slot;
  return item;
}

function iconButton(label, name, action) {
  const b = el("ha-icon-button", "", icon("mdi:" + name));
  b.label = label;
  b.onclick = action;
  return b;
}

function dropdown(trigger, options) {
  trigger.slot = "trigger";
  const menu = el("ha-dropdown", "", trigger);
  options.forEach(([label, , symbol], index) => {
    const option = el("ha-dropdown-item", "", icon(symbol, "icon"), label);
    option.value = String(index);
    menu.append(option);
  });
  menu.addEventListener("wa-select", (e) => options[e.detail.item.value][1]());
  return menu;
}

function listEntry(start, headline, supportingText, action) {
  start.slot = "start";
  const item = el("ha-list-item-button", "", start, icon("mdi:chevron-right", "end"));
  Object.assign(item, {
    headline,
    supportingText,
    wrapHeadline: true,
    wrapSupportingText: true,
    onclick: action,
  });
  return item;
}

function symbol(name, color) {
  const bubble = el("span", "room-symbol", icon(name));
  bubble.style.setProperty("--room-color", color || "#849da8");
  return bubble;
}

function roomIcon(hass, room) {
  const entity = hass.entities?.[room.climate];
  const area = entity?.area_id || hass.devices?.[entity?.device_id]?.area_id;
  const assigned = hass.areas?.[area]?.icon || hass.states[room.climate]?.attributes.icon;
  if (assigned) return assigned;
  const name = room.name.toLowerCase();
  if (/salon|séjour/.test(name)) return "mdi:sofa";
  if (/cuisine/.test(name)) return "mdi:silverware-fork-knife";
  if (/bureau/.test(name)) return "mdi:desk";
  if (/enfant/.test(name)) return "mdi:teddy-bear";
  if (/chambre/.test(name)) return "mdi:bed-double";
  if (/bain|douche|sdb/.test(name)) return "mdi:shower-head";
  return "mdi:home-thermometer-outline";
}

function localTime(formatter, date) {
  const parts = Object.fromEntries(
    formatter.formatToParts(date).map(({ type, value }) => [type, value]),
  );
  return {
    day: (new Date(Date.UTC(parts.year, parts.month - 1, parts.day)).getUTCDay() + 6) % 7,
    date: parts.year + "-" + parts.month + "-" + parts.day,
    minute: Number(parts.hour) * 60 + Number(parts.minute),
  };
}

function alertBox(text, type = "error") {
  const box = el("ha-alert", "", text);
  box.alertType = type;
  return box;
}
function button(label, fn, kind = "") {
  const btn = el("ha-button", "", label);
  btn.type = "button";
  btn.appearance = kind === "primary" ? "accent" : "plain";
  if (kind === "danger") btn.variant = "danger";
  btn.onclick = fn;
  return btn;
}
function field(label, value, set, options = {}) {
  const input = el("ha-input");
  Object.assign(input, { label, type: "text", value: String(value ?? "") }, options);
  if (input.type === "number" && options.min >= 0)
    input.inputmode = options.step === 1 ? "numeric" : "decimal";
  input.oninput = () => {
    const value = input.value;
    set(input.type === "number" && value !== "" ? Number(value) : value);
  };
  return input;
}
const entityField = (name, label, domain, multiple = false) => ({
  name,
  label,
  selector: { entity: { filter: { domain }, multiple } },
});
const style = `
:host{display:block;color:var(--primary-text-color);background:var(--primary-background-color);height:calc(100dvh - var(--safe-area-inset-top,0px) - var(--safe-area-inset-bottom,0px));overflow:auto;scroll-padding-bottom:85px;font:inherit;}
*{box-sizing:border-box;min-width:0}
header{background:var(--app-header-background-color);color:var(--app-header-text-color);padding:4px 12px;display:flex;align-items:center;gap:8px;min-height:var(--header-height,56px);font-size:var(--ha-font-size-xl,20px)}
header ha-icon-button{color:inherit}
main{width:min(1080px,100%);margin:auto;padding:0 16px 24px}
ha-tab-group{display:block;width:min(1048px,calc(100% - 32px));margin:0 auto 16px}
h1,h2,h3,p{margin:0}h1{font-size:var(--ha-font-size-2xl,22px);margin:12px 0}h2{font-size:var(--ha-font-size-xl,20px);font-weight:500}h3{font-size:var(--ha-font-size-m,15px)}
.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.row>ha-selector,.row>ha-input{flex:1 1 152px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr));gap:16px;align-items:start}
ha-card,article,.conditions{display:flex;flex-direction:column;gap:16px;overflow-wrap:anywhere}
ha-card{padding:20px}article{padding:14px;border:1px solid var(--divider-color);border-radius:var(--ha-border-radius-lg,12px)}
main>ha-card,main>.row,main>.grid,main>ha-alert{margin-bottom:16px}
ha-button{max-width:100%;align-self:center}ha-button::part(label){white-space:normal;overflow-wrap:anywhere}
ha-selector,ha-form,ha-code-editor,ha-input{display:block;width:100%}
ha-code-editor{--code-editor-max-height:50vh}
.muted,small{font-size:var(--ha-font-size-s,13px);line-height:1.5;color:var(--secondary-text-color)}
ha-card.compact{gap:0;align-self:stretch;padding:18px 18px 4px;box-shadow:0 2px 6px #00000005;line-height:1.35}
.room-symbol{height:44px;width:44px;display:grid;place-items:center;flex:none;border-radius:50%;background:color-mix(in srgb,var(--room-color) 17%,transparent);color:color-mix(in srgb,var(--room-color) 68%,var(--primary-text-color))}
.room-top,.values,.mode,.next,.room-actions{display:flex;align-items:center}
.room-top{gap:10px}
.mode{flex-shrink:0;min-height:44px}
.mode::part(base){flex-direction:row-reverse;gap:7px}
.mode::part(label){margin:0;font:500 14px/1.2 var(--primary-font-family,sans-serif)}
.room-title{flex:1}
.room-title h2{font-size:18px;line-height:1.25}
.room-title .sim{color:var(--ha-color-text-primary-normal,var(--primary-color));font-weight:500}
.values{gap:12px;margin:18px 0 10px}
.value{flex:1;display:grid;line-height:1.3;gap:2px}
.value+.value{padding-left:22px;border-left:1px solid var(--divider-color)}
.value strong{font-weight:500;font-size:26px;font-variant-numeric:tabular-nums;letter-spacing:-.4px}
.value+.value strong{font-weight:400}
.reason{gap:8px;font-size:14px;font-weight:500}
.reason>span{display:flex;align-items:center;gap:8px}
.reason>span::before{content:"";flex:none;width:9px;height:9px;border-radius:50%;background:var(--room-color)}
.reason small{margin-left:auto;font-weight:400}
.mini-info{display:grid;gap:12px;margin:15px 0}
.mini-info .track{height:7px;border-radius:4px}
.timeline{position:relative;margin:2px 0;overflow:visible}
.timeline::after{content:"";position:absolute;left:var(--now);width:3px;height:15px;top:-4px;transform:translateX(-50%);background:var(--primary-text-color);box-shadow:0 0 0 1.5px var(--card-background-color);border-radius:2px}
.next{color:var(--secondary-text-color);font-size:14px;gap:6px;--mdc-icon-size:17px}
.compact>p,.compact>ha-alert{margin:0 0 12px}
.room-actions{justify-content:space-around;flex-wrap:wrap;border-top:1px solid var(--divider-color);padding:4px 0 0;margin-top:auto;--mdc-icon-size:18px}
/* Room settings */
.sheet-top,.sheet-title,.profile,.detail-top{display:flex;align-items:center;gap:10px}
.sheet-top{padding:10px 12px 10px 18px;gap:6px;flex-direction:row;--ha-icon-button-size:44px}
.sheet-top .room-symbol{margin-right:5px}
.sheet-picker{flex:1}
.sheet-picker ha-dropdown{display:block;width:fit-content;max-width:100%}
.sheet-picker ha-button{display:block;--ha-button-height:30px;--mdc-icon-size:18px}
.sheet-picker ha-button::part(base){padding:0;height:auto;min-height:30px;font-size:19px;color:var(--primary-text-color)}
.sheet-picker ha-button::part(label),.profile .custom::part(label){text-align:left;line-height:1.25}
@media(max-width:550px){
 .plan-label{display:none}
 .plan-button::part(base){padding:0;gap:0;min-width:44px}
}
.sheet-picker small{display:flex;align-items:center;gap:6px}
.sheet-picker small::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--success-color)}
.sheet-picker small.sim::before{background:var(--primary-color)}
.sheet{gap:14px}
.sheet-side{display:grid;gap:14px}
.sheet ha-card{gap:0;padding:0;overflow:hidden;--ha-row-item-gap:10px;--ha-row-item-padding-inline:16px;--ha-row-item-padding-block:10px}
.sheet ha-list-item-button+ha-list-item-button,.profile+.profile,.profile+ha-list-nav{border-top:1px solid var(--divider-color)}
.sheet ha-list-item-button::part(headline){font-weight:500;overflow-wrap:anywhere}
.sheet ha-list-item-button::part(supporting-text){overflow-wrap:anywhere}
.sheet ha-icon[slot=end]{color:var(--secondary-text-color);--mdc-icon-size:18px}
.sheet .room-symbol{width:34px;height:34px;--mdc-icon-size:19px}
.sheet-title{padding:4px 8px 0 16px;justify-content:space-between}
.sheet-title h2,.detail-top h2{font-size:18px}
.sheet-title ha-icon-button{--ha-icon-button-size:44px;color:var(--primary-color)}
.sheet .muted{margin:6px 16px 12px}
.profile{padding:9px 16px;font-weight:500}
.profile ha-control-number-buttons{width:148px;height:44px;flex:none;margin-left:auto;font-size:16px;--control-number-buttons-background-color:var(--primary-color);--control-number-buttons-background-opacity:.09;--control-number-buttons-border-radius:22px}
.profile .custom{flex:1}
.profile .custom::part(base){padding:0;justify-content:start;height:auto;min-height:44px;--mdc-icon-size:16px}
.priority{width:28px;height:28px;display:grid;place-items:center;border-radius:50%;background:var(--secondary-background-color);color:var(--secondary-text-color);font-weight:500}
.detail{max-width:720px;margin:14px auto;gap:14px}
.detail>.row{align-items:flex-start}
.detail>.row>ha-selector:first-child{flex-basis:190px}
.detail>.row>ha-selector:nth-child(2),.detail>.row>ha-input:nth-child(2){flex:1 1 98px}
main:has(.detail)+footer>.row{max-width:680px}
.detail-top{margin:-6px 0 0 -8px}
.detail .conditions{display:grid;gap:10px}

@media(max-width:550px){
 .sheet-top{padding:9px 6px 9px 12px;gap:2px}
 .sheet-top .room-symbol{margin-right:7px}
 .sheet,.sheet-side{gap:10px}
 .sheet ha-card{--ha-row-item-padding-inline:12px;--ha-row-item-gap:8px;--ha-row-item-padding-block:8px}
 .sheet-title{padding:1px 5px 0 12px}
 .profile{padding:5px 12px;gap:8px}
 .profile ha-control-number-buttons{width:138px;font-size:15px}
 .sheet .room-symbol{width:30px;height:30px}
}
.spacer{flex:1}
footer{position:sticky;bottom:0;padding:12px 16px;background:var(--card-background-color);box-shadow:0 -4px 20px #0001;z-index:3}
footer>.row{max-width:1048px;margin:auto}
.track{display:flex;overflow:hidden;border-radius:6px;height:20px;background:#53aa9238;flex:1;position:relative}.track span{position:absolute;height:100%;border-right:1px solid #fff6}
.day{display:grid;grid-template-columns:110px 1fr;gap:10px;align-items:center}
.week{display:grid;gap:4px}
.times{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
@media(max-width:550px){ha-card.compact{padding:14px 14px 4px}.values{margin-top:14px}.room-title h2{font-size:17px}}
@media(max-width:375px){.profile:has(.custom) .room-symbol{display:none}.room-top{gap:8px}.mode::part(base){flex-direction:column;gap:2px}.mode::part(label){font-size:12px}}
[hidden]{display:none!important}
@media(max-width:550px){main{padding:0 10px 12px}ha-card{padding:14px}article{padding:12px 14px}.row{gap:8px}header{font-size:18px;padding:4px}footer{padding:8px 10px}footer p{display:none}.day{grid-template-columns:100px 1fr}}
`;

class ClimateManagerPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.tab = 0;
    this.index = 0;
    this.day = 0;
    this.plan = 0;
    this.yaml = "";
    this.status = {};
    this.errors = new Set();
    this.jsonEditors = new WeakSet();
    this.readings = new Map();
    this.dirty = false;
  }
  set hass(value) {
    // Ambient readings do not trigger a new controller decision.
    for (const [id, output] of this.readings) {
      const current = value.states[id];
      if (current !== this.ha?.states[id])
        output.textContent = temp(current?.attributes.current_temperature);
    }
    this.ha = value;
    for (const input of this.shadowRoot.querySelectorAll(
      "ha-form, ha-selector, ha-code-editor, ha-menu-button",
    )) {
      input.hass = input.selector?.condition ? editorHass(value) : value;
    }
    if (this.isConnected && !this.session) this.connect();
  }
  set narrow(value) {
    this._narrow = value;
    for (const control of this.shadowRoot.querySelectorAll(
      "ha-menu-button, ha-form, ha-selector",
    )) {
      control.narrow = value;
    }
  }
  get narrow() {
    return this._narrow;
  }
  connectedCallback() {
    if (this.ha && !this.session) this.connect();
  }
  disconnectedCallback() {
    clearTimeout(this.clockTimer);
    this.session = null;
    this.unsubscribe?.();
    this.unsubscribe = null;
  }
  call(command, args = {}) {
    return this.ha.callWS({ type: "climate_manager/" + command, ...args });
  }
  async connect() {
    const token = (this.session = {});
    try {
      if (!this.dirty && !this.detail) this.load(await this.call("get"));
      if (this.session !== token) return;
      this.render();
      const stop = await this.ha.connection.subscribeMessage(
        (update) => {
          if (this.session !== token || this.busy) return;
          if (this.revision !== update.revision) {
            this.message(
              "Configuration modifiée ailleurs. Rechargez pour obtenir la nouvelle version.",
            );
            return;
          }
          this.status = update.status;
          if ([0, 3].includes(this.tab) && !this.dirty && !this.detail) this.render();
        },
        { type: "climate_manager/subscribe" },
      );
      if (this.session !== token) stop();
      else this.unsubscribe = stop;
    } catch (e) {
      this.shadowRoot.replaceChildren(
        el("style", "", style),
        card(
          "Connexion indisponible",
          note(e.message),
          button("Réessayer", () => this.connect()),
        ),
      );
    }
  }
  load(data) {
    this.detail = null;
    this.revision = data.revision;
    this.config = structuredClone(data.config);
    this.status = data.status;
    this.dirty = false;
    this.errors.clear();
    this.preview = null;
  }
  message(text) {
    this.notice.textContent = text;
    this.notice.hidden = false;
    this.notice.scrollIntoView({ block: "nearest" });
  }
  changed() {
    this.save.disabled = this.errors.size > 0;
    if (this.detail) return;
    this.dirty = true;
    if (this.preview) {
      this.preview = null;
      this.main.querySelector("[data-preview]")?.remove();
    }
    this.footer.hidden = false;
  }
  edit(fn) {
    if (!this.valid()) return false;
    fn();
    this.changed();
    this.render();
  }
  async request(fn) {
    if (this.busy) return;
    this.busy = true;
    this.nav.inert = true;
    this.main.inert = true;
    this.footer.inert = true;
    try {
      await fn();
      this.render();
    } catch (e) {
      this.message(e.message || "Échec de la demande.");
    } finally {
      this.busy = false;
      this.nav.inert = false;
      this.main.inert = false;
      this.footer.inert = false;
    }
  }
  reload() {
    const reload = () => this.request(async () => this.load(await this.call("get")));
    if (this.dirty || this.detail)
      this.dialog(
        "Abandonner les modifications ?",
        "Les modifications en cours seront perdues.",
        "Abandonner",
        reload,
      );
    else reload();
  }
  commit() {
    if (!this.valid()) return;
    const save = () =>
      this.request(async () => {
        this.load(await this.call("save", { revision: this.revision, config: this.config }));
        this.yaml = "";
        this.tab = 0;
        this.scrollTop = 0;
      });
    if (this.config.rooms.some((r) => !r.simulation)) {
      this.dialog(
        "Confirmer le pilotage",
        "Les pièces hors simulation pourront être pilotées immédiatement. Avez-vous arrêté leurs anciens automatismes ?",
        "Enregistrer",
        save,
      );
    } else save();
  }
  navigate(tab, index = this.index, { plan = this.plan, day = this.day } = {}) {
    if (!this.valid()) return false;
    if (this.detail && !this.applyDetail()) return false;
    this.plan = index === this.index ? plan : 0;
    this.day = day;
    this.scrollTop = 0;
    this.tab = tab;
    this.index = index;
    this.render();
  }
  render() {
    clearTimeout(this.clockTimer);
    this.readings.clear();
    const rooms = this.config.rooms;
    this.index = Math.min(this.index, Math.max(0, rooms.length - 1));
    const room = rooms[this.index];
    if (!this.main?.isConnected) this.layout();
    this.nav.hidden = !!this.detail;
    this.nav.active = String(this.tab);
    this.notice.hidden = true;
    this.save.disabled = this.errors.size > 0;
    this.footer.hidden = !this.dirty && !this.detail;
    this.save.textContent = this.detail ? "Valider" : "Enregistrer";
    this.footerLabel.textContent = this.detail
      ? "Ajouter au brouillon"
      : "Modifications en attente";
    const lastScroll = this.scrollTop;
    this.main.replaceChildren(this.notice);
    if (this.detail)
      this.main.append(
        el(
          "ha-card",
          "detail",
          el(
            "div",
            "detail-top",
            iconButton("Retour à la pièce", "arrow-left", () => this.closeDetail()),
            el("h2", "", this.detail.title),
          ),
          ...this.detail.fields(),
        ),
      );
    else this.content(room);
    // HA controls render their shadow DOM asynchronously. Restore after layout.
    cancelAnimationFrame(this.restoreScroll);
    if (lastScroll) {
      this.restoreScroll = requestAnimationFrame(() => {
        this.scrollTop = lastScroll;
      });
    }
  }
  layout() {
    const menu = el("ha-menu-button");
    menu.hass = this.ha;
    menu.narrow = this.narrow;
    const nav = (this.nav = el("ha-tab-group"));
    tabs.forEach((name, i) => {
      const tab = el("ha-tab-group-tab", "", name);
      tab.slot = "nav";
      tab.panel = String(i);
      tab.active = i === this.tab;
      nav.append(tab);
    });
    nav.active = String(this.tab);
    nav.addEventListener("wa-tab-show", (e) => {
      const i = Number(e.detail.name);
      if (i !== this.tab && nav.isConnected) {
        this.navigate(i);
        nav.active = String(this.tab);
      }
    });
    this.notice = alertBox("");
    this.notice.hidden = true;
    this.notice.role = "alert";
    this.main = el("main");
    this.main.oninput = (e) => {
      if (e.target.matches("ha-input")) this.changed();
    };
    this.save = button(
      "Enregistrer",
      () => (this.detail ? this.closeDetail(true) : this.commit()),
      "primary",
    );
    this.footerLabel = note("");
    this.footer = el(
      "footer",
      "",
      row(
        this.footerLabel,
        el("div", "spacer"),
        button("Annuler", () => (this.detail ? this.closeDetail() : this.reload())),
        this.save,
      ),
    );
    const refresh = el("ha-icon-button");
    refresh.label = "Recharger";
    refresh.path =
      "M17.65 6.35A7.95 7.95 0 0 0 12 4a8 8 0 1 0 7.75 10h-2.1A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h7V4z";
    refresh.onclick = () => this.reload();
    this.shadowRoot.replaceChildren(
      el("style", "", style),
      el("header", "", menu, "Climate Manager", el("div", "spacer"), refresh),
      nav,
      this.main,
      this.footer,
    );
  }
  content(room) {
    const rooms = this.config.rooms;

    if (this.tab === 4) {
      this.configuration();
      return;
    }
    if (!room) {
      this.main.append(
        card(
          "Configurer le chauffage",
          note(
            "Ajoutez une pièce pour simuler ses consignes, ou importez les réglages de votre blueprint Thermostat.",
          ),
          row(
            button("Ajouter une pièce", () => this.addRoom(), "primary"),
            button("Importer", () => this.navigate(4)),
          ),
        ),
      );
      return;
    }
    if (this.tab === 0 || this.tab === 3) {
      this.overview();
      return;
    }
    if (this.tab === 1) return this.roomEditor(room);
    this.main.append(
      row(
        this.pick(
          "Pièce",
          room.id,
          rooms.map((r) => [r.id, r.name]),
          (key) =>
            this.navigate(
              this.tab,
              rooms.findIndex((r) => r.id === key),
            ),
        ),
        button("Ajouter une pièce", () => this.addRoom()),
      ),
    );
    this.planning(room);
  }
  overview() {
    if (this.dirty)
      this.main.append(
        note("Les décisions affichées correspondent à la dernière configuration enregistrée."),
      );
    const zone = this.ha.config.time_zone;
    if (this.zone !== zone || !this.formatter) {
      this.zone = zone;
      this.formatter = new Intl.DateTimeFormat("fr-FR", {
        timeZone: zone,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      });
    }
    const today = localTime(this.formatter, new Date());
    // One browser timer moves every cursor. Only midnight changes the day tracks.
    const tick = (now) => {
      if (!this.isConnected) return;
      if (now.date !== today.date) return this.render();
      this.main.style.setProperty("--now", now.minute / 14.4 + "%");
      this.clockTimer = setTimeout(
        () => tick(localTime(this.formatter, new Date())),
        60000 - (Date.now() % 60000),
      );
    };
    if (!this.dirty) tick(today);
    this.main.append(
      el("h1", "", this.tab === 3 ? "Analyse des décisions" : "Chauffage par pièce"),
      grid(...this.config.rooms.map((r, i) => this.roomCard(r, i, today))),
    );
  }
  roomCard(r, i, today) {
    const s = this.status[r.id] || {};
    const simulation = s.simulation ?? r.simulation;
    const mode = el("ha-switch", "mode", s.manual ? "Manuel" : "Auto");
    mode.checked = !s.manual;
    mode.disabled = this.dirty || !this.status[r.id];
    mode.accessibleLabel = "Pilotage automatique · " + r.name;
    mode.addEventListener("change", async () => {
      if (this.busy || mode.disabled) return;
      const manual = !mode.checked;
      await this.request(async () => this.load(await this.call("mode", { room_id: r.id, manual })));
      // On failure the original card is still mounted.
      if (mode.isConnected) mode.checked = !s.manual;
    });
    mode.title = s.manual ? "Reprendre en Auto" : "Passer en Manuel";
    const top = el(
      "div",
      "room-top",
      el("div", "room-symbol", icon(roomIcon(this.ha, r))),
      el(
        "div",
        "room-title",
        el("h2", "", r.name),
        el(
          "small",
          simulation ? "sim" : "",
          simulation ? "Simulation" : s.manual ? "Suivi suspendu" : "Pilotage actif",
        ),
      ),
      mode,
    );
    const measured = el(
      "strong",
      "",
      temp(this.ha.states[r.climate]?.attributes.current_temperature),
    );
    this.readings.set(r.climate, measured);
    const values = el(
      "div",
      "values",
      el(
        "div",
        "value",
        el("small", "", s.manual ? "Consigne relevée" : "Consigne"),
        el("strong", "", temp(s.manual ? s.actual : s.target)),
      ),
      el("div", "value", el("small", "", "Mesurée"), measured),
    );
    const source = s.rule || sources[s.source] || "À enregistrer";
    const name = s.profile && profile(s.profile);
    const caption = name && name !== source ? name + " · " + source : source;
    const reason = row(
      el("span", "", caption),
      !s.manual && s.actual !== s.target ? el("small", "", "Relevée " + temp(s.actual)) : null,
      s.pending ? el("ha-badge", "", "En attente") : null,
    );
    reason.classList.add("reason");
    const plan = !this.dirty && r.plans.find((p) => p.name === s.plan);
    const info = el("div", "mini-info");
    if (plan) {
      const bar = el("div", "timeline", dayTrack(plan.week[today.day]));
      bar.setAttribute("role", "img");
      bar.setAttribute("aria-label", "Planning du jour · " + s.plan + " · " + days[today.day]);
      info.append(bar);
    }
    let next = "Aucun changement prévu";
    if (s.next) {
      const when = localTime(this.formatter, new Date(s.next));
      const day = when.date === today.date ? "" : days[when.day].slice(0, 3).toLowerCase() + ". ";
      next =
        day + clock(when.minute) + " · " + profile(s.next_profile) + " · " + temp(s.next_target);
    }
    info.append(el("div", "next", icon("mdi:clock-outline"), next));
    const settings = button("Réglages", () => this.navigate(1, i));
    const planning = button("Planning", () => this.navigate(2, i));
    settings.prepend(icon("mdi:cog-outline", "start"));
    planning.prepend(icon("mdi:calendar-month", "start"));
    const room = el(
      "ha-card",
      "compact",
      top,
      values,
      reason,
      info,
      s.error ? alertBox(s.error) : null,
      this.tab === 3 ? note(r.climate + " · Consigne relevée " + temp(s.actual)) : null,
      this.tab === 3
        ? note(
            "Planning · " +
              (s.plan || "—") +
              " · " +
              (s.pending
                ? "Confirmation en attente"
                : s.manual
                  ? "Suivi suspendu"
                  : simulation
                    ? "Aucun ordre transmis"
                    : s.error
                      ? "Contrôle nécessaire"
                      : s.actual === s.target
                        ? "Consigne conforme"
                        : "Écart de consigne"),
          )
        : null,
      el("div", "room-actions", settings, planning),
    );
    room.style.setProperty(
      "--room-color",
      colors.get(s.profile) || (s.profile && s.profile !== "off" ? "#ad81cc" : "#849da8"),
    );
    return room;
  }

  // HA loads the appropriate picker/editor lazily for each selector schema.
  form(schema, data, set) {
    const form = el("ha-form");
    Object.assign(form, {
      hass: this.ha,
      narrow: this.narrow,
      schema,
      data,
      computeLabel: (s) => s.label,
    });
    form.addEventListener("value-changed", (e) => {
      e.stopPropagation();
      set(e.detail.value, form);
      this.changed();
    });
    return form;
  }
  selector(label, selector, value, set, required = false) {
    const input = el("ha-selector");
    Object.assign(input, { hass: this.ha, narrow: this.narrow, selector, label, value, required });
    input.addEventListener("value-changed", (e) => {
      e.stopPropagation();
      const next = e.detail.value;
      if (next === input.value) return;
      const previous = input.value;
      input.value = next;
      if (set(next) === false) input.value = previous;
    });
    return input;
  }
  pick(label, value, pairs, set) {
    const options = pairs.map(([value, label]) => ({ value, label }));
    return this.selector(label, { select: { options, mode: "dropdown" } }, value, set, true);
  }
  code(value, set) {
    const editor = el("ha-code-editor");
    Object.assign(editor, { hass: this.ha, value, mode: "yaml" });
    editor.addEventListener("value-changed", (event) => {
      event.stopPropagation();
      set(event.detail.value);
    });
    return editor;
  }
  dialog(title, text, action, apply, input = null) {
    const dialog = el("ha-dialog", "", text ? el("p", "", text) : null, input);
    const cancel = button("Annuler", () => {
      dialog.open = false;
    });
    const ok = button(
      action,
      () => {
        if (input?.reportValidity?.() === false) return;
        dialog.open = false;
        apply();
      },
      "primary",
    );
    dialog.type = "alert";
    dialog.headerTitle = title;
    cancel.slot = "secondaryAction";
    ok.slot = "primaryAction";
    const footer = el("ha-dialog-footer", "", cancel, ok);
    footer.slot = "footer";
    dialog.append(footer);
    dialog.addEventListener("closed", () => dialog.remove());
    this.shadowRoot.append(dialog);
    dialog.open = true;
  }
  valid() {
    if (this.errors.size) return false;
    for (const control of this.main.querySelectorAll("ha-input:not([hidden]), ha-form")) {
      if (!control.reportValidity()) {
        control.scrollIntoView({ block: "center" });
        return false;
      }
    }
    return true;
  }
  // The open form owns a local copy. Only validating it updates the global draft.
  openDetail(title, fields, apply) {
    this.detail = { title, fields, apply, scroll: this.scrollTop };
    this.scrollTop = 0;
    this.render();
  }
  applyDetail() {
    const before = JSON.stringify(this.config.rooms[this.index]);
    const error = this.detail.apply();
    if (error) {
      this.message(error);
      return false;
    }
    this.detail = null;
    if (before !== JSON.stringify(this.config.rooms[this.index])) this.changed();
    return true;
  }
  closeDetail(accept = false) {
    const scroll = this.detail.scroll;
    if (accept && (!this.valid() || !this.applyDetail())) return;
    this.detail = null;
    this.errors.clear();
    this.render();
    cancelAnimationFrame(this.restoreScroll);
    this.scrollTop = scroll;
  }
  addRoom() {
    if (!this.valid()) return;
    const id =
      "room_" +
      Array.from(crypto.getRandomValues(new Uint8Array(8)), (n) =>
        n.toString(16).padStart(2, "0"),
      ).join("");
    this.pilot(
      {
        id,
        name: "Nouvelle pièce",
        climate: "",
        contacts: [],
        delay: 2,
        simulation: true,
        profiles: { home: 20.5, idle: 19, night: 19, away: 18.5 },
        advance: 0,
        plans: [{ name: "Standard", conditions: [], week: newWeek() }],
        rules: [],
      },
      true,
    );
  }
  temperature(title, n, set) {
    return field(title, n, set, { type: "number", ...climateRange, required: true });
  }
  conditions(item) {
    const list = Array.isArray(item.conditions) ? item.conditions : [item.conditions];
    const toggle = button(
      this.jsonEditors.has(item) ? "Éditeur Home Assistant" : "Éditeur JSON",
      () => {
        if (!this.valid()) return;
        if (this.jsonEditors.has(item)) this.jsonEditors.delete(item);
        else this.jsonEditors.add(item);
        this.render();
      },
    );
    if (this.jsonEditors.has(item)) {
      const error = alertBox("Une liste JSON de conditions est attendue.");
      error.hidden = true;
      const editor = this.code(JSON.stringify(list, null, 2), (value) => {
        try {
          const data = JSON.parse(value);
          if (!Array.isArray(data)) throw Error();
          item.conditions = data;
          this.errors.delete(editor);
          error.hidden = true;
        } catch {
          this.errors.add(editor);
          error.hidden = false;
        }
        this.changed();
      });
      editor.autocompleteEntities = true;
      return el(
        "div",
        "conditions",
        el("h3", "", "Conditions Home Assistant · JSON"),
        editor,
        error,
        toggle,
      );
    }
    // A direct visit to this panel doesn't preload automation translations.
    this.ha.loadFragmentTranslation("config");
    const editor = this.selector("Conditions", { condition: {} }, list, (conditions) => {
      item.conditions = conditions || [];
      this.changed();
    });
    editor.hass = editorHass(this.ha);
    editor.addEventListener("hass-more-info", (event) => {
      if (event.detail.entityId !== internalSchedule.entity_id) return;
      event.stopPropagation();
      this.dialog(
        "Planning de la pièce",
        "Une variante teste la semaine standard. Une règle teste la semaine retenue. Hors créneau, l’état est off et le profil est absent.",
        this.detail ? "Valider et ouvrir le planning" : "Ouvrir le planning",
        () => this.navigate(2),
      );
    });
    editor.addEventListener("context-request", (event) => {
      if (event.context !== "states") return;
      const receive = event.callback;
      event.callback = (states, unsubscribe) => receive(withSchedule(states), unsubscribe);
    });
    return el(
      "div",
      "conditions",
      editor,
      row(
        button("Ajouter le planning de la pièce", () => this.addScheduleCondition(item)),
        toggle,
      ),
    );
  }
  addScheduleCondition(item) {
    const room = this.config.rooms[this.index];
    const profiles = Object.keys(room.profiles).map((id) => ["profile:" + id, profile(id)]);
    let value = "profile:home";
    const choice = this.pick(
      "Profil ou état du planning",
      value,
      [...profiles, ["on", "Créneau actif"], ["off", "Hors créneau"]],
      (v) => (value = v),
    );
    this.dialog(
      "Planning de la pièce",
      "Le profil correspond au créneau explicite. Hors créneau, la consigne de repli Éco ne constitue pas un créneau Éco.",
      "Ajouter",
      () =>
        this.edit(() => {
          const condition = { condition: "state", entity_id: "schedule.internal" };
          if (value.startsWith("profile:")) {
            condition.attribute = "target";
            condition.state = value.slice(8);
          } else condition.state = value;
          item.conditions = [item.conditions, condition].flat();
        }),
      choice,
    );
  }
  target(room, value, set) {
    const fixed = typeof value === "number";
    const choices = Object.entries(room.profiles).map(([id, t]) => [
      id,
      profile(id) + " · " + temp(t),
    ]);
    if (!fixed && !Object.hasOwn(room.profiles, value))
      choices.push([value, "Profil absent · " + value]);
    return row(
      this.pick(
        "Cible",
        fixed ? "fixed" : value,
        [...choices, ["fixed", "Température fixe"]],
        (v) => this.edit(() => set(v === "fixed" ? 19 : v)),
      ),
      fixed ? this.temperature("Fixe (°C)", value, set) : null,
    );
  }
  pilot(r, creating = false) {
    const data = { name: r.name, climate: r.climate, simulation: r.simulation };
    this.openDetail(
      creating ? "Ajouter une pièce" : "Pilotage",
      () => [
        this.form(
          [
            { name: "name", label: "Nom de la pièce", required: true, selector: { text: {} } },
            { ...entityField("climate", "Thermostat", "climate"), required: true },
            {
              name: "simulation",
              label: "Simulation · aucune commande",
              selector: { boolean: {} },
            },
          ],
          { ...data },
          ({ name, climate, simulation }, form) => {
            data.name = name || "";
            data.simulation = !!simulation;
            if ((climate || "") !== data.climate) {
              data.climate = climate || "";
              data.simulation = true;
              form.data = { ...data };
            }
          },
        ),
        alertBox(
          "Avant de désactiver la simulation, arrêtez l’ancien pilotage de cette pièce.",
          "info",
        ),
      ],
      () => {
        const rooms = this.config.rooms;
        if (!data.name.trim() || !data.climate)
          return "Indiquez le nom de la pièce et le thermostat.";
        if (rooms.some((o) => o !== r && o.climate === data.climate))
          return "Ce thermostat appartient déjà à une pièce.";
        Object.assign(r, data, { name: data.name.trim() });
        if (creating) {
          this.index = rooms.push(r) - 1;
          this.tab = 1;
          this.plan = 0;
        }
      },
    );
  }
  openings(r) {
    let contacts = [...r.contacts],
      delay = r.delay;
    this.openDetail(
      "Ouvertures",
      () => {
        const minutes = field("Délai avant arrêt et reprise (min)", delay, (v) => (delay = v), {
          type: "number",
          min: 0,
          max: 60,
          step: 1,
          required: true,
        });
        minutes.hidden = !contacts.length;
        return [
          this.form(
            [entityField("contacts", "Contacts d’ouverture", "binary_sensor", true)],
            { contacts },
            (data) => {
              contacts = data.contacts || [];
              minutes.hidden = !contacts.length;
            },
          ),
          minutes,
        ];
      },
      () => {
        r.contacts = contacts;
        if (contacts.length) r.delay = delay;
      },
    );
  }
  profileUsed(r, id) {
    // A profile may also be referenced by a native condition on the internal schedule.
    const uses = (item) => {
      if (!item || typeof item !== "object") return false;
      if (
        item.attribute === "target" &&
        [item.entity_id].flat().includes(internalSchedule.entity_id) &&
        [item.state].flat().includes(id)
      )
        return true;
      return Object.values(item).some(uses);
    };
    return (
      r.rules.some((rule) => rule.profil === id || uses(rule.conditions)) ||
      r.plans.some(
        (p) => uses(p.conditions) || p.week.some((day) => day.some((slot) => slot.target === id)),
      )
    );
  }
  vacation(r) {
    let enabled = Object.hasOwn(r.profiles, "vacances"),
      value = r.profiles.vacances ?? 16,
      advance = r.advance;
    this.openDetail(
      "Vacances",
      () => [
        this.selector("Activer le profil Vacances", { boolean: {} }, enabled, (v) => {
          enabled = v;
          this.render();
        }),
        ...(enabled
          ? [
              this.temperature("Consigne (°C)", value, (v) => (value = v)),
              field("Anticipation du retour (h)", advance, (v) => (advance = v), {
                type: "number",
                step: 0.5,
                min: 0,
                max: 24,
                required: true,
              }),
            ]
          : []),
      ],
      () => {
        if (enabled) {
          r.profiles.vacances = value;
          r.advance = advance;
        } else if (this.profileUsed(r, "vacances"))
          return "Le profil Vacances est encore utilisé par une règle ou un planning.";
        else delete r.profiles.vacances;
      },
    );
  }
  customProfile(r, id) {
    let name = id || "",
      value = id ? r.profiles[id] : 20;
    const used = () => id && this.profileUsed(r, id);
    this.openDetail(
      id ? "Modifier le profil" : "Créer un profil",
      () => [
        field("Nom du profil", name, (v) => (name = v), { required: true, maxLength: 100 }),
        this.temperature("Consigne (°C)", value, (v) => (value = v)),
        id
          ? button(
              "Retirer le profil",
              () => {
                if (used())
                  return this.message("Ce profil est encore utilisé par une règle ou un planning.");
                delete r.profiles[id];
                this.closeDetail();
                this.changed();
              },
              "danger",
            )
          : null,
      ],
      () => {
        const key = name.trim();
        if (key !== id) {
          if (!key || key in r.profiles || labels.has(key) || key === "prototype")
            return "Nom manquant, déjà utilisé ou réservé.";
          if (used()) return "Ce profil est encore utilisé par une règle ou un planning.";
          if (id) delete r.profiles[id];
        }
        r.profiles[key] = value;
      },
    );
  }
  ruleEditor(r, i = r.rules.length) {
    const creating = i === r.rules.length;
    const rule = creating
      ? { nom: "Nouvelle règle", conditions: [], profil: "home", minimum: false }
      : structuredClone(r.rules[i]);
    let priority = i;
    const order = Array.from({ length: r.rules.length + Number(creating) }, (_, n) => [
      String(n),
      String(n + 1),
    ]);
    const setTarget = (v) => {
      if (typeof v === "number") {
        rule.temperature = v;
        delete rule.profil;
      } else {
        rule.profil = v;
        delete rule.temperature;
      }
    };
    this.openDetail(
      creating ? "Ajouter une règle" : "Modifier la règle",
      () => [
        row(
          field("Nom de la règle", rule.nom, (v) => (rule.nom = v), {
            required: true,
            maxLength: 100,
          }),
          order.length > 1
            ? this.pick("Priorité", String(priority), order, (v) => (priority = Number(v)))
            : null,
        ),
        this.conditions(rule),
        this.target(r, rule.profil || rule.temperature, setTarget),
        this.selector("Utiliser comme minimum", { boolean: {} }, !!rule.minimum, (v) => {
          rule.minimum = v;
        }),
        creating
          ? null
          : button(
              "Supprimer la règle",
              () => {
                r.rules.splice(i, 1);
                this.closeDetail();
                this.changed();
              },
              "danger",
            ),
      ],
      () => {
        rule.nom = rule.nom.trim();
        if (!rule.nom) return "Indiquez le nom de la règle.";
        if (!rule.conditions || (Array.isArray(rule.conditions) && !rule.conditions.length))
          return "Ajoutez au moins une condition.";
        if (!creating) r.rules.splice(i, 1);
        r.rules.splice(priority, 0, rule);
      },
    );
  }
  roomHeader(r) {
    const rooms = this.config.rooms;
    const picker = button(r.name);
    picker.title = r.name;
    picker.append(icon("mdi:chevron-down", "end"));
    const add = ["Ajouter une pièce", () => this.addRoom(), "mdi:plus"];
    const choose = dropdown(picker, [
      ...rooms.map((other, i) => [other.name, () => this.navigate(1, i), roomIcon(this.ha, other)]),
      add,
    ]);
    const options = dropdown(iconButton("Options de la pièce", "dots-vertical"), [
      ["Modifier la pièce", () => this.pilot(r), "mdi:pencil-outline"],
      add,
      [
        "Supprimer la pièce",
        () =>
          this.dialog(
            "Retirer " + r.name + " et ses plannings ?",
            "Le thermostat conservera son réglage.",
            "Supprimer",
            () =>
              this.edit(() => {
                rooms.splice(this.index, 1);
                this.plan = 0;
              }),
          ),
        "mdi:delete-outline",
      ],
    ]);
    const plan = button(el("span", "plan-label", "Planning"), () => this.navigate(2));
    plan.accessibleLabel = "Planning";
    plan.classList.add("plan-button");
    plan.prepend(icon("mdi:calendar-month", "start"));
    const status = this.status[r.id];
    const pending = r.simulation !== (status?.simulation ?? true);
    const state = r.simulation
      ? "Simulation"
      : status?.manual
        ? "Suivi suspendu"
        : "Pilotage actif";
    return el(
      "ha-card",
      "sheet-top",
      symbol(roomIcon(this.ha, r), colors.get("home")),
      el(
        "div",
        "sheet-picker",
        choose,
        el(
          "small",
          r.simulation || pending ? "sim" : "",
          pending ? (r.simulation ? "Simulation à confirmer" : "Pilotage à confirmer") : state,
        ),
      ),
      plan,
      options,
    );
  }
  roomEditor(r) {
    const heading = (name, action, add) =>
      el("div", "sheet-title", el("h2", "", name), iconButton(action, "plus", add));
    const effect = (rule) =>
      (rule.profil
        ? profile(rule.profil) + " · " + temp(r.profiles[rule.profil])
        : temp(rule.temperature)) + (rule.minimum ? " minimum" : "");
    const rules = r.rules.map((rule, i) =>
      listEntry(el("span", "priority", i + 1), rule.nom, effect(rule), () => this.ruleEditor(r, i)),
    );
    const profiles = Object.entries(r.profiles)
      .filter(([id]) => id !== "vacances")
      .map(([id, value]) => {
        const control = el("ha-control-number-buttons");
        Object.assign(control, {
          value,
          label: profile(id),
          locale: this.ha.locale,
          unit: "°C",
          ...climateRange,
        });
        control.addEventListener("value-changed", (e) => {
          r.profiles[id] = e.detail.value;
          r.rules.forEach((rule, i) => {
            if (rule.profil === id) rules[i].supportingText = effect(rule);
          });
          this.changed();
        });
        const name = profileIcons.has(id)
          ? el("span", "", profile(id))
          : button(profile(id), () => this.customProfile(r, id));
        if (!profileIcons.has(id)) {
          name.classList.add("custom");
          name.append(icon("mdi:pencil-outline", "end"));
        }
        return el(
          "div",
          "profile",
          symbol("mdi:" + (profileIcons.get(id) || "thermometer"), colors.get(id) || "#ad81cc"),
          name,
          control,
        );
      });
    const trip = r.profiles.vacances;
    const n = r.contacts.length;
    const device = this.ha.states[r.climate]?.attributes.friendly_name || r.climate;
    const sheet = grid(
      el(
        "ha-card",
        "",
        heading("Profils", "Créer un profil", () => this.customProfile(r)),
        ...profiles,
        el(
          "ha-list-nav",
          "",
          listEntry(
            symbol("mdi:briefcase-outline", colors.get("vacances")),
            "Vacances",
            trip === undefined
              ? "Désactivé"
              : temp(trip) + " · Retour anticipé de " + r.advance.toLocaleString("fr-FR") + " h",
            () => this.vacation(r),
          ),
        ),
      ),
      el(
        "div",
        "sheet-side",
        el(
          "ha-card",
          "",
          heading("Règles", "Ajouter une règle", () => this.ruleEditor(r)),
          rules.length ? el("ha-list-nav", "", ...rules) : null,
          note(
            rules.length ? "La première règle applicable l’emporte." : "Aucune règle configurée.",
          ),
        ),
        el(
          "ha-card",
          "",
          el(
            "ha-list-nav",
            "",
            listEntry(symbol("mdi:tune-variant"), "Pilotage", device, () => this.pilot(r)),
            listEntry(
              symbol("mdi:window-closed-variant"),
              "Ouvertures",
              n
                ? n + " contact" + (n > 1 ? "s" : "") + " · Délai de " + r.delay + " min"
                : "Aucun contact",
              () => this.openings(r),
            ),
          ),
        ),
      ),
    );
    sheet.classList.add("sheet");
    this.main.append(this.roomHeader(r), sheet);
  }
  planning(r) {
    this.plan = Math.min(this.plan, r.plans.length - 1);
    const p = r.plans[this.plan];
    const slots = p.week[this.day];
    const preview = p.week.map((day, i) => {
      const track = dayTrack(day);
      return el(
        "div",
        "day",
        button(
          days[i],
          () => this.navigate(2, this.index, { day: i }),
          this.day === i ? "primary" : "",
        ),
        track,
      );
    });
    this.main.append(
      card(
        "Semaine type",
        row(
          this.pick(
            "Planning",
            String(this.plan),
            r.plans.map((t, i) => [String(i), t.name]),
            (v) => this.navigate(2, this.index, { plan: Number(v) }),
          ),
          button("Ajouter une variante", () =>
            this.edit(() => {
              this.plan =
                r.plans.push({
                  name: "Variante " + r.plans.length,
                  conditions: [],
                  week: structuredClone(p.week),
                }) - 1;
            }),
          ),
        ),
        this.plan
          ? el(
              "article",
              "",
              field("Nom de la variante", p.name, (v) => (p.name = v), { required: true }),
              this.conditions(p),
              note(
                "La première variante dont les conditions sont réunies remplace la semaine standard.",
              ),
              button(
                "Supprimer la variante",
                () =>
                  this.edit(() => {
                    r.plans.splice(this.plan, 1);
                    this.plan = 0;
                  }),
                "danger",
              ),
            )
          : null,
        el("div", "week", ...preview),
        row(
          ...[...colors]
            .filter(([key]) => key in r.profiles)
            .map(([k, c]) => {
              const dot = el("span", "", "●");
              dot.style.color = c;
              return el("small", "", dot, " " + profile(k));
            }),
        ),
        note(
          "De 0 h à 24 h, heure locale de la maison. Les plages libres suivent Éco. Sélectionnez un jour pour le modifier.",
        ),
      ),
    );
    // HA's time selector cannot represent the exclusive end of day (24:00).
    const time = (label, slot, k) => {
      const pattern = "([01][0-9]|2[0-3]):[0-5][0-9]" + (k === "end" ? "|24:00" : "");
      const valid = new RegExp("^(" + pattern + ")$");
      return field(
        label,
        clock(slot[k]),
        (v) => {
          slot[k] = valid.test(v) ? Number(v.slice(0, 2)) * 60 + Number(v.slice(-2)) : null;
        },
        {
          required: true,
          pattern,
          placeholder: "HH:MM",
          title: "HH:MM (ex. 07:30)",
        },
      );
    };
    const add = () => {
      let start = 0;
      for (const s of slots) {
        if (s.start > start) break;
        start = s.end;
      }
      if (start >= 1440) {
        this.message("Journée complète. Divisez un créneau pour en créer un autre.");
        return;
      }
      this.edit(() => {
        const end = slots.find((s) => s.start > start)?.start ?? 1440;
        slots.push({ start, end, target: "home" });
        slots.sort((a, b) => a.start - b.start);
      });
    };
    const split = (s, i) => {
      if (s.end - s.start < 2) return this.message("Plage trop courte pour être divisée.");
      this.edit(() => {
        const middle = Math.floor((s.start + s.end) / 2);
        slots.splice(i + 1, 0, { ...s, start: middle });
        s.end = middle;
      });
    };
    let copies = [];
    const others = this.config.rooms.filter((o) => o !== r);
    let source = others[0];
    this.main.append(
      card(
        days[this.day],
        ...slots.map((s, i) =>
          el(
            "article",
            "",
            el("div", "times", time("Début", s, "start"), time("Fin", s, "end")),
            this.target(r, s.target, (v) => (s.target = v)),
            row(
              button("Diviser", () => split(s, i)),
              button("Supprimer", () => this.edit(() => slots.splice(i, 1)), "danger"),
            ),
          ),
        ),
        button("Ajouter un créneau", add, "primary"),
      ),
      card(
        "Copier " + days[this.day].toLowerCase() + " vers",
        this.selector(
          "",
          {
            select: {
              mode: "list",
              multiple: true,
              options: days
                .map((label, i) => ({ label, value: String(i) }))
                .filter((_, i) => i !== this.day),
            },
          },
          copies,
          (v) => {
            copies = v || [];
          },
        ),
        button("Copier la journée", () => {
          if (copies.length)
            this.dialog(
              "Remplacer les jours sélectionnés ?",
              "Les créneaux existants seront remplacés.",
              "Copier",
              () =>
                this.edit(() => {
                  for (const i of copies) p.week[i] = structuredClone(slots);
                }),
            );
        }),
      ),
      ...(source
        ? [
            card(
              "Copier une semaine depuis une autre pièce",
              this.pick(
                "Pièce source",
                source.id,
                others.map((o) => [o.id, o.name]),
                (v) => (source = others.find((o) => o.id === v)),
              ),
              button("Reprendre sa semaine standard", () => {
                this.dialog(
                  "Remplacer cette semaine ?",
                  "Les créneaux de " + source.name + " seront repris.",
                  "Copier",
                  () => this.edit(() => (p.week = structuredClone(source.plans[0].week))),
                );
              }),
            ),
          ]
        : []),
    );
  }
  configuration() {
    const c = this.config;
    const input = this.code(this.yaml, (value) => {
      this.yaml = value;
      this.preview = null;
      this.main.querySelector("[data-preview]")?.remove();
    });
    this.main.append(
      card(
        "Maison",
        this.form(
          [
            entityField("mode_entity", "Mode de la maison", ["input_select", "select", "sensor"]),
            entityField("return_entity", "Date et heure de retour", "input_datetime"),
          ],
          { mode_entity: c.mode_entity, return_entity: c.return_entity },
          (data) => {
            c.mode_entity = data.mode_entity || "";
            c.return_entity = data.return_entity || "";
          },
        ),
        note(
          "Champs facultatifs. Sans mode maison, le planning et les règles de chaque pièce restent actifs.",
        ),
      ),
      card(
        "Import du blueprint Thermostat",
        note(
          "Collez le YAML d’une automatisation ou d’une liste. Les profils et semaines seront lus dans Home Assistant. Les sources resteront intactes.",
        ),
        input,
        button(
          "Prévisualiser",
          () => {
            if (this.dirty)
              return this.message("Enregistrez ou annulez vos modifications avant l’import.");
            this.request(async () => {
              const result = await this.call("import", { yaml: this.yaml });
              this.preview = result;
            });
          },
          "primary",
        ),
      ),
    );
    if (this.preview) {
      const imported = this.preview.config.rooms.slice(c.rooms.length);
      this.main.append(
        card(
          "Aperçu de l’import",
          ...this.preview.warnings.map((w) => alertBox(w, "warning")),
          ...imported.map((r) =>
            el(
              "article",
              "",
              el("h3", "", r.name),
              note(r.climate + " · Simulation"),
              note(
                r.plans[0].week.flat().length +
                  " créneaux · " +
                  r.rules.length +
                  " règles · " +
                  r.contacts.length +
                  " contacts",
              ),
              note(
                Object.entries(r.profiles)
                  .map(([k, t]) => profile(k) + " " + temp(t))
                  .join(" · "),
              ),
            ),
          ),
          button("Ajouter au brouillon", () =>
            this.edit(() => {
              this.index = c.rooms.length;
              this.config = this.preview.config;
              this.preview = null;
              this.tab = 1;
              this.plan = 0;
            }),
          ),
        ),
      );
      this.main.lastElementChild.dataset.preview = "";
    }
  }
}

if (!customElements.get("climate-manager-panel"))
  customElements.define("climate-manager-panel", ClimateManagerPanel);
