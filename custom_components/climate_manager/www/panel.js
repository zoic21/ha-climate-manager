// Standalone HA panel. No remote dependencies or HTML interpolation.
const tabs = ["Vue d’ensemble", "Pièces", "Plannings", "Analyse", "Configuration"];
const days = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"];
const situations = {
  idle: "Hors créneau",
  night: "Nuit",
  away: "Absent",
  vacation: "Vacances",
};
const sources = {
  schedule: "Planning",
  night: "Mode nuit",
  away: "Absence",
  vacation: "Vacances",
  anticipation: "Retour anticipé",
  window: "Fenêtre ouverte",
  rule: "Règle",
  manual: "Manuel",
  forced: "Profil forcé",
  disabled: "Pilotage global arrêté",
  pending: "En attente",
};
const pilotState = (status) => {
  if (!status) return "À enregistrer";
  if (!status.enabled) return sources.disabled;
  return status.manual ? "Suivi suspendu" : "Pilotage actif";
};
const heatingProfile = (name, temperature) => ({ name, temperature, tolerance: 0 });
const climateRange = { min: 10, max: 25, step: 0.5 };
const profile = (room, key) =>
  room.profiles[key]?.name ?? (key === "fixed" ? "Fixe" : key === "off" ? "Arrêt" : key || "—");
const profileChoices = (room) =>
  Object.entries(room.profiles).map(([id, t]) => [id, t.name + " · " + temp(t.temperature)]);
const firstProfile = (room) => Object.keys(room.profiles)[0];

// Keep a readable key when possible. Only the display name changes on rename.
function newProfileId(room, name) {
  const base = name
    .normalize("NFD")
    .toLowerCase()
    .replace(/\p{M}/gu, "")
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_|_$/g, "")
    .slice(0, 90) || "profil";
  let id = base;
  for (let i = 2; id in room.profiles || ["fixed", "off", "prototype"].includes(id); i++)
    id = base + "_" + i;
  return id;
}

// Absolute scales stay comparable between rooms. The strongest demand is red or deep blue.
function temperatureColor(strategy, degrees) {
  if (!Number.isFinite(degrees)) return "#849da8";
  const cool = strategy === "cooling";
  const demand = Math.max(0, Math.min(1, cool ? (30 - degrees) / 12 : (degrees - 10) / 15));
  const hue = cool ? 176 + 52 * demand : 54 - 54 * demand;
  return "hsl(" + Math.round(hue) + " 78% " + Math.round(63 - 13 * demand) + "%)";
}

function slotInfo(room, target) {
  const gap = target === undefined;
  const key = gap ? room.assignments.idle : target;
  const fixed = typeof key === "number";
  const degrees = fixed ? key : room.profiles[key].temperature;
  const label = fixed ? "Fixe" : profile(room, key) + (gap ? " par défaut" : "");
  return { label, degrees, color: temperatureColor(room.strategy, degrees) };
}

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
const intervalLabel = (s) => clock(s.start) + " – " + clock(s.end);
// Visual gaps must never become explicit slots for schedule.internal.
function dayIntervals(slots) {
  const result = [];
  let start = 0;
  for (const slot of slots) {
    if (start < slot.start) result.push({ start, end: slot.start });
    result.push(slot);
    start = slot.end;
  }
  if (start < 1440) result.push({ start, end: 1440 });
  return result;
}

function scale() {
  return el("div", "scale", ...[0, 6, 12, 18, 24].map((h) => el("span", "", h + " h")));
}

// The exclusive end of day (24:00) isn't a time of day in HA's time selector.
function timeField(label, minutes, set, end = false) {
  const pattern = "([01][0-9]|2[0-3]):[0-5][0-9]" + (end ? "|24:00" : "");
  const valid = new RegExp("^(" + pattern + ")$");
  return field(
    label,
    minutes === null ? "" : clock(minutes),
    (value) =>
      set(valid.test(value) ? Number(value.slice(0, 2)) * 60 + Number(value.slice(-2)) : null),
    { required: true, pattern, placeholder: "HH:MM", title: "HH:MM (ex. 07:30)" },
  );
}

function dayTrack(room, slots) {
  const track = el("div", "track");
  track.style.setProperty("--room-color", slotInfo(room).color);
  for (const s of slots) {
    const segment = el("span");
    const { label, degrees, color } = slotInfo(room, s.target);
    segment.title = intervalLabel(s) + " · " + label + " · " + temp(degrees);
    Object.assign(segment.style, {
      left: s.start / 14.4 + "%",
      width: (s.end - s.start) / 14.4 + "%",
      background: color,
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

function listEntry(start, headline, supportingText, action, trailing = null) {
  start.slot = "start";
  if (trailing) trailing.slot = "end";
  const item = el("ha-list-item-button", "", start, trailing, icon("mdi:chevron-right", "end"));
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
  if (/bain|douche|sdb|salle d.eau/.test(name)) return "mdi:shower-head";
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
.import-summary{display:grid;gap:12px;margin-top:12px;overflow-wrap:anywhere}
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
.room-title .paused{color:var(--ha-color-text-primary-normal,var(--primary-color));font-weight:500}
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
.sheet-picker small.paused::before{background:var(--primary-color)}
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
.profile .custom{flex:1;min-width:0}
.profile .custom::part(label){white-space:normal;overflow-wrap:anywhere;min-width:0}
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
.track{display:flex;overflow:hidden;border-radius:6px;height:20px;background:var(--free);flex:1;position:relative}.track span{position:absolute;height:100%;border-right:1px solid #fff6}
/* Weekly schedule */
.planner{container-type:inline-size}
.schedule{margin-top:14px;align-items:stretch}
.schedule-top{flex-wrap:wrap}
.schedule-top .sheet-picker{flex:1 0 116px}
.plan-actions{display:flex;align-items:center;margin-inline-start:auto;max-width:100%}
.plan-menu,.plan-menu ha-button{display:block}
.plan-menu ha-button::part(base){height:auto;min-height:44px;text-align:left}
.plan-menu ha-button::part(label){line-height:1.3}
.schedule-top .plan-menu ha-button{--mdc-icon-size:18px}
.plan-conditions{margin-top:8px;display:block;width:fit-content}
.schedule .sheet-title{min-height:54px;gap:4px;--mdc-icon-size:18px}
.schedule .sheet-title h2{flex:1}
.schedule .slot-temp{font-size:16px;white-space:nowrap;font-weight:500;align-self:center}
.schedule ha-list-item-button{--ha-row-item-padding-block:12px}
.track,.free{--free:repeating-linear-gradient(130deg,color-mix(in srgb,var(--room-color) 15%,var(--card-background-color)) 0 4px,color-mix(in srgb,var(--room-color) 37%,var(--card-background-color)) 4px 6px)}
.planner .track,.slot-preview .track{height:18px;border-radius:5px;background:var(--free)}
.planner .track::after,.slot-preview .track::after{content:"";position:absolute;inset:0;background:linear-gradient(to right,transparent calc(100% - 1px),var(--card-background-color) 0) 0 0/25% 100%;opacity:.6;pointer-events:none}
.schedule .free{background:var(--free)}
.schedule .free-slot::part(supporting-text){font-style:italic}
.scale{display:flex;justify-content:space-between;font-size:12px;color:var(--secondary-text-color);font-variant-numeric:tabular-nums}
.scale span{width:0;display:grid;justify-content:center;white-space:nowrap}
.scale span:first-child{justify-content:start}.scale span:last-child{justify-content:end}
.week{--day-width:54px;padding:0 10px 12px}
.week .scale{margin:0 8px 4px calc(8px + var(--day-width))}
.week ha-button{display:block;width:100%;--ha-button-height:42px}
.week ha-button::part(base){width:100%;padding:0 8px;border-radius:10px}
.week ha-button::part(label){flex:1}
.day{display:grid;grid-template-columns:var(--day-width) 1fr;align-items:center;text-align:left;font-size:14px}
.weekdays{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:2px}
.weekdays ha-button{--ha-button-height:44px;min-width:0}
.weekdays ha-button::part(base){width:100%;padding:0;border-radius:9px;font-size:13px}
.week ha-button,.weekdays ha-button{color:var(--primary-text-color)}
.week ha-button.selected::part(base),.weekdays ha-button.selected::part(base){color:var(--primary-color);background:color-mix(in srgb,var(--primary-color) 14%,transparent)}
.legend{display:flex;gap:7px 13px;flex-wrap:wrap;margin:12px 8px 2px}
.legend small{overflow-wrap:anywhere;display:flex;align-items:center;gap:5px}
.legend span{width:11px;height:11px;flex:none;border-radius:3px}
.short-week,.week-toggle{display:none}
.slot-preview .scale,.short-week .scale{margin-top:4px}
@container(max-width:690px){
 .schedule{grid-template-columns:1fr;margin-top:10px}
 .schedule ha-list-item-button{--ha-row-item-padding-block:9px}
 .calendar .sheet-title,.calendar:not(.expanded) .week,.calendar.expanded .short-week{display:none}
 .short-week,.week-toggle{display:block}
 .week-toggle{align-self:flex-end;margin-inline-end:4px;--mdc-icon-size:16px}
 .short-week{padding:5px 6px 0}
 .short-week .track,.short-week .scale{margin-inline:9px}
 .short-week .track{margin-top:8px}
 .week{--day-width:42px;padding-inline:7px}
 .week ha-button{--ha-button-height:44px}
 .schedule .sheet-title{min-height:48px}
}
@container(max-width:410px){
 .schedule-top .plan-menu ha-button::part(base){padding:0 4px}
 .schedule-top .plan-menu ha-icon[slot=start]{display:none}
 .schedule .slot-temp{font-size:15px}
}
@container(max-width:340px){.schedule-top>.room-symbol{display:none}}
.times{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
@media(max-width:550px){ha-card.compact{padding:14px 14px 4px}.values{margin-top:14px}.room-title h2{font-size:17px}}
@media(max-width:375px){.profile .room-symbol{width:24px;height:24px;--mdc-icon-size:16px}.room-top{gap:8px}.mode::part(base){flex-direction:column;gap:2px}.mode::part(label){font-size:12px}}
[hidden]{display:none!important}
@media(max-width:550px){main{padding:0 10px 12px}ha-card{padding:14px}article{padding:12px 14px}.row{gap:8px}header{font-size:18px;padding:4px}footer{padding:8px 10px}footer p{display:none}}
`;

class ClimateManagerPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.tab = 0;
    this.index = 0;
    this.day = null;
    this.plan = 0;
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
    if (value && !this._narrow && this.nav) this.revealTab();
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
    this.analysis?.abort();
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
            if (!this.dirty && !this.detail && !this.shadowRoot.querySelector("ha-dialog"))
              return this.reload();
            this.message(
              "Configuration modifiée ailleurs. Rechargez pour obtenir la nouvelle version.",
            );
            return;
          }
          this.status = update.status;
          if (this.tab === 0 && !this.dirty && !this.detail) this.render();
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
    if (data.version !== 4)
      throw new Error("Version de Climate Manager incompatible. Actualisez le panneau.");
    this.detail = null;
    this.revision = data.revision;
    this.saved = data.config;
    this.analysisInfo = data.analysis;
    this.config = structuredClone(data.config);
    this.status = data.status;
    this.dirty = false;
    this.errors.clear();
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
        this.tab = 0;
        this.scrollTop = 0;
      });
    if (this.config.rooms.length) {
      this.dialog(
        "Confirmer le pilotage",
        "Une consigne peut être envoyée immédiatement. Avez-vous arrêté les anciens automatismes des pièces concernées ?",
        "Enregistrer",
        save,
      );
    } else save();
  }
  navigate(tab, index = this.index, { plan, day = this.day } = {}) {
    if (!this.valid()) return false;
    if (this.detail && !this.applyDetail()) return false;
    this.plan = index === this.index ? (plan ?? this.plan) : 0;
    this.day = day;
    this.scrollTop = 0;
    this.tab = tab;
    this.index = index;
    this.render();
  }
  revealTab() {
    // The native tab strip can overflow after a shortcut or a switch to mobile.
    if (!this.nav.hidden)
      this.nav.children[this.tab].scrollIntoView({ block: "nearest", inline: "center" });
  }
  render() {
    this.analysis?.abort();
    clearTimeout(this.clockTimer);
    this.readings.clear();
    const rooms = this.config.rooms;
    this.index = Math.min(this.index, Math.max(0, rooms.length - 1));
    const room = rooms[this.index];
    if (!this.main?.isConnected) this.layout();
    const revealTab = this.nav.hidden || this.nav.active !== String(this.tab);
    this.nav.hidden = !!this.detail;
    this.nav.active = String(this.tab);
    if (revealTab) this.revealTab();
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
            iconButton(
              this.tab === 2 ? "Retour au planning" : "Retour à la pièce",
              "arrow-left",
              () => this.closeDetail(),
            ),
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
    if (this.tab === 4) {
      this.configuration();
      return;
    }
    if (!room) {
      this.main.append(
        card(
          "Configurer le chauffage",
          note("Ajoutez une pièce ou restaurez une configuration YAML de Climate Manager."),
          row(
            button("Ajouter une pièce", () => this.addRoom(), "primary"),
            button("Importer", () => this.navigate(4)),
          ),
        ),
      );
      return;
    }
    if (this.tab === 3) {
      if (this.dirty) this.main.append(note("Analyse de la dernière configuration enregistrée."));
      const current = this.saved.rooms.find((r) => r.id === room.id);
      if (!current) {
        this.main.append(
          card("Analyse", note("Enregistrez cette pièce pour commencer son historique.")),
        );
        return;
      }
      const host = el("div", "inspection", note("Chargement de l’historique…"));
      this.main.append(host);
      const { signal } = (this.analysis = new AbortController());
      import("./analysis.js")
        .then(({ showAnalysis }) => {
          if (!signal.aborted)
            showAnalysis(this, current, host, signal, {
              el,
              icon,
              iconButton,
              dropdown,
              button,
              note,
              symbol,
              roomIcon,
              temp,
              profile: (key) => profile(current, key),
              temperatureColor,
              sources,
              alertBox,
              localTime,
            });
        })
        .catch(() => {
          if (!signal.aborted)
            host.replaceChildren(alertBox("Analyse indisponible. Rechargez le panneau."));
        });
      return;
    }
    if (this.tab === 0) return this.overview();
    if (this.tab === 1) return this.roomEditor(room);
    this.planning(room);
  }
  today() {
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
    return localTime(this.formatter, new Date());
  }
  overview() {
    if (this.dirty)
      this.main.append(
        note("Les décisions affichées correspondent à la dernière configuration enregistrée."),
      );
    const today = this.today();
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
      el("h1", "", "Chauffage par pièce"),
      grid(...this.config.rooms.map((r, i) => this.roomCard(r, i, today))),
    );
  }
  roomCard(r, i, today) {
    const s = this.status[r.id] || {};
    const paused = s.enabled === false;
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
          paused ? "paused" : "",
          pilotState(this.status[r.id]),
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
        el("small", "", paused || s.manual ? "Consigne relevée" : "Consigne"),
        el("strong", "", temp(paused || s.manual ? s.actual : s.target)),
      ),
      el("div", "value", el("small", "", "Mesurée"), measured),
    );
    const source = paused ? "Aucune commande" : s.rule || sources[s.source] || "À enregistrer";
    const name = s.profile_name || (s.profile && profile(r, s.profile));
    const caption = name && name !== source ? name + " · " + source : source;
    const reason = row(
      el("span", "", caption),
      !paused && !s.manual && s.actual !== s.target
        ? el("small", "", "Relevée " + temp(s.actual))
        : null,
      s.pending ? el("ha-badge", "", "En attente") : null,
    );
    reason.classList.add("reason");
    const plan = !this.dirty && r.plans.find((p) => p.name === s.plan);
    const info = el("div", "mini-info");
    if (plan) {
      const bar = el("div", "timeline", dayTrack(r, plan.week[today.day]));
      bar.setAttribute("role", "img");
      bar.setAttribute("aria-label", "Planning du jour · " + s.plan + " · " + days[today.day]);
      info.append(bar);
    }
    let next = "Aucun changement prévu";
    if (s.next) {
      const when = localTime(this.formatter, new Date(s.next));
      const day = when.date === today.date ? "" : days[when.day].slice(0, 3).toLowerCase() + ". ";
      next =
        day + clock(when.minute) + " · " +
        (s.next_profile_name || profile(r, s.next_profile)) + " · " + temp(s.next_target);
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
      el("div", "room-actions", settings, planning),
    );
    room.style.setProperty(
      "--room-color",
      temperatureColor(r.strategy, paused || s.manual ? s.actual : s.target),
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
    return ok;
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
        strategy: "heating",
        profiles: {
          home: heatingProfile("Confort", 20.5),
          idle: heatingProfile("Éco", 19),
          night: heatingProfile("Nuit", 19),
          away: heatingProfile("Absent", 18.5),
          vacances: heatingProfile("Vacances", 16),
        },
        assignments: { idle: "idle", night: "night", away: "away", vacation: "vacances" },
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
    const profiles = Object.keys(room.profiles).map((id) => ["profile:" + id, profile(room, id)]);
    let value = profiles[0][0];
    const choice = this.pick(
      "Profil ou état du planning",
      value,
      [...profiles, ["on", "Créneau actif"], ["off", "Hors créneau"]],
      (v) => (value = v),
    );
    this.dialog(
      "Planning de la pièce",
      "Le profil correspond au créneau explicite. Hors créneau, aucun profil n’est actif sur le planning interne.",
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
    const choices = profileChoices(room);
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
    const data = { name: r.name, climate: r.climate };
    this.openDetail(
      creating ? "Ajouter une pièce" : "Pilotage",
      () => [
        this.form(
          [
            { name: "name", label: "Nom de la pièce", required: true, selector: { text: {} } },
            { ...entityField("climate", "Thermostat", "climate"), required: true },
          ],
          { ...data },
          ({ name, climate }) => {
            data.name = name || "";
            data.climate = climate || "";
          },
        ),
        alertBox(
          "Chauffage uniquement. Un appareil réversible peut démarrer en mode chaud. Arrêtez l’ancien pilotage avant d’enregistrer.",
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
      Object.values(r.assignments).includes(id) ||
      r.rules.some((rule) => rule.profil === id || uses(rule.conditions)) ||
      r.plans.some(
        (p) => uses(p.conditions) || p.week.some((day) => day.some((slot) => slot.target === id)),
      )
    );
  }
  situations(r) {
    const draft = { ...r.assignments };
    const choices = profileChoices(r);
    let advance = r.advance;
    this.openDetail(
      "Profils par situation",
      () => [
        note("Un même profil peut servir dans plusieurs situations."),
        ...Object.entries(situations).map(([key, title]) =>
          this.pick(
            title,
            draft[key] ?? "off",
            key === "vacation" ? [...choices, ["off", "Désactivé · suivre Absent"]] : choices,
            (value) => {
              draft[key] = value === "off" ? null : value;
              if (key === "vacation") this.render();
            },
          ),
        ),
        ...(draft.vacation
          ? [
              field("Anticipation du retour (h)", advance, (v) => (advance = v), {
                type: "number", step: 0.5, min: 0, max: 24, required: true,
              }),
              note("En mode Absent avec un retour futur, le planning reprend ce nombre d’heures avant le retour."),
            ]
          : []),
      ],
      () => {
        r.assignments = draft;
        r.advance = draft.vacation ? advance : 0;
      },
    );
  }
  editProfile(r, id) {
    let name = id ? r.profiles[id].name : "",
      value = id ? r.profiles[id].temperature : 20;
    this.openDetail(
      id ? "Modifier le profil" : "Créer un profil",
      () => [
        field("Nom du profil", name, (v) => (name = v), { required: true, maxLength: 100 }),
        this.temperature("Consigne (°C)", value, (v) => (value = v)),
        id
          ? button(
              "Retirer le profil",
              () => {
                if (this.profileUsed(r, id))
                  return this.message(
                    "Remplacez d’abord ce profil dans les situations, règles ou plannings qui l’utilisent.",
                  );
                delete r.profiles[id];
                this.closeDetail();
                this.changed();
              },
              "danger",
            )
          : null,
      ],
      () => {
        name = name.trim();
        const duplicate = Object.entries(r.profiles).some(
          ([key, p]) => key !== id && p.name.toLowerCase() === name.toLowerCase(),
        );
        if (!name || duplicate) return "Nom manquant ou déjà utilisé.";
        if (id) Object.assign(r.profiles[id], { name, temperature: value });
        else r.profiles[newProfileId(r, name)] = heatingProfile(name, value);
      },
    );
  }
  ruleEditor(r, i = r.rules.length) {
    const creating = i === r.rules.length;
    const rule = creating
      ? { nom: "Nouvelle règle", conditions: [], profil: firstProfile(r), minimum: false }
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
  roomPicker(r) {
    const picker = button(r.name);
    picker.title = r.name;
    picker.append(icon("mdi:chevron-down", "end"));
    return dropdown(picker, [
      ...this.config.rooms.map((other, i) => [
        other.name,
        () => this.navigate(this.tab, i),
        roomIcon(this.ha, other),
      ]),
      ["Ajouter une pièce", () => this.addRoom(), "mdi:plus"],
    ]);
  }
  roomHeader(r) {
    const rooms = this.config.rooms;
    const choose = this.roomPicker(r);
    const options = dropdown(iconButton("Options de la pièce", "dots-vertical"), [
      ["Modifier la pièce", () => this.pilot(r), "mdi:pencil-outline"],
      ["Ajouter une pièce", () => this.addRoom(), "mdi:plus"],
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
    return el(
      "ha-card",
      "sheet-top",
      symbol(roomIcon(this.ha, r), temperatureColor(r.strategy, this.status[r.id]?.target)),
      el(
        "div",
        "sheet-picker",
        choose,
        el("small", status?.enabled === false ? "paused" : "", pilotState(status)),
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
        ? profile(r, rule.profil) + " · " + temp(r.profiles[rule.profil]?.temperature)
        : temp(rule.temperature)) + (rule.minimum ? " minimum" : "");
    const rules = r.rules.map((rule, i) =>
      listEntry(el("span", "priority", i + 1), rule.nom, effect(rule), () => this.ruleEditor(r, i)),
    );
    const profiles = Object.entries(r.profiles).map(([id, value]) => {
      const control = el("ha-control-number-buttons");
      Object.assign(control, {
        value: value.temperature,
        label: value.name,
        locale: this.ha.locale,
        unit: "°C",
        ...climateRange,
      });
      const mark = symbol("mdi:thermometer", temperatureColor(r.strategy, value.temperature));
      control.addEventListener("value-changed", (e) => {
        value.temperature = e.detail.value;
        mark.style.setProperty("--room-color", temperatureColor(r.strategy, value.temperature));
        r.rules.forEach((rule, i) => {
          if (rule.profil === id) rules[i].supportingText = effect(rule);
        });
        this.changed();
      });
      const name = button(value.name, () => this.editProfile(r, id));
      name.classList.add("custom");
      name.append(icon("mdi:pencil-outline", "end"));
      return el("div", "profile", mark, name, control);
    });
    const assignments = Object.entries(situations).map(([key, title]) => {
      const id = r.assignments[key];
      const name = id ? profile(r, id) : "désactivées";
      return name === title ? title : title + " → " + name;
    });
    const n = r.contacts.length;
    const device = this.ha.states[r.climate]?.attributes.friendly_name || r.climate;
    const sheet = grid(
      el(
        "ha-card",
        "",
        heading("Profils", "Créer un profil", () => this.editProfile(r)),
        ...profiles,
        el(
          "ha-list-nav",
          "",
          listEntry(
            symbol("mdi:format-list-bulleted"),
            "Profils par situation",
            assignments.join(" · "),
            () => this.situations(r),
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
    this.day ??= this.today().day;
    this.plan = Math.min(this.plan, r.plans.length - 1);
    const p = r.plans[this.plan];
    const slots = p.week[this.day];
    const intervals = dayIntervals(slots);
    const copy = button("Copier", () => this.copyDay(p));
    copy.accessibleLabel = "Copier la journée";
    copy.prepend(icon("mdi:content-copy", "start"));
    const add = iconButton("Ajouter un créneau", "plus", () => {
      const gap = intervals.find((s) => s.target === undefined);
      if (gap) this.slotEditor(r, p, gap);
      else this.splitFullDay(r, p);
    });
    const list = intervals.map((s) => {
      const gap = s.target === undefined;
      const { label, degrees, color } = slotInfo(r, s.target);
      const mark = symbol("mdi:thermometer", color);
      const entry = listEntry(
        mark,
        intervalLabel(s),
        label,
        () => this.slotEditor(r, p, s),
        el("span", "slot-temp", temp(degrees)),
      );
      if (gap) {
        mark.classList.add("free");
        entry.classList.add("free-slot");
      }
      return entry;
    });
    const panel = grid(
      this.calendar(r, p),
      el(
        "ha-card",
        "",
        el("div", "sheet-title", el("h2", "", days[this.day]), copy, add),
        el("ha-list-nav", "", ...list),
      ),
    );
    panel.classList.add("sheet", "schedule");
    const planner = el("div", "planner", this.planHeader(r, p));
    if (this.plan) {
      const count = p.conditions.length;
      const summary = count === 1 ? p.conditions[0]?.alias || "1 condition" : count + " conditions";
      const edit = button(summary + " · Modifier la variante", () => this.variant(r, p));
      edit.classList.add("plan-conditions");
      edit.prepend(icon("mdi:tune-variant", "start"));
      planner.append(edit);
    }
    planner.append(panel);
    this.main.append(planner);
  }
  planHeader(r, p) {
    const others = this.config.rooms.filter((o) => o !== r);
    const add = ["Ajouter une variante", () => this.variant(r), "mdi:plus"];
    const trigger = button(p.name);
    trigger.title = p.name;
    trigger.prepend(icon("mdi:calendar-month", "start"));
    trigger.append(icon("mdi:chevron-down", "end"));
    const picker = dropdown(trigger, [
      ...r.plans.map((plan, i) => [
        plan.name,
        () => this.navigate(2, this.index, { plan: i }),
        i === this.plan ? "mdi:check" : "mdi:calendar-month",
      ]),
      add,
    ]);
    picker.classList.add("plan-menu");
    const options = [add];
    if (others.length)
      options.unshift([
        "Reprendre une semaine",
        () => this.copyWeek(r, p, others),
        "mdi:content-copy",
      ]);
    if (this.plan)
      options.push(
        ["Modifier la variante", () => this.variant(r, p), "mdi:pencil-outline"],
        [
          "Supprimer la variante",
          () =>
            this.dialog(
              "Supprimer la variante " + p.name + " ?",
              "Ses conditions et ses créneaux seront retirés du brouillon.",
              "Supprimer",
              () =>
                this.edit(() => {
                  r.plans.splice(this.plan, 1);
                  this.plan = 0;
                }),
            ),
          "mdi:delete-outline",
        ],
      );
    return el(
      "ha-card",
      "sheet-top schedule-top",
      symbol(roomIcon(this.ha, r), temperatureColor(r.strategy, this.status[r.id]?.target)),
      el("div", "sheet-picker", this.roomPicker(r)),
      el(
        "div",
        "plan-actions",
        picker,
        dropdown(iconButton("Options du planning", "dots-vertical"), options),
      ),
    );
  }
  dayButton(i, content, action, selected) {
    const b = button(content, action);
    b.accessibleLabel = days[i];
    b.variant = "neutral";
    b.ariaPressed = selected;
    b.classList.toggle("selected", selected);
    return b;
  }
  calendar(r, p) {
    const select = (i) => this.navigate(2, this.index, { day: i });
    const buttons = days.map((name, i) =>
      this.dayButton(i, name.slice(0, 3), () => select(i), i === this.day),
    );
    const used = new Set();
    const rows = p.week.map((slots, i) => {
      const track = dayTrack(r, slots);
      for (const s of dayIntervals(slots)) used.add(s.target);
      const content = el("span", "day", el("span", "", days[i].slice(0, 3) + "."), track);
      return this.dayButton(i, content, () => select(i), i === this.day);
    });
    const legend = el("div", "legend");
    for (const target of used) {
      const { label, degrees, color } = slotInfo(r, target);
      const swatch = el("span", target === undefined ? "free" : "");
      swatch.style.setProperty("--room-color", color);
      if (target !== undefined) swatch.style.background = color;
      legend.append(el("small", "", swatch, label + " · " + temp(degrees)));
    }
    const toggle = button("Voir la semaine", () => {
      const open = calendar.classList.toggle("expanded");
      toggle.textContent = open ? "Réduire" : "Voir la semaine";
      toggle.append(icon(open ? "mdi:chevron-up" : "mdi:chevron-down", "end"));
      toggle.setAttribute("aria-expanded", String(open));
    });
    toggle.append(icon("mdi:chevron-down", "end"));
    toggle.setAttribute("aria-expanded", "false");
    toggle.classList.add("week-toggle");
    const calendar = el(
      "ha-card",
      "calendar",
      el("div", "sheet-title", el("h2", "", "Semaine type")),
      el(
        "div",
        "short-week",
        el("div", "weekdays", ...buttons),
        dayTrack(r, p.week[this.day]),
        scale(),
      ),
      toggle,
      el("div", "week", scale(), ...rows, legend),
    );
    return calendar;
  }
  slotEditor(r, p, original, divide = false) {
    const slots = p.week[this.day];
    const creating = original.target === undefined;
    const slot = { target: firstProfile(r), ...original };
    const others = slots.filter((s) => s !== original);
    let split = divide ? Math.floor((slot.start + slot.end) / 2) : null;
    const problem = () => {
      if (slot.start === null || slot.end === null) return "Saisissez les heures au format HH:MM.";
      if (slot.start >= slot.end) return "La fin doit être après le début du créneau.";
      const conflict = others.find((s) => s.start < slot.end && slot.start < s.end);
      if (conflict) return "Chevauchement avec le créneau " + intervalLabel(conflict) + ".";
      return null;
    };
    const fields = () => {
      const preview = el("div", "slot-preview");
      const update = () => {
        const rows = problem() ? slots : [...others, slot];
        preview.replaceChildren(dayTrack(r, rows), scale());
      };
      update();
      const context = note(r.name + " · " + p.name + " · " + days[this.day]);
      if (split !== null)
        return [
          context,
          preview,
          note("Diviser le créneau " + intervalLabel(slot) + " en deux créneaux de même cible."),
          timeField("Heure de séparation", split, (v) => (split = v)),
        ];
      return [
        context,
        preview,
        el(
          "div",
          "times",
          timeField("Début", slot.start, (v) => {
            slot.start = v;
            update();
          }),
          timeField(
            "Fin",
            slot.end,
            (v) => {
              slot.end = v;
              update();
            },
            true,
          ),
        ),
        this.target(r, slot.target, (v) => {
          slot.target = v;
          update();
        }),
        creating
          ? note(
              "Hors créneau, le profil « " + profile(r, r.assignments.idle) + " » s’applique sans activer de créneau.",
            )
          : row(
              button("Diviser", () => {
                if (!this.valid()) return;
                const error = problem();
                if (error) return this.message(error);
                if (slot.end - slot.start < 2)
                  return this.message("Plage trop courte pour être divisée.");
                split = Math.floor((slot.start + slot.end) / 2);
                this.detail.title = "Diviser le créneau";
                this.render();
              }),
              button(
                "Supprimer",
                () => {
                  slots.splice(slots.indexOf(original), 1);
                  this.closeDetail();
                  this.changed();
                },
                "danger",
              ),
            ),
      ];
    };
    const title = divide
      ? "Diviser le créneau"
      : creating
        ? "Ajouter un créneau"
        : "Modifier le créneau";
    this.openDetail(title, fields, () => {
      const error = problem();
      if (error) return error;
      if (split !== null && (split <= slot.start || split >= slot.end))
        return "Choisissez une heure à l’intérieur du créneau.";
      const added =
        split === null
          ? [slot]
          : [
              { ...slot, end: split },
              { ...slot, start: split },
            ];
      p.week[this.day] = [...others, ...added].sort((a, b) => a.start - b.start);
    });
  }
  splitFullDay(r, p) {
    const options = p.week[this.day].filter((s) => s.end - s.start >= 2);
    if (!options.length) return this.message("Aucun créneau ne peut être divisé.");
    let chosen = "0";
    this.dialog(
      "Journée complète",
      "Choisissez un créneau à diviser.",
      "Diviser",
      () => this.slotEditor(r, p, options[chosen], true),
      this.pick(
        "Créneau",
        chosen,
        options.map((s, i) => [String(i), intervalLabel(s)]),
        (v) => (chosen = v),
      ),
    );
  }
  copyDay(p) {
    const selected = new Set();
    const update = () => {
      buttons.forEach((b, i) => {
        b.classList.toggle("selected", selected.has(i));
        b.ariaPressed = selected.has(i);
      });
      ok.disabled = !selected.size;
    };
    const buttons = days.map((name, i) => {
      const b = this.dayButton(
        i,
        name.slice(0, 3),
        () => {
          if (selected.has(i)) selected.delete(i);
          else selected.add(i);
          update();
        },
        false,
      );
      b.disabled = i === this.day;
      return b;
    });
    const preset = (weekend) => {
      selected.clear();
      days.forEach((_, i) => {
        if (i !== this.day && (weekend ? i >= 5 : i < 5)) selected.add(i);
      });
      update();
    };
    const ok = this.dialog(
      "Copier " + days[this.day].toLowerCase() + " vers",
      "Les créneaux des jours sélectionnés seront remplacés dans le brouillon.",
      "Copier",
      () =>
        this.edit(() => {
          for (const i of selected) p.week[i] = structuredClone(p.week[this.day]);
        }),
      el(
        "div",
        "",
        row(
          button("Lun. – ven.", () => preset(false)),
          button("Week-end", () => preset(true)),
        ),
        el("div", "weekdays", ...buttons),
      ),
    );
    update();
  }
  copyWeek(r, p, others) {
    let source = others[0];
    const choice = this.pick(
      "Pièce source",
      source.id,
      others.map((o) => [o.id, o.name]),
      (id) => (source = others.find((o) => o.id === id)),
    );
    this.dialog(
      "Reprendre une semaine",
      "La semaine standard de la pièce source remplacera « " +
        p.name +
        " ». Les températures de " +
        r.name +
        " seront conservées.",
      "Copier",
      () => {
        const week = structuredClone(source.plans[0].week);
        const byName = new Map(
          Object.entries(r.profiles).map(([id, p]) => [p.name.toLowerCase(), id]),
        );
        for (const slot of week.flat()) {
          if (typeof slot.target !== "string") continue;
          const name = profile(source, slot.target);
          const id = byName.get(name.toLowerCase());
          if (!id)
            return this.message("Créez d’abord le profil « " + name + " » dans " + r.name + ".");
          slot.target = id;
        }
        this.edit(() => (p.week = week));
      },
      choice,
    );
  }
  variant(r, p) {
    const data = p
      ? { name: p.name, conditions: structuredClone(p.conditions) }
      : { name: "Variante " + r.plans.length, conditions: [] };
    this.openDetail(
      p ? "Modifier la variante" : "Ajouter une variante",
      () => [
        field("Nom de la variante", data.name, (v) => (data.name = v), {
          required: true,
          maxLength: 100,
        }),
        this.conditions(data),
        note(
          p
            ? "La première variante dont les conditions sont réunies remplace la semaine standard."
            : "La variante reprend les créneaux de « " + r.plans[this.plan].name + " ».",
        ),
      ],
      () => {
        data.name = data.name.trim();
        if (!data.name || r.plans.some((o) => o !== p && o.name === data.name))
          return "Choisissez un nom de variante unique.";
        if (!data.conditions.length) return "Ajoutez au moins une condition.";
        if (p) Object.assign(p, data);
        else
          this.plan = r.plans.push({ ...data, week: structuredClone(r.plans[this.plan].week) }) - 1;
      },
    );
  }
  exportYaml() {
    this.request(async () => {
      const { yaml } = await this.call("export");
      const link = el("a");
      link.download = "climate-manager.yaml";
      link.href = URL.createObjectURL(new Blob([yaml], { type: "application/yaml" }));
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    });
  }
  importYaml(file) {
    if (!file) return;
    this.request(async () => {
      if (file.size > 1024 * 1024) throw new Error("Le fichier YAML dépasse 1 Mio.");
      const { config, revision } = await this.call("import", { yaml: await file.text() });
      if (this.revision !== revision)
        throw new Error("Configuration modifiée ailleurs. Rechargez avant l’import.");

      const ids = new Set(config.rooms.map((r) => r.id));
      const removed = this.config.rooms.filter((r) => !ids.has(r.id));
      const summary = el(
        "div",
        "import-summary",
        removed.length
          ? alertBox(
              "Pièces retirées à l’enregistrement · " + removed.map((r) => r.name).join(", "),
              "warning",
            )
          : null,
        el(
          "div",
          "",
          el("strong", "", "Maison"),
          note("Mode · " + (config.mode_entity || "Non défini")),
          note("Retour · " + (config.return_entity || "Non défini")),
        ),
        ...config.rooms.map((r) =>
          el(
            "div",
            "",
            el("strong", "", r.name),
            note(r.climate),
          ),
        ),
      );
      this.dialog(
        "Importer la configuration ?",
        "« Enregistrer » remplacera les réglages de la maison et de toutes les pièces.",
        "Charger le brouillon",
        () =>
          this.edit(() => {
            this.config = config;
            this.index = this.plan = 0;
            this.day = null;
            this.tab = config.rooms.length ? 1 : 4;
            this.scrollTop = 0;
          }),
        summary,
      );
    });
  }
  configuration() {
    const c = this.config;
    const file = el("input");
    file.type = "file";
    file.hidden = true;
    file.accept = ".yaml,.yml";
    file.onchange = () => {
      this.importYaml(file.files[0]);
      file.value = "";
    };
    const download = button("Exporter YAML", () => this.exportYaml(), "primary");
    download.prepend(icon("mdi:download", "start"));
    const upload = button("Importer YAML", () => {
      if (this.dirty)
        return this.message("Enregistrez ou annulez vos modifications avant l’import.");
      file.click();
    });
    upload.prepend(icon("mdi:upload", "start"));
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
        "Configuration YAML",
        note(
          "Le fichier regroupe les réglages enregistrés de la maison et de tous les thermostats, y compris les profils, plannings, règles et ouvertures.",
        ),
        row(download, upload, file),
      ),
    );
  }
}

if (!customElements.get("climate-manager-panel"))
  customElements.define("climate-manager-panel", ClimateManagerPanel);
