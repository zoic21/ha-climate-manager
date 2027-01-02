import { drawerStyle, loadSheet, mountDrawer } from "./drawer.js";
import { SlotEdit, clock, dayGroups, dayIntervals, intervalLabel, prepareWeek, profileKey } from "./schedule.js";

// Standalone HA panel. No remote dependencies or HTML interpolation.
const tabs = [
  ["overview", "Vue d’ensemble", "M3 3h8v10H3zM13 3h8v6h-8zM3 15h8v6H3zM13 11h8v10h-8z"],
  ["rooms", "Pièces", "M12 3 2 12h3v9h6v-6h2v6h6v-9h3z"],
  ["analysis", "Analyse", "M3 3v18h18v-2H5V3zm3 12 5-6 4 3 5-7 2 1-7 9-4-3-4 5z"],
  ["config", "Configuration", "M3 5h4V3h2v2h12v2H9v2H7V7H3zm0 6h12V9h2v2h4v2h-4v2h-2v-2H3zm0 6h6v-2h2v2h10v2H11v2H9v-2H3z"],
].map(([path, name, iconPath]) => ({ path: "/climate-manager/" + path, name, iconPath }));
const narrowLabels = ["Accueil", "Pièces", "Analyse", "Config."];
const narrowTabs = tabs.map((tab, i) => ({ ...tab, name: narrowLabels[i] }));
const days = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"];
const sources = {
  schedule: "Planning",
  gap: "Consigne inchangée",
  night: "Mode nuit",
  away: "Absence",
  vacation: "Vacances",
  return: "Retour de vacances",
  preheat: "Chauffe anticipée",
  prestop: "Baisse anticipée",
  window: "Fenêtre ouverte",
  common: "Règle commune",
  rule: "Règle",
  manual: "Manuel",
  forced: "Profil forcé",
  disabled: "Pilotage global arrêté",
  pending: "En attente",
};
const pilotState = (status) => {
  if (!status) return "À enregistrer";
  if (!status.enabled) return sources.disabled;
  return status.manual ? "Pilotage manuel" : "Pilotage actif";
};
const probes = (room) => room.temperature_sensors ?? (room.temperature_sensor ? [room.temperature_sensor] : []);
// Same identity as learning._identity. Display names and contact order are cosmetic.
const learningKey = (room) => JSON.stringify([
  room.climate, [...probes(room)].sort(), [...(room.contacts || [])].sort(),
]);
const resetWarning = "L’apprentissage de cette pièce repartira de zéro à l’enregistrement.";
const heatingProfile = (name, temperature) => ({ name, temperature, tolerance: 0 });
const roomCount = (n) => n + (n === 1 ? " pièce" : " pièces");
const climateRange = { min: 10, max: 25, step: 0.5 };
const profile = (room, key) =>
  room.profiles?.[key]?.name ?? (key === "fixed" ? "Fixe" : key === "off" ? "Arrêt" : key || "—");
const profileThemes = new Map([
  ["confort", ["white-balance-sunny", "#e27521"]],
  ["éco", ["leaf", "#129685"]],
  ["nuit", ["weather-night", "#4c5ab8"]],
  ["absent", ["door-open", "#657983"]],
  ["vacances", ["palm-tree", "#008ba8"]],
]);
const manualTheme = ["mdi:hand-back-right", "#dc8b13"];
// Home Assistant returns a theme name or a custom CSS color. Profiles store #rrggbb.
function profileColor(element, value) {
  const theme = getComputedStyle(element).getPropertyValue("--" + value + "-color").trim();
  const css = theme || value;
  if (!CSS.supports("color", css) || /var\(|currentcolor|inherit|initial|unset|revert/i.test(css)) return null;
  const context = document.createElement("canvas").getContext("2d");
  context.fillStyle = "transparent";
  context.fillStyle = css;
  return /^#[\da-f]{6}$/i.test(context.fillStyle) ? context.fillStyle : null;
}

function profileTheme(name, style) {
  const key = profileKey(name || "");
  const [glyph, color] = profileThemes.get(key === "eco" ? "éco" : key) ?? ["thermometer", "#f47719"];
  return [style?.icon || "mdi:" + glyph, style?.color || color];
}
const profileTemp = (p) => p?.tolerance
  ? p.temperature.toLocaleString("fr-FR") + " ± " + temp(p.tolerance) : temp(p?.temperature);
const toleranceLabel = (p) => p.tolerance ? el("small", "profile-margin", "± " + temp(p.tolerance)) : null;
const profileChoices = (room) =>
  Object.entries(room.profiles).map(([id, t]) => [id, t.name + " · " + profileTemp(t)]);
const ruleTarget = (room, rule) =>
  (rule.profil
    ? profile(room, rule.profil) + " · " + profileTemp(room.profiles[rule.profil])
    : temp(rule.temperature)) + (rule.minimum ? " minimum" : "");
function activationError(rule) {
  if (!rule.conditions || (Array.isArray(rule.conditions) && !rule.conditions.length))
    return "Ajoutez au moins une condition.";
  if (rule.targets && !Object.keys(rule.targets).length && !rule.profile_group?.rooms.length)
    return "Choisissez au moins une pièce.";
}
const firstProfile = (room) => Object.keys(room.profiles)[0];
const profileId = (room, name) => name === null ? null : Object.keys(room.profiles).find(
  (id) => profileKey(room.profiles[id].name) === profileKey(name),
);
const setRoomTarget = (rule, id, value) => {
  if (value === undefined) delete rule.targets[id];
  else rule.targets[id] = value;
};

// Older rules only store concrete local targets. Display the most frequent
// profile as the default without rewriting any targets or reactivating a room.
function profileGroup(rule, rooms) {
  if (rule.profile_group) return rule.profile_group;
  const groups = new Map();
  for (const room of rooms) {
    const target = rule.targets[room.id];
    if (target !== null && typeof target !== "string") continue;
    const name = target === null ? null : profile(room, target);
    const key = name === null ? null : profileKey(name);
    if (!groups.has(key)) groups.set(key, { profile: name, rooms: [] });
    groups.get(key).rooms.push(room.id);
  }
  return [...groups.values()].sort((a, b) => b.rooms.length - a.rooms.length)[0]
    ?? { rooms: rooms.filter((r) => !Object.hasOwn(rule.targets, r.id)).map((r) => r.id) };
}

// Live cards and Recorder must agree. Heat mode alone doesn't mean the valve
// is heating, and an unavailable action isn't an idle reading.
function heatingAction(mode, action) {
  if (!mode || mode === "unknown" || mode === "unavailable") return null;
  if (mode === "off") return 0;
  switch (action) {
    case "heating":
    case "preheating":
      return 1;
    case "off":
    case "idle":
    case "cooling":
    case "fan":
    case "drying":
    case "defrosting":
      return 0;
    default:
      return null;
  }
}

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

// Keep the scale absolute across rooms, with more separation in the usual heating range.
function temperatureColor(strategy, degrees) {
  if (!Number.isFinite(degrees)) return "#849da8";
  if (strategy === "cooling") {
    const demand = Math.max(0, Math.min(1, (30 - degrees) / 12));
    return `hsl(${Math.round(176 + 52 * demand)} 78% ${Math.round(63 - 13 * demand)}%)`;
  }
  const stops = [
    [10, 271, 38], [17, 235, 49], [18, 204, 44], [18.5, 173, 36],
    [19, 94, 40], [20, 43, 52], [21, 20, 52], [22, 4, 51], [25, -13, 35],
  ];
  const i = stops.findIndex(([t]) => t >= degrees);
  const [a, h, l] = stops[Math.max(0, i < 0 ? stops.length - 1 : i - 1)];
  const [b, hue, light] = stops[i] || stops.at(-1);
  const f = b === a ? 0 : (degrees - a) / (b - a);
  return `hsl(${Math.round(h + f * (hue - h))} 77% ${Math.round(l + f * (light - l))}%)`;
}

function slotInfo(room, target) {
  if (target === undefined) return { label: "Plage libre", color: "#849da8" };
  const fixed = typeof target === "number";
  const degrees = fixed ? target : room.profiles[target].temperature;
  const label = fixed ? "Fixe" : profile(room, target);
  const color = fixed ? temperatureColor(room.strategy, degrees) : profileTheme(label, room.profiles[target])[1];
  return { label, degrees, color };
}

const temp = (n) =>
  n === "off" ? "Arrêt" : typeof n === "number" ? n.toLocaleString("fr-FR") + " °C" : "—";
const sensorTemperature = (value, attributes) => {
  const n = typeof value === "string" && value.trim() ? Number(value) : value;
  if (!Number.isFinite(n)) return null;
  switch (attributes?.unit_of_measurement) {
    case "°F": return Math.round((n - 32) * 50 / 9) / 10;
    case "K": return Math.round((n - 273.15) * 10) / 10;
    case "°C": case undefined: return n;
    default: return null;
  }
};
const humidity = (value) => {
  const n = typeof value === "string" && value.trim() ? Number(value) : value;
  return Number.isFinite(n) && n >= 0 && n <= 100 ? n : null;
};

// Use the thermostat's own grid. The 5 °C shortcut releases a manual hold.
function nextTemperature(device, current, direction) {
  if (device?.state !== "heat" || !Number.isFinite(current)) return null;
  const a = device.attributes;
  const singleTarget = a.supported_features & 1; // ClimateEntityFeature.TARGET_TEMPERATURE
  const step = a.target_temp_step ?? climateRange.step;
  const min = a.min_temp ?? climateRange.min;
  const max = a.max_temp ?? climateRange.max;
  if (!singleTarget || ![min, max, step].every(Number.isFinite) || step <= 0) return null;
  const index = (current - min) / step;
  const next = direction > 0 ? Math.floor(index + 1e-6) + 1 : Math.ceil(index - 1e-6) - 1;
  const target = Number((min + next * step).toFixed(6));
  return target >= min && target <= max && target !== 5 ? target : null;
}

// The tile and HA dialog share the same steps. Only a drag opens the ruler.
function comfortGauge({ base_target: base, tolerance, target, correction_reason: reason }) {
  const delta = target - base;
  const scale = el("div", "comfort-scale", el("span", "comfort-track", el("i")),
    ...[["Min.", base - tolerance], ["Cible", base], ["Max.", base + tolerance]].map(([label, t]) =>
      el("div", t === target ? "current" : "", el("strong", "", temp(t)), label)));
  scale.style.setProperty("--point", (50 + 50 * delta / tolerance) + "%");
  const cold = reason === "Froid extérieur", sun = reason === "Apport solaire";
  const explanation = !delta ? "Consigne à la cible" :
    (delta > 0 ? "+" : "−") + temp(Math.abs(delta)) +
    (cold ? " en raison du froid extérieur" : sun ? " grâce au soleil" : " par rapport à la cible");
  return el("div", "comfort-gauge", scale,
    el("div", cold ? "comfort-reason cold" : "comfort-reason",
      icon(cold ? "mdi:snowflake" : sun ? "mdi:weather-sunny" : "mdi:target"), explanation));
}

// Each value occupies one row. The empty top and bottom rows let both limits snap to the centre.
function temperatureWheel(label, initial, format, changed) {
  const { step } = climateRange;
  const list = el("div", "temperature-wheel");
  list.role = "spinbutton";
  list.ariaLabel = label;
  list.tabIndex = 0;
  let value = initial, min, max;
  const paint = () => {
    const index = (value - min) / step;
    list.querySelector(".selected")?.classList.remove("selected");
    list.children[index].classList.add("selected");
    list.ariaValueNow = String(value);
    list.ariaValueText = format(value);
  };
  const align = () => { list.scrollTop = (value - min) / step * list.firstChild.offsetHeight; };
  const select = (next, scroll = true) => {
    next = Math.max(min, Math.min(max, next));
    if (value !== next) {
      value = next;
      paint();
      changed();
    }
    if (scroll) align();
  };
  list.onscroll = () => {
    if (list.firstChild?.offsetHeight)
      select(min + step * Math.round(list.scrollTop / list.firstChild.offsetHeight), false);
  };
  list.onkeydown = (event) => {
    const next = { ArrowUp: value + step, ArrowDown: value - step, Home: min, End: max }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    select(next);
  };
  return {
    node: el("div", "", el("strong", "", label), list),
    get value() { return value; },
    limits(low, high) {
      if (min === low && max === high) return;
      min = low;
      max = high;
      list.ariaValueMin = String(min);
      list.ariaValueMax = String(max);
      list.replaceChildren();
      for (let t = min; t <= max; t += step) {
        const item = el("div", "", format(t));
        item.onclick = () => select(t);
        list.append(item);
      }
      paint();
      align();
    },
  };
}

function temperatureWave() {
  const wave = el("span", "temperature-wave");
  wave.ariaHidden = "true";
  for (let i = 0; i <= 20; i++) {
    const tick = el("i");
    const phase = i * Math.PI / 10;
    tick.style.setProperty("--offset", -2.65 * Math.sin(phase + .18) + "px");
    tick.style.setProperty("--height", 4 + 5 * Math.abs(Math.sin(phase)) + "px");
    tick.style.setProperty("--opacity", .4 + .6 * Math.sin(phase / 2) ** .65);
    wave.append(tick);
  }
  return wave;
}

function bindTemperatureDrag(reading, wave, target, device, preview, commit) {
  let drag, suppressClick = false;
  // Keep the normal HA more-info action for taps and keyboard activation.
  reading.addEventListener("click", (event) => {
    if (suppressClick && event.detail) event.stopImmediatePropagation();
    suppressClick = false;
  }, true);
  reading.onpointerdown = (event) => {
    if (!event.isPrimary || event.button !== 0) return;
    suppressClick = false;
    const state = device();
    if (!state) return;
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, state, value: target };
    reading.setPointerCapture(event.pointerId);
  };
  reading.onpointermove = (event) => {
    if (drag?.id !== event.pointerId) return;
    const dx = event.clientX - drag.x, dy = event.clientY - drag.y;
    if (!drag.width) {
      if (Math.max(Math.abs(dx), Math.abs(dy)) < 6) return;
      suppressClick = true;
      if (Math.abs(dx) <= Math.abs(dy)) { drag = null; return; }
      drag.width = reading.parentElement.clientWidth - 20;
      wave.classList.add("sliding");
    }
    // Walk the same steps as the buttons, including the reserved 5 °C stop.
    const count = Math.min(10, Math.round(Math.abs(dx) * 20 / drag.width));
    let value = target, offset = 0;
    for (let i = 0; i < count; i++) {
      const next = nextTemperature(drag.state, value, Math.sign(dx));
      if (next === null) break;
      value = next;
      offset += Math.sign(dx);
    }
    if (drag.offset === offset) return;
    drag.offset = offset;
    drag.value = value;
    for (let i = 0; i < wave.children.length; i++)
      wave.children[i].classList.toggle("filled", i <= 10 + offset);
    wave.style.setProperty("--position", (10 + offset) * 5 + "%");
    preview(value);
  };
  reading.onpointerup = reading.onpointercancel = reading.onlostpointercapture = (event) => {
    if (drag?.id !== event.pointerId) return;
    const { width, value, state } = drag;
    drag = null;
    if (!width) return;
    wave.classList.remove("sliding");
    preview(target);
    if (event.type !== "pointerup" || value === target || !reading.isConnected) return;
    // A new humidity or activity reading must not cancel the user's gesture.
    const current = device();
    if (current && ["temperature", "target_temp_step", "min_temp", "max_temp"].every(
      key => current.attributes[key] === state.attributes[key])) commit(value);
  };
}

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
function linkReading(button, label, entityId) {
  button.type = "button";
  button.title = label;
  button.ariaLabel = label + " · " + button.textContent;
  button.disabled = !entityId;
  button.onclick = entityId ? () => button.dispatchEvent(new CustomEvent("hass-more-info", {
    bubbles: true, composed: true, detail: { entityId },
  })) : null;
}
function countdown(until) {
  const time = el("time");
  time.dataset.until = until;
  time.setAttribute("role", "timer");
  return time;
}
function windowPill(status, until) {
  const { open } = status.window;
  const pill = el(
    "span", "status-pill window-pill " + (open ? "open" : "closed"),
    icon(open ? "mdi:window-open-variant" : "mdi:window-closed-variant"),
    until ? (open ? "Ouverte" : "Fermée") : "Fenêtre ouverte",
    until ? countdown(until) : null,
  );
  if (until) pill.classList.add("wait");
  pill.role = "group";
  pill.ariaLabel = pill.title = status.contact;
  return pill;
}
const card = (title, ...items) => el("ha-card", "", el("h2", "", title), ...items);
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

function dayLabel(group, short = false) {
  const name = (i) => short ? days[i].slice(0, 3) + "." : days[i];
  return group.length === 1 ? name(group[0]) : name(group[0]) + " – " + name(group.at(-1));
}

function dayTrack(room, slots) {
  const track = el("div", "track");
  track.style.setProperty("--room-color", "#849da8");
  for (const s of slots) {
    const segment = el("span");
    const { label, degrees, color } = slotInfo(room, s.target);
    segment.title = intervalLabel(s) + " · " + (s.label ?? label) + (degrees == null ? "" : " · " + temp(degrees));
    Object.assign(segment.style, {
      left: s.start / 14.4 + "%",
      width: (s.end - s.start) / 14.4 + "%",
    });
    if (s.target === undefined) {
      segment.className = "free";
      segment.style.background = "var(--free)";
    } else {
      const glyph = typeof s.target === "number" ? "mdi:thermometer" : profileTheme(label, room.profiles[s.target])[0];
      segment.style.setProperty("--accent", color);
      const name = el("span", "", icon(glyph), label + " ·\u00a0");
      segment.append(el("b", "", name, temp(degrees).replace(" °C", "°")));
    }
    track.append(segment);
  }
  return track;
}

function profileLabel(label, [glyph, color]) {
  const item = el("span", "profile-label", icon(glyph), el("span", "", label));
  item.style.setProperty("--accent", color);
  return item;
}

function recordedSlot(room, value) {
  if (!value) return { name: "Sans historique", theme: ["mdi:help", "var(--secondary-text-color)"] };
  const { actual, source, rule, name, profile, style, mismatch } = value;
  if (source === "manual") return { name: "Manuel", degrees: actual, theme: manualTheme };
  if (mismatch) return { name: "Écart de consigne", degrees: actual, theme: ["mdi:alert-outline", "#c47719"] };
  const label = name || sources[source] || "Vanne";
  return {
    profileName: source === "window" ? null : name || room.profiles?.[profile]?.name,
    name: rule && rule !== label ? label + " · " + rule : label,
    degrees: actual,
    theme: source === "window" ? ["mdi:window-open-variant", "#657983"]
      : profileTheme(name, style || room.profiles?.[profile]),
  };
}

// Clip the two data sources before joining matching profiles at the cursor.
function dayPeriods(room, planned, day, manual) {
  const now = day.minute;
  const periods = [];
  if (!day.spans.length && now)
    periods.push({ start: 0, end: now, kind: "recorded", ...recordedSlot(room) });
  for (const { start, end, value } of day.spans) {
    if (start >= now) break;
    periods.push({ start, end: Math.min(now, end), kind: "recorded", ...recordedSlot(room, value) });
  }
  for (const slot of planned) {
    if (slot.end <= now) continue;
    const { label, degrees } = slotInfo(room, slot.target);
    const name = slot.label ?? label;
    const style = typeof slot.target === "string" ? room.profiles[slot.target] : slot;
    const theme = profileTheme(name, style);
    const last = periods.at(-1);
    if (!manual && last?.kind === "recorded" && last.profileName && (slot.label || typeof slot.target === "string") &&
        profileKey(last.profileName) === profileKey(name) && last.degrees === degrees) {
      last.kind = "current";
      last.name = name;
      last.end = slot.end;
      last.theme = theme;
    } else {
      periods.push({ start: Math.max(now, slot.start), end: slot.end, kind: "planned", name, degrees, theme });
    }
  }
  return periods;
}

function roomDay(room, slots, today, status, upcoming, day, info) {
  const track = el("div", "day-bands");
  const time = el("time");
  const timeline = el("div", "timeline", time, track);
  const result = el("div", "transition", ...upcoming);
  result.setAttribute("aria-live", "polite");
  const planned = dayIntervals(slots);
  const container = el("div", "room-day", el("strong", "", "Aujourd’hui"));
  const labels = { recorded: "Historique", current: "En cours", planned: "Planning" };
  function paint() {
    const now = day.minute;
    const periods = dayPeriods(room, planned, day, status.manual);
    const visible = upcoming.length > 0 || periods.filter((p) => p.kind !== "planned" && p.degrees != null).length > 1;
    info.classList.toggle("scheduled", visible);
    if (!visible) {
      container.remove();
      day.selection = null;
      return;
    }
    if (!container.parentNode) info.append(container);
    timeline.classList.toggle("continuous", periods.some((p) => p.kind === "current"));
    time.textContent = clock(now);
    const buttons = [];
    let selected;
    for (const { start, end, kind, name, degrees, theme } of periods) {
      const hours = intervalLabel({ start, end });
      const part = el("button", "reading " + kind, icon(theme[0]));
      if (degrees != null) part.append(el("span", "", name));
      part.style.flex = String(end - start);
      part.style.setProperty("--accent", theme[1]);
      part.classList.toggle(kind === "recorded" ? "unknown" : "gap", degrees == null);
      const caption = kind === "current" ? "En cours" : kind === "recorded" ? "Consigne relevée" : "Consigne prévue";
      part.ariaLabel = part.title = [labels[kind], hours, name,
        degrees == null ? null : temp(degrees)].filter(Boolean).join(" · ");
      function select() {
        if (selected) selected.ariaPressed = "false";
        selected = part;
        part.ariaPressed = "true";
        day.selection = kind === "planned" ? end - 1 : start;
        result.replaceChildren(profileLabel(name, theme), el("span", "hours", hours),
          ...(degrees == null ? [] : [el("strong", "", temp(degrees)), el("span", "kind", caption)]));
      }
      part.ariaPressed = "false";
      part.onclick = () => {
        if (selected !== part) return select();
        part.ariaPressed = "false";
        selected = day.selection = null;
        result.replaceChildren(...upcoming);
      };
      const choice = day.selection;
      if (choice != null && choice >= start && choice < end) select();
      buttons.push(part);
    }
    if (!selected) {
      day.selection = null;
      result.replaceChildren(...upcoming);
    }
    track.replaceChildren(...buttons);
  }
  day.minute = today.minute;
  day.paint = paint;
  timeline.role = "group";
  timeline.ariaLabel = [status.manual ? "Planning en pause" : "Planning du jour", status.plan, days[today.day]].filter(Boolean).join(" · ");
  track.classList.toggle("suspended", status.manual);
  container.append(timeline, scale(), result);
  paint();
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

const deleteIcon = "mdi:delete-outline";

function dropdown(trigger, options) {
  trigger.slot = "trigger";
  const menu = el("ha-dropdown", "", trigger);
  options.forEach(([label, , symbol], index) => {
    const option = el("ha-dropdown-item", "", icon(symbol, "icon"), label);
    if (symbol === deleteIcon) option.variant = "danger";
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

function priority(index, draggable = false) {
  return el("span", "priority", icon(draggable ? "mdi:drag" : "mdi:format-list-numbered"), index + 1);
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

const confidence = { low: "faible", medium: "moyenne", high: "élevée" };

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
function button(label, fn, glyph, appearance = "plain") {
  const start = typeof glyph === "string" ? icon(glyph) : glyph;
  if (start) start.slot = "start";
  const btn = el("ha-button", "", start, label);
  btn.type = "button";
  btn.appearance = glyph === deleteIcon ? "accent" : appearance;
  if (glyph === deleteIcon) btn.variant = "danger";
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
const sensorField = (name, label, kind = "temperature") => ({
  name, label,
  selector: { entity: { filter: { domain: "sensor", device_class: kind } } },
});
const style = `
:host{
 display:block;height:100dvh;color:var(--primary-text-color);background:var(--primary-background-color);font:inherit;
 /* Scope the accent to Climate Manager. Keep white labels readable on filled buttons. */
 --climate-card-radius:var(--signature-card-border-radius,22px);
 --climate-icon-radius:var(--signature-icon-border-radius,11px);
 --climate-heat:var(--orange-color,#ff9800);
 --climate-fill:#b74900;
 --primary-color:var(--climate-fill);
 --rgb-primary-color:183,73,0;
 --text-primary-color:#fff;
 --climate-soft:color-mix(in srgb,var(--primary-color) 9%,var(--card-background-color));
 --climate-hover:color-mix(in srgb,var(--primary-color) 16%,var(--card-background-color));
 accent-color:var(--primary-color);
 --mdc-theme-primary:var(--primary-color);
 --mdc-theme-on-primary:var(--text-primary-color);
 /* HA and Web Awesome resolve these aliases on the document before the panel inherits them. */
 --ha-color-text-link:var(--primary-color);
 --ha-color-on-primary-loud:var(--text-primary-color);
 --ha-color-on-primary-normal:var(--primary-color);
 --ha-color-on-primary-quiet:var(--primary-color);
 --ha-color-border-primary-loud:var(--primary-color);
 --ha-color-border-primary-normal:var(--primary-color);
 --ha-color-border-primary-quiet:var(--climate-soft);
 --ha-color-fill-primary-loud-resting:var(--climate-fill);
 --ha-color-fill-primary-loud-hover:color-mix(in srgb,var(--climate-fill) 85%,black);
 --ha-color-fill-primary-loud-active:var(--climate-fill);
 --ha-color-fill-primary-normal-resting:var(--climate-soft);
 --ha-color-fill-primary-normal-hover:var(--climate-hover);
 --ha-color-fill-primary-normal-active:var(--climate-soft);
 --ha-color-fill-primary-quiet-resting:var(--climate-soft);
 --ha-color-fill-primary-quiet-hover:var(--climate-hover);
 --ha-color-fill-primary-quiet-active:var(--climate-soft);
 --wa-color-brand-on-loud:var(--text-primary-color);
 --wa-color-brand-on-normal:var(--primary-color);
 --wa-color-brand-on-quiet:var(--primary-color);
 --wa-color-brand-border-loud:var(--primary-color);
 --wa-color-brand-border-normal:var(--primary-color);
 --wa-color-brand-border-quiet:var(--climate-soft);
 --wa-color-brand-fill-loud:var(--climate-fill);
 --wa-color-brand-fill-normal:var(--climate-soft);
 --wa-color-brand-fill-quiet:var(--climate-soft);
}
:host([dark]){--primary-color:#ff9f3c;--rgb-primary-color:255,159,60}
*{box-sizing:border-box;min-width:0}
.page{height:100%;overflow:auto;scroll-padding-bottom:85px}
.page,.drawer .detail{overflow-anchor:none}
.keep-scroll{position:relative}
.keep-scroll::after{content:"";position:absolute;inset:100% 0 auto;height:var(--scroll-offset);pointer-events:none}
main{width:min(1080px,100%);margin:auto;padding:16px 16px 24px}
/* Shared surfaces. Dialogs and drawers keep HA's own geometry. */
main :where(ha-card){
 --ha-card-border-radius:var(--climate-card-radius);
 border-radius:var(--climate-card-radius);
 border:1px solid var(--signature-card-border-color,color-mix(in srgb,var(--primary-text-color) 5%,transparent));
 box-shadow:var(--signature-card-box-shadow,var(--ha-card-box-shadow,0 2px 10px #00000009))
}
main.connection{padding-top:calc(16px + var(--safe-area-inset-top,env(safe-area-inset-top,0px)))}
h2,h3,p{margin:0}h2{font-size:var(--ha-font-size-xl,20px);font-weight:500}h3{font-size:var(--ha-font-size-m,15px)}
.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.import-summary{display:grid;gap:12px;margin-top:12px;overflow-wrap:anywhere}
.row>ha-selector,.row>ha-input{flex:1 1 152px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(320px,100%),1fr));gap:16px;align-items:start}
ha-card,article,.conditions{display:flex;flex-direction:column;gap:16px;overflow-wrap:anywhere}
ha-card.vacation{padding:6px}ha-card{padding:20px}article{padding:14px;border:1px solid var(--divider-color);border-radius:var(--ha-border-radius-lg,12px)}
.vacation .room-symbol{color:var(--primary-color)}
main>ha-card,main>.row,main>.grid,main>ha-alert{margin-bottom:16px}
main>ha-alert{display:block}
.notice-action{display:flex;align-items:center;gap:4px 12px;flex-wrap:wrap}
.notice-action ha-button{flex:none}
.notice-action ha-button::part(label){white-space:nowrap}
.learning-form{display:grid;gap:10px}
button:focus-visible,summary:focus-visible{outline:2px solid var(--primary-color);outline-offset:-2px}
ha-button:not([slot=fab]){--ha-button-border-radius:12px}
ha-button{max-width:100%;align-self:center;--mdc-icon-size:18px}
ha-button::part(base){height:auto;min-height:44px;padding:8px 14px;box-sizing:border-box;gap:7px}
ha-button::part(label){min-width:0;white-space:normal;line-height:1.3;overflow-wrap:anywhere}
ha-button::part(start),ha-button::part(end){flex:none}
ha-dropdown-item{padding:10px 16px;--mdc-icon-size:20px}
ha-dialog,ha-adaptive-dialog{--ha-dialog-header-white-space:normal;--ha-dialog-header-title-height:auto;overflow-wrap:anywhere}
ha-selector,ha-form,ha-code-editor,ha-input{display:block;width:100%}
ha-code-editor{--code-editor-max-height:50vh}
.drawer .rule-yaml{--code-editor-max-height:65dvh;min-width:0}
.muted,small{font-size:var(--ha-font-size-s,13px);line-height:1.5;color:var(--secondary-text-color)}
/* Overview. The panel can be much narrower than the window with HA's sidebar open. */
main:has(>.room-grid){container:overview / inline-size;padding:clamp(7px,2.4vw,16px)}
.grid.room-grid{grid-template-columns:repeat(2,minmax(0,1fr));gap:clamp(7px,2.2vw,16px);margin-bottom:0}
ha-card.compact{container:tile / inline-size;display:grid;grid-template-columns:100%;grid-template-rows:44px 53px 32px;gap:2px;padding:2px 5px 3px;line-height:1.2}
/* Keep the setpoints aligned across mixed grids, including while dragging. */
.profile-range{position:absolute;inset-inline:0;bottom:-1px;text-align:center;pointer-events:none;
 color:var(--secondary-text-color);font-size:11.5px;line-height:13px}
.setpoint:has(.sliding) .profile-range{visibility:hidden}
.room-grid:has(.profile-range) .setpoint .reading{padding-bottom:28px}
.room-grid:has(.profile-range) .temperature-wave:not(.sliding){bottom:14px}
@container overview (width < 500px){
 .room-grid:has(.profile-range) ha-card.compact{grid-template-rows:44px 61px 32px}
}
@container overview (min-width:500px){
 ha-card.compact{grid-template-rows:54px 68px 40px;gap:6px;padding:8px 12px 6px}
 .profile-range{font-size:13px;line-height:15px;bottom:-2px}
 .room-grid:has(.profile-range) .setpoint .reading{padding-bottom:32px}
 .room-grid:has(.profile-range) .temperature-wave:not(.sliding){bottom:15px}
}
@container overview (min-width:720px){.grid.room-grid{grid-template-columns:repeat(3,minmax(0,1fr))}}
.room-symbol{height:44px;width:44px;display:grid;place-items:center;flex:none;border-radius:50%;background:color-mix(in srgb,var(--room-color) 17%,transparent);color:color-mix(in srgb,var(--room-color) 68%,var(--primary-text-color))}
.room-top,.measurements,.measurements .reading,.setpoint,.reason,.reason span,.next,.room-tools{display:flex;align-items:center}
.room-top{gap:7px;padding-inline-end:3px}
.room-top .room-symbol{--room-color:var(--secondary-text-color);position:relative}
.room-top .room-symbol[data-activity=idle]{--room-color:#81909b}
.room-top .room-symbol[data-activity=heating]{--room-color:var(--climate-heat)}
.reading{appearance:none;background:none;border:0;border-radius:6px;padding:0;color:inherit;font:inherit;font-variant-numeric:inherit;text-align:start;white-space:inherit;-webkit-tap-highlight-color:transparent;-webkit-user-select:none;user-select:none}
.reading:enabled{cursor:pointer;touch-action:manipulation}
.reading:disabled{opacity:1;-webkit-text-fill-color:currentColor}
.mode{flex:none;display:grid;place-items:center;width:44px;height:44px;border-radius:14px}
.mode .room-symbol{width:36px;height:36px;--mdc-icon-size:22px;border-radius:var(--climate-icon-radius)}
.mode-badge{position:absolute;bottom:-4px;left:-4px;display:grid;place-items:center;width:16px;height:16px;border-radius:50%;
 box-shadow:0 0 0 1.5px var(--card-background-color);--mdc-icon-size:13px;color:#07331f;background:#77cb90}
.mode[aria-checked=false] .mode-badge{color:#412903;background:#ffc35c;--mdc-icon-size:12px}
.mode:disabled .mode-badge{opacity:.65}
.room-title{flex:1;align-self:stretch}
.room-title span{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;font-size:var(--signature-name-font-size,14px);font-weight:600;line-height:17px;letter-spacing:-.2px;overflow-wrap:anywhere}
.compact .room-top>ha-icon-button{display:none}
.value{white-space:nowrap;line-height:1.2;font-variant-numeric:tabular-nums}
.room-footer{display:flex;gap:6px;padding-inline:4px}
.measurements{flex:none;color:var(--secondary-text-color)}
.measurements .reading{gap:3px;font-size:13px;--mdc-icon-size:15px;min-height:32px}
.measurements strong{font-weight:400;letter-spacing:-.25px}
.measurements ha-icon,.reason ha-icon{flex:none}
.setpoint{position:relative}
.setpoint .reading{flex:1;min-height:44px;text-align:center}
.compact .setpoint .reading{height:100%;padding-bottom:12px;-webkit-touch-callout:none}
.adjustable .reading:enabled{touch-action:pan-y pinch-zoom;-webkit-touch-callout:none}
.setpoint strong{display:inline-block;font-size:25px;font-weight:600;letter-spacing:-.8px}
.compact .setpoint .unit{font-size:14px;font-weight:400;color:var(--secondary-text-color);letter-spacing:-.35px}
.setpoint ha-icon-button{position:relative;--ha-icon-button-size:44px;--ha-icon-button-border-radius:var(--climate-icon-radius);--mdc-icon-size:19px;flex:none;touch-action:manipulation;color:var(--primary-color)}
.compact .setpoint ha-icon-button{transform:translateY(-2px)}
.setpoint ha-icon-button::before{content:"";position:absolute;inset:5px;pointer-events:none;border-radius:var(--climate-icon-radius);background:color-mix(in srgb,currentColor 10%,transparent)}
.compact .setpoint:has(.sliding) ha-icon-button{transform:translateY(-9px)}
.setpoint.offline{color:var(--secondary-text-color)}
.setpoint ha-icon-button[disabled]{color:var(--secondary-text-color)}
.temperature-wave{position:absolute;bottom:2px;left:50%;transform:translateX(-50%);width:min(78px,100% - 88px);height:14px;
 display:flex;align-items:center;justify-content:space-between;pointer-events:none;direction:ltr;--position:50%}
.temperature-wave i{width:2px;height:5px;border-radius:4px;background:color-mix(in srgb,var(--secondary-text-color) 27%,transparent);opacity:var(--opacity)}
.compact .temperature-wave:not(.sliding) i:nth-child(even){opacity:0}
.temperature-wave i:nth-child(4n+1){height:4px}
.temperature-wave i:nth-child(11){height:7px}
.temperature-wave.heating{--ink:var(--climate-heat);background:radial-gradient(ellipse,color-mix(in srgb,var(--ink) 18%,transparent),transparent 72%)}
.temperature-wave.heating i{height:var(--height);transform:translateY(var(--offset));background:var(--ink)}
.temperature-wave.sliding{--ink:var(--primary-color);width:calc(100% - 20px)}
.temperature-wave.sliding i{opacity:1;height:8px;transform:none;background:color-mix(in srgb,var(--secondary-text-color) 44%,transparent)}
.temperature-wave.sliding i.filled{background:var(--ink)}
.temperature-wave.sliding i:nth-child(even){height:5px}
.temperature-wave.sliding i:nth-child(10n+1){height:11px}
.temperature-wave.sliding::after{content:"";position:absolute;left:var(--position);transform:translateX(-50%);border-radius:50%;width:10px;height:10px;
 border:2px solid var(--ink);background:radial-gradient(circle,var(--ink) 2px,var(--card-background-color) 2.5px);box-shadow:0 1px 4px #0002}
@media(prefers-reduced-motion:no-preference){
 .temperature-wave{transition:width .15s ease-out}
 .temperature-wave:not(.sliding) i{transition:height .25s,transform .25s,background-color .25s}
 .room-top .room-symbol{transition:background-color .25s,color .25s}
}
.reason{flex:1;justify-content:space-between;gap:4px;font-size:12px;color:var(--secondary-text-color);white-space:nowrap;--mdc-icon-size:14px}
.reason span{gap:3px}
.reason .source.colored{color:color-mix(in srgb,var(--accent) 60%,var(--primary-text-color));font-weight:500}
.compact:not([data-issue]) .reason.manual{color:color-mix(in srgb,#dc8b13 70%,var(--primary-text-color));font-weight:500}
.reason .caption{display:block;overflow:hidden;text-overflow:ellipsis}
.reason .until{flex:none;font-variant-numeric:tabular-nums}
.reason .until:not(.wait){display:none}
.reason .until b{font-weight:inherit}
.reason .status-pill{font-size:inherit;overflow:hidden;--mdc-icon-size:15px}
.window-pill.open{color:color-mix(in srgb,var(--orange-color,#ff9800) 69%,var(--primary-text-color))}
.window-pill.closed{color:color-mix(in srgb,var(--green-color,#4caf50) 69%,var(--primary-text-color))}
.window-pill time::before{content:"·";margin-inline-end:4px}
.compact[data-issue]{--issue:var(--warning-color,#ff9800);border-color:color-mix(in srgb,var(--issue) 45%,var(--divider-color))}
.compact[data-issue=fault]{--issue:var(--error-color,#db4437)}
.compact[data-issue] .reason{color:color-mix(in srgb,var(--issue) 68%,var(--primary-text-color))}
.compact[data-issue] .caption,.reason .window-pill:not(.wait){white-space:normal}
@container tile (max-width:245px){
 .reason>ha-icon,.reason .wait ha-icon{display:none}
 .reason .window-pill.wait{flex-wrap:wrap;gap:0 4px}
 .window-pill.wait time{margin:0}
 .window-pill.wait time::before{display:none}
}
@container tile (max-width:169px){
 .room-footer{gap:4px;padding-inline:2px}
 .measurements .reading,.reason,.reason span{gap:2px}
 .measurements .reading{font-size:12px;--mdc-icon-size:13px}
}
@container tile (max-width:158px){
 .room-top{gap:4px}
 .profile-range{font-size:11px;letter-spacing:-.15px}
 /* Use the side padding for the touch targets without covering the value. */
 .compact .setpoint{margin-inline:-5px}
 .compact .setpoint .unit{font-size:12px}
 .setpoint strong{font-size:22px}
 .setpoint strong.precise{font-size:17px}
}
@container tile (max-width:136px){
 .room-title span{font-size:var(--signature-name-font-size,13px)}
 .room-footer{padding:0}
 .reason{font-size:11.5px;--mdc-icon-size:12px}
 .setpoint strong{font-size:20px}
}
@container overview (min-width:500px){
 .room-top{gap:10px}
 .room-title span{font-size:var(--signature-name-font-size,18px);line-height:21px}
 .compact .room-top>ha-icon-button{display:block;color:var(--secondary-text-color);flex:none;--ha-icon-button-size:44px}
 .mode{width:52px;height:52px}
 .mode .room-symbol{width:44px;height:44px;--mdc-icon-size:24px}
 .mode-badge{width:22px;height:22px;--mdc-icon-size:17px}
 .room-footer{gap:12px;padding-inline:5px}
 .room-footer .measurements .reading{font-size:16px;--mdc-icon-size:18px;min-height:40px}
 .setpoint strong{font-size:32px}
 .compact .setpoint .unit{font-size:18px}
 .compact .setpoint ha-icon-button{--ha-icon-button-size:54px;--mdc-icon-size:24px}
 .temperature-wave{width:100px;bottom:4px}
 .temperature-wave i{width:3px}
 .reason{font-size:14px;--mdc-icon-size:17px}
 .reason span{gap:5px}
 .reason .until:not(.wait){display:flex}
}
@container tile (max-width:279px){
 .reason .until b{display:none}
}
@container tile (min-width:190px) and (max-width:245px){
 .room-top{gap:6px}
 .room-title span{font-size:var(--signature-name-font-size,16px);line-height:20px}
 .room-footer{padding:0;gap:6px}
 .reason{font-size:13px}
}
.room-body{display:grid;gap:16px;container:room / inline-size;font-size:14px;overflow-wrap:anywhere}
.room-detail.drawer .room-body{gap:24px}
.room-detail.drawer .room-control{padding-block:10px}
.room-detail :is([slot="headerTitle"],[slot="title"]){display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.room-tools{flex:none}
.room-tools ha-icon-button{color:var(--primary-color);--ha-icon-button-size:44px;--mdc-icon-size:21px}
.room-detail .measurements{gap:4px 12px;flex-wrap:wrap}
.room-detail .measurements .reading{gap:4px;font-size:14px;--mdc-icon-size:16px}
.room-detail .measurements .openings{margin-inline-start:auto;border-radius:20px;padding:4px 10px;font-size:13px;
 background:color-mix(in srgb,var(--primary-text-color) 5%,transparent)}
.openings ha-icon:first-child,.contact-list .closed{color:color-mix(in srgb,var(--success-color) 68%,var(--primary-text-color))}
.room-detail .measurements .openings.alert{background:color-mix(in srgb,var(--orange-color,#ff9800) 13%,transparent)}
.openings.alert,.openings.alert ha-icon,.contact-list .alert{color:color-mix(in srgb,var(--orange-color,#ff9800) 60%,var(--primary-text-color))}
.openings[aria-expanded=true] ha-icon:last-child{transform:rotate(180deg)}
.contact-list{font-size:13px;margin-top:6px;border-radius:12px;padding:4px 12px;background:color-mix(in srgb,var(--primary-text-color) 4%,transparent)}
.contact-list .row{justify-content:space-between;padding:8px 0;flex-wrap:nowrap}
.contact-list .row+.row{border-top:1px solid var(--divider-color)}
.contact-list strong{flex:none;font-weight:500}
.contact-list small{display:block;font-size:12px}
@container room (max-width:320px){
 .room-detail .measurements{gap:4px 8px}
 .room-detail .measurements .reading{font-size:13px;gap:3px}
 .room-detail .measurements .openings{padding-inline:7px;font-size:12px}
}
.room-detail ha-switch{flex:none;margin-inline-end:2px;--auto:color-mix(in srgb,var(--green-color,#4caf50) 74%,var(--primary-text-color));--ha-switch-checked-background-color:color-mix(in srgb,var(--auto) 16%,var(--card-background-color));--ha-switch-checked-border-color:var(--auto);--ha-switch-checked-thumb-background-color:var(--auto);--ha-switch-checked-thumb-border-color:var(--auto)}
.room-detail ha-switch::part(label){font-size:14px;color:color-mix(in srgb,var(--orange-color,#ff9800) 68%,var(--primary-text-color))}
.room-detail ha-switch.auto::part(label){color:var(--auto)}
.room-detail ha-switch::part(base){flex-direction:row-reverse;gap:6px;min-height:44px}
@media(max-width:359px){
 .room-detail ha-switch::part(base){flex-direction:column-reverse;gap:0}
 .room-detail ha-switch::part(label){font-size:12px;line-height:16px}
}
.room-control{text-align:center;color:var(--secondary-text-color);padding:0 3%}
.room-control .setpoint{margin-top:3px}
.room-control .setpoint{color:var(--primary-text-color)}
.room-body>.row{justify-content:space-between}
.room-control .setpoint .reading{padding-bottom:40px}
.room-control .setpoint strong{font-size:clamp(38px,15cqi,54px);font-weight:600;letter-spacing:-.04em}
.room-control .setpoint .precise{font-size:clamp(32px,12cqi,48px)}
.room-control .setpoint .unit{font-size:.46em;letter-spacing:-.02em;font-weight:400;color:var(--secondary-text-color)}
.room-control ha-icon-button{--ha-icon-button-size:46px;--mdc-icon-size:24px;margin-bottom:40px}
.room-control ha-icon-button::before{inset:0}
.room-control .temperature-wave:not(.sliding){height:32px;width:152px;bottom:4px}
.room-control .temperature-wave i{width:3px}
.room-control .temperature-wave.heating:not(.sliding) i{transform:translateY(calc(1.9 * var(--offset)));height:calc(1.9 * var(--height))}
.room-control .temperature-wave.sliding{bottom:12px}
.room-control:has(.heating) .activity{font-weight:500;color:color-mix(in srgb,var(--orange-color,#ff9800) 66%,var(--primary-text-color))}
.room-control .valve{display:flex;align-items:center;gap:5px;margin:8px auto 0;color:var(--secondary-text-color);--mdc-icon-size:16px}
.mini-info{display:grid;align-content:start;gap:8px;line-height:1.35}
.mini-info.scheduled:not(.adaptive){border-top:1px solid var(--divider-color);padding-top:5px}
.room-profile{position:relative;overflow-wrap:anywhere}
.room-profile:has(.edit-comfort) .source{margin-inline-end:44px}
.edit-comfort{position:absolute;inset:0 0 auto auto;color:var(--primary-color);--ha-icon-button-size:44px;--mdc-icon-size:20px}
.mini-info:not(.scheduled) .room-profile:not(.comfort){background:color-mix(in srgb,var(--primary-text-color) 4%,transparent);padding:11px 14px;border-radius:17px}
.mini-info:not(.scheduled) .room-profile:not(.comfort) .edit-comfort{top:11px;right:6px}
.room-detail .source{display:grid;grid-template-columns:1fr auto;gap:6px;align-items:center;cursor:pointer;min-height:44px;color:var(--secondary-text-color);--mdc-icon-size:17px}
.source-text{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:3px 8px}
.room-detail .source::-webkit-details-marker{display:none}
.origin[open] .source>ha-icon{transform:rotate(90deg)}
.origin .row{justify-content:space-between;font-size:14px;gap:4px 12px;padding:6px 0;color:var(--secondary-text-color)}
.origin .row span{color:var(--primary-text-color)}
.profile-label{display:flex;align-items:center;gap:6px;color:color-mix(in srgb,var(--accent) 64%,var(--primary-text-color));font-size:15px;font-weight:500}
.profile-label ha-icon{flex:none;--mdc-icon-size:17px}
.profile-style{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:12px}
@media(max-width:600px){.profile-style{grid-template-columns:minmax(0,1fr)}}
.profile-copy{display:grid;justify-items:center;gap:4px;text-align:center;border-top:1px solid var(--divider-color);padding-top:10px}
.source .profile-label{font-size:16px;font-weight:600}
.source .profile-label ha-icon{--mdc-icon-size:19px}
.mini-info:not(.scheduled,.adaptive) .source{grid-template-columns:38px 1fr auto;gap:2px 12px}
.mini-info:not(.scheduled,.adaptive) .source :is(.source-text,.profile-label){display:contents}
.mini-info:not(.scheduled,.adaptive) .source .profile-label ha-icon{grid-row:1/3;display:grid;place-items:center;--mdc-icon-size:21px;width:38px;height:38px;border-radius:13px;background:color-mix(in srgb,var(--accent) 15%,transparent)}
.mini-info:not(.scheduled,.adaptive) .source>ha-icon{grid-column:3;grid-row:1/3}
.mini-info:not(.scheduled,.adaptive) .source .next{font-size:13px}
.comfort{background:var(--climate-soft);border-radius:16px;padding:0 14px 12px}
.comfort .source{grid-template-columns:auto 1fr;gap:4px}
.comfort .source-text{display:grid;gap:0;justify-content:start;padding-block:6px}
.comfort .source strong{font-size:16px;color:var(--primary-color)}
.comfort .next{font-size:13px}
.comfort .edit-comfort{right:4px}
.comfort-gauge{color:var(--secondary-text-color);font-variant-numeric:tabular-nums}
.comfort-scale{display:grid;grid-template-columns:26% auto 26%;text-align:center;align-items:center;font-size:13px}
.comfort-scale strong{display:block;color:var(--primary-text-color);white-space:nowrap;font-size:clamp(15px,4.6cqi,18px)}
.comfort-scale .current strong{color:var(--primary-color)}
.comfort-track{grid-column:1/-1;position:relative;height:2px;margin:12px 13%;background:var(--divider-color)}
.comfort-track::before,.comfort-track::after,.comfort-track i::after{content:"";position:absolute;inset:50% auto auto 0;
 transform:translate(-50%,-50%);width:10px;height:10px;border-radius:50%;background:var(--secondary-text-color)}
.comfort-track::after{left:100%}
.comfort-track i{position:absolute;inset:0;z-index:1;background:linear-gradient(to right,transparent min(50%,var(--point)),
 var(--primary-color) min(50%,var(--point)) max(50%,var(--point)),transparent max(50%,var(--point)))}
.comfort-track i::before{content:"";position:absolute;left:50%;top:-5px;height:12px;width:2px;background:var(--secondary-text-color)}
.comfort-track i::after{left:var(--point);width:13px;height:13px;background:var(--primary-color)}
.comfort-reason{display:flex;align-items:center;gap:8px;margin-top:10px;padding-top:9px;border-top:1px solid var(--divider-color)}
.comfort-reason ha-icon{--mdc-icon-size:18px;color:var(--primary-color);flex:none}
.comfort-reason.cold ha-icon{color:var(--blue-color,#2196f3)}
.comfort-editor{position:fixed;inset:auto 26px 18px auto;margin:0;padding:0;max-width:100%;max-height:calc(100dvh - 40px);
 border:none;border-radius:20px 20px 14px 14px;background:var(--card-background-color);color:var(--primary-text-color);
 box-shadow:0 -4px 24px #0002;overscroll-behavior:contain}
.comfort-editor:focus{outline:none}
.comfort-editor::backdrop{background:#0005}
:host([narrow]) .comfort-editor{inset:auto 0 0;width:100%;border-radius:20px 20px 0 0}
.comfort-fields{padding:10px 18px max(16px,var(--safe-area-inset-bottom,0px));overflow-wrap:anywhere}
.comfort-grip{display:none}
:host([narrow]) .comfort-grip{height:20px;display:grid;place-items:center;touch-action:none}
.comfort-grip::before{content:"";width:48px;height:5px;border-radius:4px;background:var(--divider-color)}
.comfort-fields .row{justify-content:space-between;flex-wrap:nowrap}
.comfort-fields h2{font-weight:600}
.comfort-fields p{color:var(--secondary-text-color);font-size:14px}
.comfort-fields footer{display:flex;justify-content:flex-end;margin-top:12px}
.comfort-fields footer ha-button{--ha-button-border-radius:24px}
.comfort-fields output{display:block;text-align:center;font-size:18px;font-weight:600}
.comfort-fields [role=alert]{color:var(--error-color);margin-top:8px}
.comfort-fields [role=alert]:empty{display:none}
.comfort-wheels{display:grid;grid-template-columns:1fr 1fr;text-align:center;margin:20px 0 12px;
 --step:44px;font-variant-numeric:tabular-nums;position:relative}
.comfort-wheels::before{content:"";position:absolute;inset:auto 0 var(--step);height:var(--step);border-radius:12px;
 background:var(--climate-soft);pointer-events:none}
.comfort-wheels strong{display:block;font-size:16px}
.temperature-wheel{height:calc(3 * var(--step));padding-block:var(--step);overflow-y:auto;scrollbar-width:none;
 overscroll-behavior:contain;scroll-snap-type:y mandatory;touch-action:pan-y;user-select:none;-webkit-user-select:none;position:relative}
.temperature-wheel:focus-visible{outline:2px solid var(--primary-color);border-radius:12px}
.temperature-wheel>div{line-height:var(--step);scroll-snap-align:center;cursor:pointer;font-size:17px;color:var(--secondary-text-color)}
.temperature-wheel .selected{color:var(--primary-color);font-weight:600;font-size:20px}
@media(prefers-reduced-motion:no-preference){.comfort-editor[open]{animation:comfort-in .18s ease-out}}
@keyframes comfort-in{from{transform:translateY(25%);opacity:0}}
.room-day .timeline{padding-top:22px;margin-top:8px}
.room-day .timeline::after{top:21px;height:43px;width:2px;pointer-events:none;box-shadow:0 0 0 1px var(--card-background-color)}
.room-day .timeline.continuous::after{top:19px;height:9px;width:9px;border-radius:0;clip-path:polygon(0 0,100% 0,50% 100%);box-shadow:none}
.room-day time{position:absolute;top:0;white-space:nowrap;left:clamp(2.1em,var(--now),100% - 2.1em);transform:translateX(-50%);border-radius:7px;background:var(--primary-text-color);color:var(--card-background-color);font-size:12px;font-weight:600;padding:2px 6px;font-variant-numeric:tabular-nums}
.day-bands{display:flex;height:46px}
.day-bands button{display:flex;align-items:center;justify-content:center;container-type:inline-size;position:relative;--mdc-icon-size:16px;color:color-mix(in srgb,var(--accent) 60%,var(--primary-text-color))}
.day-bands button span{display:none;position:relative;margin-inline-start:5px;font-size:12px;font-weight:500;max-width:calc(100% - 36px);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
@container (min-width:94px){.day-bands button span{display:block}}
.day-bands button::before{content:"";position:absolute;inset:8px min(1px,10%);border-radius:6px}
.day-bands .gap::before{background:repeating-linear-gradient(130deg,var(--divider-color) 0 3px,transparent 3px 6px)}
.day-bands .gap ha-icon,.day-bands .unknown ha-icon{display:none}
.day-bands button[aria-pressed=true]::after{content:"";position:absolute;bottom:1px;left:50%;transform:translateX(-50%);width:min(17px,85%);height:3px;background:currentColor;border-radius:4px}
.day-bands .recorded{--tint:29%}
.day-bands .current{--tint:24%}
.day-bands .unknown{--tint:13%}
.day-bands button[aria-pressed=true]:not(.unknown){--tint:43%}
.day-bands button:not(.gap)::before{background:color-mix(in srgb,var(--accent) var(--tint,13%),transparent)}
.day-bands ha-icon{position:relative}
@container (max-width:22px){.day-bands ha-icon{display:none}}
.day-bands.suspended .planned{filter:grayscale(.45);opacity:.7}
.room-day .scale{margin-top:-3px}
.transition{display:flex;align-items:center;gap:8px;margin-top:8px;min-height:28px}
.transition:empty{display:none}
.transition strong{flex:none;margin-inline-start:auto;white-space:nowrap;font-size:16px;font-weight:600}
.transition .hours{flex:none;color:var(--secondary-text-color);font-variant-numeric:tabular-nums}
.transition:has(.kind){display:grid;grid-template-columns:1fr auto;gap:3px 8px}
.transition .kind{font-size:13px;color:var(--secondary-text-color);text-align:end}
.transition:has(.kind) strong{grid-row:1;grid-column:2}
.timeline{position:relative;margin:2px 0;overflow:visible}
.timeline::after{content:"";position:absolute;left:var(--now);width:3px;height:15px;top:-4px;transform:translateX(-50%);background:var(--primary-text-color);box-shadow:0 0 0 1.5px var(--card-background-color);border-radius:2px}
.next{color:var(--secondary-text-color);font-size:14px;gap:6px;--mdc-icon-size:17px}
.next.wait{color:var(--primary-text-color);--mdc-icon-size:18px}
.next>ha-icon,.next.wait>time{flex:none}
.wait time{margin-left:auto;font-weight:500;white-space:nowrap;font-variant-numeric:tabular-nums}
/* Room comparisons */
.comparison{container-type:inline-size;gap:0;padding:12px 18px;font-variant-numeric:tabular-nums}
.comparison .tools{display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;padding:0 0 8px;--mdc-icon-size:18px}
.comparison .tools>ha-button{margin-inline-start:auto}
.comparison .tools ha-dropdown ha-button::part(base){color:var(--primary-text-color)}
@container(max-width:680px){
 .comparison .tools>ha-button::part(base){min-width:44px;min-height:44px;padding:8px;gap:0;--mdc-icon-size:24px}
 .comparison .tools>ha-button>span{display:none}
}
ha-dropdown>ha-button[slot=trigger]::part(base){padding:8px 12px}
.schedules-view>.weekdays{width:min(360px,100%);align-self:flex-end}
.modes{display:flex;gap:2px;background:color-mix(in srgb,var(--secondary-text-color) 8%,transparent);border-radius:14px;padding:3px}
.modes ha-button::part(base){border-radius:11px;padding:5px 12px;gap:5px}
.modes ha-button.active::part(base){color:var(--primary-color);background:var(--card-background-color);box-shadow:0 1px 5px #0001}
@container(max-width:550px){
 .comparison .tools{gap:4px;padding-bottom:5px}
 .comparison .tools>ha-button{order:1;margin:0}
 .comparison .modes{margin-inline-start:auto}
 .comparison .tools .modes ha-button::part(base){padding:5px 8px;gap:0}
 .comparison .tools ha-dropdown ha-button::part(base){padding-inline:1px;gap:3px}
 .comparison .tools .modes ha-button::part(start),.comparison .tools ha-dropdown ha-button::part(start){display:none}
}
@container(max-width:332px){
 .comparison .tools ha-dropdown ha-button::part(label){display:none}
 .comparison .tools ha-dropdown ha-button::part(start){display:flex}
}
.comparison .comparison-row{width:100%;display:block;--ha-button-height:auto;border-top:1px solid var(--divider-color)}
.comparison-row::part(base){color:var(--primary-text-color);width:100%;padding:0;height:auto;border-radius:8px}
.comparison-row::part(label){display:block;flex:1;min-width:0}
.compare-grid{display:grid;grid-template-columns:24% minmax(0,1fr) 18px;gap:12px;align-items:center;padding:12px;min-height:64px;font-size:15px;line-height:1.35;text-align:left}
.compare-grid>.room-name{font-size:var(--signature-name-font-size,15px);display:flex;align-items:center;gap:10px;overflow-wrap:anywhere}
.room-name small{display:block}
.room-name .room-symbol{width:34px;height:34px;--mdc-icon-size:20px;background:var(--secondary-background-color);color:var(--secondary-text-color);border-radius:var(--climate-icon-radius)}
.compare-grid>.chevron{--mdc-icon-size:18px;color:var(--secondary-text-color)}
.compare-grid.axis{font-size:13px;font-weight:500;min-height:44px;color:var(--secondary-text-color);padding-block:8px}
.compare-grid .scale{font-weight:400;font-size:13px}
.comparison .legend{border-top:1px solid var(--divider-color);margin:0;justify-content:end;padding:14px 6px 3px}
.comparison .track{height:32px}
.schedules-view:not(.live) .timeline::after{display:none}
.schedules-view.live .timeline::after{top:-3px;height:38px;pointer-events:none}
.schedules-view.live .scale{position:relative}
.schedules-view.live .scale>time{position:absolute;left:clamp(23px,var(--now),100% - 23px);transform:translateX(-50%);background:var(--card-background-color);box-shadow:0 0 0 4px var(--card-background-color);border-radius:8px;color:var(--primary-text-color);font-weight:600;min-width:46px;text-align:center}
@container(max-width:665px){
 .compare-grid{grid-template-columns:minmax(0,1fr) 18px;gap:6px;padding:12px 8px}
 .compare-grid>.room-name{gap:7px}
 .room-name .room-symbol{width:26px;height:26px;--mdc-icon-size:17px}
 .compare-grid>.chevron{grid-row:1;grid-column:-2}
 .compare-grid>.timeline,.compare-grid>.scale{grid-column:1/-1;grid-row:2}
 .compare-grid.axis{min-height:32px;gap:0}
 .compare-grid.axis>:not(.scale){display:none}
 .schedules-view>.weekdays{width:100%}
 .comparison .legend{justify-content:start;padding-inline:0}
 .comparison .track{height:27px}
 .schedules-view.live .timeline::after{height:33px}
}
@media(max-width:550px){ha-card.comparison{padding:10px 12px}}
/* Profile palette, room tiles and groups of equal setpoints */
main:has(>.profiles-view){padding:clamp(7px,2.2vw,16px)}
.profiles-view{padding:0;container-name:profiles}
.profile-filters,.profile-cards,.group-list{display:grid;gap:12px}
.profile-filters{grid-template-columns:repeat(auto-fit,minmax(min(126px,100%),1fr));gap:8px;margin:6px 0 14px}
.profile-filters button,.profile-values button,.group-level,.profile-adjust{
 display:flex;align-items:center;justify-content:center;gap:6px;min-height:44px;padding:5px;border-radius:12px;
 background:color-mix(in srgb,var(--accent) 11%,var(--card-background-color));
 color:color-mix(in srgb,var(--accent) 57%,var(--primary-text-color));--mdc-icon-size:18px}
.profile-filters button{background:var(--card-background-color);box-shadow:inset 0 0 0 1px color-mix(in srgb,var(--primary-text-color) 7%,transparent);
 font-size:14px;overflow-wrap:anywhere;text-align:center}
.profile-filters ha-icon,.profile-values ha-icon{flex:none}
.profile-filters button span,.profile-values.named button span,.profile-room .room-name>span:not(.room-symbol){
 display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;overflow:hidden}
.profile-filters button:first-child{color:var(--primary-color)}
.profile-filters [aria-pressed=true]{background:color-mix(in srgb,var(--accent) 13%,var(--card-background-color));box-shadow:inset 0 0 0 1.5px var(--accent);font-weight:600}
.profile-cards{grid-template-columns:repeat(2,minmax(0,1fr))}
.profile-cards>ha-card{padding:12px;gap:6px}
.profile-room{container:profile-room / inline-size}
.profile-cards .room-name{display:flex;align-items:center;min-height:44px;gap:9px;font-size:var(--signature-name-font-size,15px);font-weight:600;
 overflow-wrap:anywhere;--mdc-icon-size:18px}
.profile-cards .room-name>ha-icon{margin-inline-start:auto;flex:none;color:var(--secondary-text-color)}
.profile-cards .room-symbol{width:32px;height:32px;--mdc-icon-size:18px}
.profile-values{display:flex;flex-wrap:wrap;gap:6px;margin-top:auto}
.profile-values button{flex:1 0 calc(20% - 5px);font-size:16px;--mdc-icon-size:16px;gap:4px;padding:3px 1px}
.profile-values.named button{flex-basis:100px;flex-direction:column;gap:2px;overflow-wrap:anywhere;text-align:center}
.profile-values.named button strong{margin-top:auto}
.profile-values button span{font-size:12px}
.group-level{padding:10px 14px;gap:10px;font-size:14px}
.group-level .room-symbol{background:var(--card-background-color);width:38px;height:38px;border-radius:var(--climate-icon-radius)}
.group-level strong{font-size:26px}
.group-level>ha-icon{margin-inline-start:auto}
.profile-group.large,.profile-group:last-child:nth-child(odd of .profile-group:not(.large)){grid-column:1/-1}
.group-list{gap:0 20px}
.group-list .room-name{padding:9px 4px;font-weight:400;border-radius:0}
.group-list .room-name:not(:first-child){border-top:1px solid var(--divider-color)}
@container profiles (min-width:500px){
 .profile-group.large .group-list{grid-template-columns:repeat(2,minmax(0,1fr))}
 .profile-group.large .room-name:nth-child(2){border-top:0}
}
@media (hover:hover){
 .profile-filters button:hover,.profile-values button:hover,.group-level:hover{background:color-mix(in srgb,var(--accent) 18%,var(--card-background-color))}
 .profile-cards .room-name:hover{color:var(--primary-color)}
}
@container profiles (max-width:825px){
 .profile-filters{grid-template-columns:repeat(auto-fit,minmax(80px,1fr));gap:5px}
 .profile-filters button{flex-direction:column;font-size:13px;gap:3px}
 .group-level{padding:10px;gap:7px}
 .group-level>span:last-child{display:none}
}
@container profiles (max-width:650px){
 .profile-cards{gap:8px}
 .profile-cards>ha-card{padding:3px 8px 7px;gap:1px}
 .profile-cards>.profile-group{padding-top:7px}
 .profile-cards .room-name{font-size:var(--signature-name-font-size,14px);gap:6px}
 .profile-cards .room-symbol{width:29px;height:29px;--mdc-icon-size:17px}
 .profile-filters{grid-template-columns:repeat(auto-fit,minmax(62px,1fr));margin:1px 0 9px}
 .profile-filters.long{grid-template-columns:repeat(auto-fit,minmax(95px,1fr))}
 .profile-filters button{font-size:12px;padding:6px 1px}
 .group-level strong{font-size:22px}
}
@container profiles (max-width:499px){
 .profile-group{grid-column:1/-1}
 .group-level{font-size:13px}
 .profile-filters:not(.long){display:flex;flex-wrap:wrap;gap:4px}
 .profile-filters:not(.long) button{flex:1 0 auto;min-width:40px;max-width:100%;padding-inline:3px}
}
@container profiles (max-width:355px){
 .profile-filters:not(.long) button{font-size:11px;padding-inline:1px}
 .profile-cards{gap:6px}
 .profile-cards>ha-card{padding-inline:5px}
 .profile-cards .room-name{font-size:var(--signature-name-font-size,13px)}
}
@container profile-room (max-width:352px){
 .profile-values button{font-size:14px;gap:2px;--mdc-icon-size:15px}
}
@container profile-room (max-width:294px){
 .profile-values{gap:4px}
 .profile-values button{flex-basis:calc(33.333% - 3px);flex-direction:column;gap:1px;border-radius:10px}
 .profile-values:not(.named):has(>button:nth-child(4):last-child) button{flex-basis:calc(50% - 2px)}
 .profile-values:not(.named) button:nth-child(4):nth-last-child(2),.profile-values:not(.named) button:nth-child(5):last-child{flex-direction:row;gap:4px}
 .profile-room .room-name>ha-icon{display:none}
}
@container profile-room (max-width:205px){
 .profile-values.named button{flex-basis:calc(50% - 2px)}
}
.setpoint-summary,.setpoint-rooms label{display:flex;align-items:center;gap:10px;justify-content:space-between}
.setpoint-summary>.muted{flex:none}
.profile-adjust{padding:10px;justify-content:space-between;border-radius:18px;--ha-icon-button-size:44px}
.profile-adjust strong{font-size:30px}
.profile-adjust ha-icon-button{background:var(--card-background-color);color:inherit;--ha-icon-button-border-radius:var(--climate-icon-radius)}
.setpoint-rooms label{cursor:pointer;min-height:50px;padding:8px 0}
.setpoint-rooms label+label{border-top:1px solid var(--divider-color)}
.setpoint-rooms input{flex:none;width:19px;height:19px;accent-color:var(--primary-color);cursor:pointer;margin:0}
.setpoint-rooms strong{margin-inline-start:auto;flex:none;color:var(--secondary-text-color);font-variant-numeric:tabular-nums;font-weight:500;font-size:13px}
.setpoint-rooms .updated strong{color:var(--primary-text-color)}
/* Room settings */
.sheet-top,.sheet-title{display:flex;align-items:center;gap:10px}
.sheet-top{padding:10px 12px 10px 18px;gap:6px;flex-flow:row wrap;--ha-icon-button-size:44px}
/* Keep the room selector and back button together. The plan or date can
   move to its own line before it squeezes the name into partial words. */
.room-heading{display:flex;align-items:center;gap:inherit;flex:1 1 max-content}
.room-settings .room-heading{flex-basis:min-content}
.sheet-actions{display:flex;align-items:center;margin-inline-start:auto;max-width:100%}
.sheet-top ha-icon-button,.sheet-actions>ha-dropdown:last-child{flex:none}
.sheet-top .room-symbol{border-radius:var(--climate-icon-radius);width:34px;height:34px;--mdc-icon-size:20px}
.sheet-picker{flex:1 1 auto}
.sheet-picker ha-dropdown{display:block;width:fit-content;max-width:100%}
.sheet-picker ha-button{display:block;--mdc-icon-size:18px}
.sheet-picker ha-button::part(base){font-size:19px;color:var(--primary-text-color)}
.sheet-picker ha-button::part(label){text-align:left;line-height:1.25;overflow-wrap:break-word}
@media(max-width:550px){
 .sheet-picker ha-button::part(base){font-size:17px}
 .sheet-top .room-symbol{width:26px;height:26px;--mdc-icon-size:17px}
}
.sheet-picker small{display:flex;align-items:center;gap:6px;padding-inline-start:12px}
.sheet-picker small::before{content:"";width:7px;height:7px;border-radius:50%;background:var(--success-color)}
.sheet-picker small.paused::before{background:var(--primary-color)}
.sheet{gap:14px;grid-template-columns:minmax(0,1.9fr) minmax(316px,1fr)}
.sheet .profiles{grid-column:1/-1;container-type:inline-size}
.room-settings{padding:0 4px;box-shadow:none;background:transparent;border:0}
.room-settings .sheet-picker{display:flex;align-items:center;justify-content:space-between;gap:2px}
.sheet-side{display:grid;gap:inherit}
.sheet-side .sheet-title{min-height:50px}
.room-rules .common-link{border-top:1px solid var(--divider-color)}
@media(max-width:850px){.sheet{grid-template-columns:1fr}}
@media(max-width:600px){
 .room-settings .sheet-picker{display:block}
 main:has(>.room-settings){padding:6px 10px 12px}
 main>.room-settings{margin-bottom:8px}
}
.sheet ha-card{gap:0;padding:0;overflow:hidden;--ha-row-item-gap:10px;--ha-row-item-padding-inline:16px;--ha-row-item-padding-block:10px}
.sheet ha-list-item-button+ha-list-item-button{border-top:1px solid var(--divider-color)}
.sheet ha-list-item-button::part(headline){font-weight:500;overflow-wrap:anywhere}
.sheet ha-list-item-button::part(supporting-text){overflow-wrap:anywhere}
.sheet ha-icon[slot=end]{color:var(--secondary-text-color);--mdc-icon-size:18px}
.sheet .room-symbol{width:34px;height:34px;--mdc-icon-size:19px}
.sheet-title{padding:4px 8px 0 16px;justify-content:space-between}
.sheet-title h2{font-size:18px}
.sheet-title ha-icon-button,.common-rules>.row>ha-icon-button{--ha-icon-button-size:44px;color:var(--primary-color)}
.sheet .muted{margin:6px 16px 12px}
.profile-tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(126px,100%),1fr));gap:10px;padding:6px 16px 16px}
.profile-tiles .profile{display:block;align-self:stretch}
.profile-tiles .profile::part(base){border-radius:14px;padding:12px 10px;width:100%;height:100%;align-items:flex-start;justify-content:flex-start;background:color-mix(in srgb,var(--accent) 13%,transparent);color:color-mix(in srgb,var(--accent) 54%,var(--primary-text-color));gap:5px}
@media(hover:hover){.profile-tiles .profile:hover::part(base){background:color-mix(in srgb,var(--accent) 22%,transparent)}}
.profile-tiles .profile::part(label){display:grid;align-self:stretch;flex:1;text-align:start;font-size:13px;overflow:visible}
.profile-tiles .profile .room-symbol{width:17px;height:17px;--mdc-icon-size:16px;background:none;color:inherit}
.profile-content{display:grid;grid-template-rows:1fr auto;gap:5px}
.profile .setpoint-value{white-space:nowrap;font-size:21px;font-weight:600;line-height:1.2;font-variant-numeric:tabular-nums}
@container(max-width:680px){
 .profile-tiles{grid-template-columns:repeat(auto-fit,minmax(58px,1fr));gap:4px;padding:3px 10px 12px}
 .profile-tiles.long{grid-template-columns:repeat(auto-fit,minmax(102px,1fr))}
 .profile-tiles .profile::part(base){flex-direction:column;align-items:center;gap:2px;padding:8px 2px}
 .profile-tiles .profile::part(label){text-align:center;font-size:12px;max-width:100%}
 .profile-title{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
 .profile .setpoint-value{font-size:14px;letter-spacing:-.3px}
}
.profile-margin{display:block;font-size:12px;font-weight:500;white-space:nowrap;letter-spacing:normal}
.tolerance .muted{margin:5px 0 0;font-size:13px}
.stepper{display:flex;align-items:center;justify-content:space-between;gap:8px;font-weight:500}
.stepper ha-control-number-buttons{width:148px;height:44px;flex:none;font-size:16px;--control-number-buttons-background-color:var(--primary-color);--control-number-buttons-background-opacity:.09;--control-number-buttons-border-radius:var(--climate-icon-radius)}
.priority{display:inline-flex;align-items:center;gap:5px;padding:5px 8px;border-radius:10px;background:var(--secondary-background-color);color:var(--secondary-text-color);font-weight:500;--mdc-icon-size:17px}
.rule-handle{position:relative;z-index:1;pointer-events:auto;cursor:grab;min-height:40px;touch-action:none;user-select:none;-webkit-user-select:none;--mdc-icon-size:20px}
.rule-handle:active{cursor:grabbing}
.rule-list ha-list-item-button::part(headline),.rule-list ha-list-item-button::part(supporting-text){overflow-wrap:anywhere}
.rule-list .inactive::part(headline),.rule-list .inactive .priority{color:var(--secondary-text-color)}
.rule-list .inactive::part(supporting-text),.rule-list .inactive .room-symbol{opacity:.78}
.rule-switch{position:relative;z-index:1;pointer-events:auto;flex:none;margin-inline-end:6px}
.rule-switch::part(base){min-height:44px;min-width:44px;align-items:center;justify-content:center}
@media(max-width:480px){
 .rule-list{--ha-row-item-padding-inline:8px;--ha-row-item-gap:7px}
 .rule-list .priority{padding-inline:5px;gap:3px}
 .rule-switch{margin-inline-end:0}
}
.detail{max-width:720px;margin:14px auto;gap:14px}
.detail>.row{align-items:flex-start}
.detail>.row>ha-selector:first-child{flex-basis:190px}
.detail>.row>ha-selector:nth-child(2),.detail>.row>ha-input:nth-child(2){flex:1 1 98px}
.detail .conditions{display:grid;gap:10px}
.schedule-fields:empty{display:none}
.schedule-fields{display:grid;gap:8px;padding:12px;background:var(--secondary-background-color);border-radius:12px}
.schedule-fields .row{justify-content:flex-end}
.drawer .detail:has(.rule-settings){gap:8px}
.detail:has(.rule-settings)>ha-input,.rule-settings ha-input{--ha-input-padding-bottom:0px}
.drawer .conditions{gap:2px}
.rule-settings details,.rule-duration{border-top:1px solid var(--divider-color)}
.rule-settings summary,.rule-duration{display:flex;align-items:center;gap:12px;padding:10px 0;min-height:60px;font-weight:500}
.rule-settings summary{cursor:pointer;list-style:none}
.rule-settings summary::-webkit-details-marker{display:none}
.rule-settings .room-symbol{width:36px;height:36px;--mdc-icon-size:20px}
.rule-settings summary small,.rule-duration small{display:block;font-weight:400}
.rule-settings summary>ha-icon{color:var(--secondary-text-color);flex:none;--mdc-icon-size:20px}
.rule-settings details[open] summary>ha-icon{transform:rotate(180deg)}
.rule-settings details[open] summary small{display:none}
.rule-settings .fields{display:grid;gap:10px;padding-bottom:12px}
.rule-settings .fields .row{align-items:flex-start}
.rule-duration ha-input{width:min(36%,120px);font-weight:400}
.rule-choices{display:grid;gap:8px}
.rule-option{display:flex;align-items:center;gap:12px;padding:12px;border:1px solid var(--divider-color);border-radius:var(--ha-border-radius-lg,12px);cursor:pointer;font-weight:500;line-height:1.4}
.rule-option input{flex:none;accent-color:var(--primary-color);width:19px;height:19px;margin:0}
.rule-option small{display:block;font-weight:400;margin-top:2px}
.rule-option:has(:checked){border-color:var(--primary-color);background:color-mix(in srgb,var(--primary-color) 7%,transparent)}
.rule-option:has(:focus-visible){outline:2px solid var(--primary-color);outline-offset:2px}
.rule-settings .exceptions{border-top:1px solid var(--divider-color);padding-top:4px}
.exceptions .row{gap:4px}
.rule-settings .exceptions .row{align-items:center}
.exceptions ha-button::part(base){padding-inline:7px}
.exceptions ha-list-item-button{--ha-row-item-padding-inline:0;--ha-row-item-padding-block:7px;min-height:48px}
.exceptions .missing{color:var(--warning-color,#ed9d00)}
.exception-fields{display:grid;gap:14px;min-width:min(310px,64vw);overflow-wrap:anywhere}
.exception-fields .stepper{flex-wrap:wrap}

@media(max-width:550px){
 .sheet-top{padding:9px 6px 9px 12px;gap:2px}
 .sheet-top.room-settings{padding:0 2px}
 .sheet{gap:10px}
 .sheet ha-card{--ha-row-item-padding-inline:14px;--ha-row-item-gap:8px;--ha-row-item-padding-block:10px}
 .sheet-title{padding:1px 5px 0 12px}
 .sheet .room-symbol{width:30px;height:30px}
 .sheet .sheet-side ha-card{--ha-row-item-padding-block:8px}
 .sheet .sheet-side .sheet-title{min-height:42px}
}
.spacer{flex:1}
/* Let content scroll behind the native FAB, with clearance only after the last field. */
.page.with-action main{padding-bottom:88px}
@media(max-width:375px){
 .yaml-import ha-button::part(base){padding-inline:7px;gap:4px}
 .yaml-import ha-button::part(label){overflow-wrap:normal}
 .yaml-import ha-button[slot=secondaryAction]{min-width:94px}
 .yaml-import ha-button[slot=secondaryAction]::part(label){white-space:nowrap}
}
.track{display:flex;overflow:hidden;border-radius:6px;height:20px;background:var(--free);flex:1;position:relative}
.track>span{position:absolute;height:100%;border-radius:6px;display:flex;align-items:center;justify-content:center;container-type:inline-size;overflow:hidden;background:color-mix(in srgb,var(--accent) 15%,var(--card-background-color));color:color-mix(in srgb,var(--accent) 56%,var(--primary-text-color))}
.track>span+span{border-left:2px solid var(--card-background-color)}
/* Reserve the temperature first. A name that will not fit wraps out of view. */
.track b{display:flex;flex-flow:row-reverse wrap;justify-content:center;align-content:start;height:18px;line-height:18px;overflow:clip;white-space:nowrap;padding-inline:3px;font-weight:500;font-size:13px}
.track b>span{order:1;flex:none;display:flex;align-items:center;gap:3px;--mdc-icon-size:15px}
@container(max-width:125px){.track b ha-icon{display:none}}
@container(max-width:50px){.track b{display:none}}
/* Weekly schedule */
.planner{container-type:inline-size}
.plan-menu,.plan-menu ha-button{display:block}
.plan-menu ha-button::part(base){height:auto;min-height:44px;text-align:left}
.plan-menu ha-button::part(label){line-height:1.3}
.schedule-top .plan-menu ha-button{--mdc-icon-size:18px}
.plan-conditions{display:block;width:fit-content}
.schedule .schedule-top{min-height:54px;gap:4px;--mdc-icon-size:18px;justify-content:start}
.schedule-top>ha-dropdown:not(.plan-menu){flex:none}
.schedule-top h2{flex:none}
.day-slots .slot-temp{font-size:16px;white-space:nowrap;font-weight:500;align-self:center}
.day-slots ha-list-item-button{--ha-row-item-padding-block:10px;--ha-row-item-padding-inline:6px}
.day-slots .room-symbol{width:34px;height:34px;--mdc-icon-size:19px}
.track,.free{--free:repeating-linear-gradient(130deg,color-mix(in srgb,var(--room-color) 15%,var(--card-background-color)) 0 4px,color-mix(in srgb,var(--room-color) 37%,var(--card-background-color)) 4px 6px)}
.planner .track,.slot-preview .track{height:31px;background:none}
.day-slots .free{background:var(--free)}
.day-slots .free-slot::part(supporting-text){font-style:italic}
.scale{display:flex;justify-content:space-between;font-size:12px;color:var(--secondary-text-color);font-variant-numeric:tabular-nums}
.scale span{width:0;display:grid;justify-content:center;white-space:nowrap}
.scale span:first-child{justify-content:start}.scale span:last-of-type{justify-content:end}
.week{--day-width:78px;padding:8px 9px 12px}
.week .scale{margin:0 32px 4px calc(7px + var(--day-width))}
.week ha-button{display:block;width:100%;--mdc-icon-size:18px}
.week ha-button::part(base){width:100%;padding:5px 7px;border-radius:10px;gap:0}
.week ha-button::part(label){flex:1}
.week ha-button [slot=end]{margin-left:7px;color:var(--secondary-text-color)}
.day-label{display:block;width:var(--day-width);padding-right:6px;text-align:left;font-size:13px;white-space:normal;line-height:1.35}
.week .selected .day-label{font-weight:600;color:var(--primary-color)}
.week-toggle{position:absolute;top:7px;right:10px;--mdc-icon-size:17px}
.week-toggle .short{display:none}
.schedule-top{padding-right:202px}
.schedule-top .plan-menu ha-button::part(label){overflow-wrap:break-word}
.slot-preview .scale{margin-top:4px}
@container(max-width:510px){
 .schedule .schedule-top{padding-right:108px;min-height:48px}
 .schedule-top .plan-menu ha-button::part(base){padding-inline:6px;gap:4px}
 .schedule-top .plan-menu ha-button::part(start),.week-toggle .full{display:none}
 .week-toggle .short{display:inline}
 .week-toggle{top:3px;right:5px}
 .week-toggle::part(base){padding:4px 8px;gap:4px;font-size:13px}
 .week{--day-width:57px;padding:4px 5px 8px}
 .week .day-label{font-size:12px}
 .week .track b{font-size:12px}
}
@container(max-width:350px){
 .schedule .schedule-top{padding-right:52px}
 .week-toggle .short{display:none}
 .week-toggle::part(base){width:44px;gap:0}
 .schedule-top .plan-menu ha-button::part(base){padding-inline:3px}
}
.weekdays{display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:2px}
.weekdays ha-button{min-width:0;--mdc-icon-size:16px}
.weekdays ha-button::part(base){width:100%;padding:6px 3px;border-radius:9px;font-size:13px;flex-direction:column;gap:3px}
.week ha-button,.weekdays ha-button{color:var(--primary-text-color)}
.weekdays ha-button.selected::part(base){color:var(--primary-color);font-weight:600;background:var(--climate-soft)}
.legend{display:flex;gap:7px 13px;flex-wrap:wrap;margin:12px 8px 2px}
.legend small{overflow-wrap:anywhere;display:flex;align-items:center;gap:5px}
.legend span{width:11px;height:11px;flex:none;border-radius:3px}
.slot-preview .changes{display:grid;gap:4px;margin-top:8px;font-variant-numeric:tabular-nums}
.slot-preview .changes:empty{display:none}
.copy-week{display:grid;gap:12px}
.times{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
@media(max-width:375px){.room-settings .sheet-picker ha-button::part(base){padding-inline:7px;gap:4px}}
${drawerStyle}
[hidden]{display:none!important}
@media(max-width:550px){main{padding:10px 10px 12px}ha-card{padding:14px}article{padding:12px 14px}.row{gap:8px}}
`;

// Keep the scroll range while HA fields and lazy views are being rebuilt.
// Removing the spacer lets the browser clamp a shorter result without a late scroll.
const redraws = new WeakMap();
function redraw(scroller, draw, top = scroller.scrollTop) {
  redraws.delete(scroller);
  scroller.classList.toggle("keep-scroll", top > 0);
  scroller.style.setProperty("--scroll-offset", top > 0 ? top + "px" : "");
  if (scroller.scrollTop !== top) scroller.scrollTop = top;
  if (top <= 0) return draw();
  redraws.set(scroller, draw);
  let ready;
  try {
    ready = draw();
  } finally {
    Promise.resolve(ready).finally(() => requestAnimationFrame(() => {
      if (redraws.get(scroller) !== draw) return;
      redraws.delete(scroller);
      scroller.classList.remove("keep-scroll");
      scroller.style.removeProperty("--scroll-offset");
    }));
  }
}

// Leaving Climate Manager can destroy its element. Remember only the last
// view on this HA connection, never the panel, data or draft edits.
const lastViews = new WeakMap();
class ClimateManagerPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.tab = 0;
    this.focusRoom = false;
    this.index = 0;
    this.day = null;
    this.plan = 0;
    this.status = {};
    this.errors = new Set();
    this.jsonEditors = new WeakSet();
    this.readings = new Map();
    this.adjustments = new Map();
    this.adjustmentErrors = new Map();
    this.dirtyTabs = new Map();
    this.editCount = 0;
  }
  get dirty() {
    return this.dirtyTabs.size > 0;
  }
  set hass(value) {
    this.toggleAttribute("dark", !!value.themes?.darkMode);
    // Neither ambient readings nor heating activity require a new decision.
    const registryChanged = value.entities !== this.ha?.entities;
    if (registryChanged) this.sensorsByDevice = null;
    const previous = this.ha;
    this.ha = value;
    for (const update of this.readings.values()) update(registryChanged ? null : previous);
    if (this.narrow) this.prepareSheet();
    for (const input of this.shadowRoot.querySelectorAll(
      "ha-form, ha-selector, ha-code-editor, hass-tabs-subpage",
    )) {
      input.hass = input.selector?.condition ? editorHass(value) : value;
    }
    if (this.isConnected && !this.session) this.connect();
  }
  set narrow(value) {
    const changed = Boolean(value) !== Boolean(this._narrow);
    this._narrow = value;
    this.toggleAttribute("narrow", value);
    if (changed && this.nav) this.nav.tabs = this.visibleTabs;
    if (changed && this.drawer) this.drawer.place();
    if (changed) this.inspectionDrawer?.place();
    if (changed && this.isConnected && (this.overviewRoom ||
        (this.tab === 1 && this.config && this.focusRoom && !this.detail))) this.render();
    if (changed && value && this.ha) this.prepareSheet();
    for (const control of this.shadowRoot.querySelectorAll(
      "ha-form, ha-selector",
    )) {
      control.narrow = value;
    }
  }
  get narrow() {
    return this._narrow;
  }
  prepareSheet() {
    if (!this.ha.user?.is_admin) return;
    this.sheetReady ??= loadSheet(this.ha).then(() => {
      this.drawer?.place();
      this.inspectionDrawer?.place();
    });
  }
  connectedCallback() {
    this.pageObserver?.observe(this.page);
    if (this.ha && !this.session) this.connect();
  }
  disconnectedCallback() {
    if (this.page) {
      lastViews.set(this.ha.connection, {
        tab: this.tab, room: this.displayedRoom, top: this.pageTop, list: this.listScroll,
        analysis: this.analysisView, date: this.historyDate, hours: this.historyHours,
        schedules: this.showSchedules,
      });
    }
    this.pageObserver?.disconnect();
    this.restoreScroll = true;
    this.analysis?.abort();
    this.removeRoomPanel();
    this.closeDay();
    this.stopClock();
    for (const id of this.adjustments.keys()) this.clearAdjustment(id);
    this.session = null;
    this.unsubscribe?.();
    this.unsubscribe = null;
  }
  call(command, args = {}) {
    return this.ha.callWS({ type: "climate_manager/" + command, ...args });
  }
  connectionNotice(title, ...items) {
    this.shadowRoot.replaceChildren(
      el("style", "", style),
      el("main", "connection", card(title, ...items)),
    );
  }
  waitForConnection() {
    // The next connected hass update retries our initial read. HA already
    // restores established subscriptions, so leave those sessions alone.
    this.session = null;
    if (!this.shadowRoot.firstChild) this.connectionNotice("Reconnexion en cours…");
  }
  async connect() {
    if (!this.ha.connection.connected) return this.waitForConnection();
    const token = (this.session = {});
    try {
      const initial = !this.dirty && !this.detail ? await this.call("get") : null;
      if (this.session !== token) return;
      if (initial) this.load(initial);
      this.render();
      this.setBusy(token, false);
      const stop = await this.ha.connection.subscribeMessage(
        (update) => this.receive(token, update),
        { type: "climate_manager/subscribe" },
      );
      if (this.session !== token) stop();
      else this.unsubscribe = stop;
    } catch (e) {
      if (this.session !== token) return;
      this.analysis?.abort();
      if (!this.ha.connection.connected) return this.waitForConnection();
      this.connectionNotice(
        "Connexion indisponible",
        note(e.message || e.error?.message || "Impossible de charger Climate Manager."),
        button("Réessayer", () => this.connect(), "mdi:reload"),
      );
    }
  }
  receive(token, update) {
    if (this.session !== token || update.revision < this.revision) return;
    if (token.busy) {
      if (!token.pending || update.revision >= token.pending.revision) token.pending = update;
      return;
    }
    if (update.rooms) {
      // The chart has its own live streams. Keep its selection across ordinary
      // thermostat updates, but rebuild it if the visible entities change.
      const keepChart = !this.admin && this.tab === 2 && update.revision === this.revision &&
        update.rooms.length === this.config.rooms.length && update.rooms.every((room, i) =>
          ["id", "climate", "temperature_sensor", "ambient_sensor", "humidity_sensor", "decision_sensor", "outdoor_temperature_sensor", "solar_irradiance_sensor"]
            .every((key) => room[key] === this.config.rooms[i][key]));
      this.load(update);
      if (!keepChart) this.render();
      return;
    }
    if (!this.admin) return this.reload();
    if (this.revision !== update.revision) {
      if (this.conflict) return;
      if (!this.dirty && !this.detail && !this.shadowRoot.querySelector("ha-dialog"))
        return this.reload();
      return this.showConflict();
    }
    const plansChanged = this.tab === 1 && this.showSchedules && !this.focusRoom &&
      this.config.rooms.some((r) => this.status[r.id]?.plan !== update.status[r.id]?.plan);
    this.status = update.status;
    this.startupUntil = update.startup_until;
    this.updateHeading?.();
    if (!this.detail && (this.tab === 0 || (!this.dirty && plansChanged))) this.render();
  }
  showConflict() {
    this.conflict = true;
    this.message("Configuration modifiée ailleurs. Rechargez la dernière version.");
  }
  load(data) {
    if (data.version !== 9)
      throw new Error("Version de Climate Manager incompatible. Actualisez le panneau.");
    // Only an administrator receives an editable configuration from the server.
    const admin = !!data.config;
    if (this.admin !== admin) this.shadowRoot.replaceChildren();
    this.admin = admin;
    if (!this.canVisit(this.tab)) {
      this.tab = 0;
      this.initialRoom = null;
      this.focusRoom = false;
    }
    // A concurrent save may reorder or delete rooms. Never silently switch
    // the editor to the thermostat that happens to inherit this index.
    const id = this.initialRoom || (this.focusRoom && this.config?.rooms[this.index]?.id);
    this.saved = data.config ?? { rooms: data.rooms };
    if (id) {
      const index = this.saved.rooms.findIndex((r) => r.id === id);
      this.focusRoom = index >= 0;
      this.index = Math.max(0, index);
      this.initialRoom = null;
    }
    this.detail = null;
    if (this.conflict) this.notice.replaceChildren();
    this.conflict = false;
    if (this.revision !== data.revision) this.adjustmentErrors.clear();
    this.revision = data.revision;
    this.analysisInfo = data.analysis;
    this.config = admin ? structuredClone(this.saved) : this.saved;
    this.status = data.status;
    this.startupUntil = data.startup_until;
    this.dirtyTabs.clear();
    this.errors.clear();
  }
  message(text) {
    this.notice.replaceChildren(this.conflict
      ? el("div", "notice-action", el("span", "", text),
          button("Recharger", () => this.reload(), "mdi:reload"))
      : text);
    this.notice.hidden = false;
    this.notice.scrollIntoView({ block: "nearest" });
  }
  changed(detail = this.detail) {
    if (detail) {
      if (detail !== this.detail) return;
      if (!this.detail.apply) return;
      this.editCount++;
      detail.modified = true;
      return;
    }
    this.editCount++;
    this.dirtyTabs.set(this.tab, this.focusRoom ? this.config.rooms[this.index]?.id : null);
    this.updateSave();
    this.remindSave();
  }
  edit(fn) {
    if (!this.valid()) return false;
    fn();
    this.changed();
    this.render();
  }
  get busy() {
    return !!this.session?.busy;
  }
  setBusy(token, busy) {
    token.busy = busy;
    this.nav.inert = this.main.inert = this.save.inert = busy;
  }
  async request(fn, afterLoad) {
    const token = this.session;
    if (!token || token.busy) return;
    const { detail, editCount } = this;
    this.setBusy(token, true);
    try {
      let data = await fn(token);
      if (this.session !== token || !data || data.revision < this.revision) return;
      // A revision identifies settings, not live readings. If the two disagree,
      // read once more rather than replaying a possibly older service echo.
      const pending = token.pending;
      let refreshFailed = false;
      if (pending?.revision <= data.revision) token.pending = null;
      if (pending?.revision === data.revision &&
          (pending.startup_until !== data.startup_until ||
           JSON.stringify(pending.status) !== JSON.stringify(data.status))) {
        try {
          const latest = await this.call("get");
          if (latest.revision >= data.revision) data = latest;
        } catch {
          // A failed refresh must not discard an already confirmed write.
          refreshFailed = true;
        }
        if (this.session !== token) return;
      }
      if (detail !== this.detail || editCount !== this.editCount) {
        if (data.revision !== this.revision) this.showConflict();
        return;
      }
      this.load(data);
      afterLoad?.();
      this.render();
      if (refreshFailed) this.message("Impossible d’actualiser les relevés. Les valeurs affichées peuvent être anciennes.");
    } catch (e) {
      if (this.session !== token) return;
      const message = e.message || e.error?.message || "Échec de la demande.";
      if (message.includes("Configuration modifiée")) this.showConflict();
      else this.message(message);
    } finally {
      if (this.session === token) {
        this.setBusy(token, false);
        const pending = token.pending;
        token.pending = null;
        if (pending) await this.receive(token, pending);
      }
    }
  }
  reload() {
    const reload = () => this.request(() => this.call("get"));
    if (this.dirty || this.detail)
      this.dialog(
        "Abandonner les modifications ?",
        "Les modifications non enregistrées de toutes les pièces et de tous les onglets seront perdues.",
        ["Abandonner", deleteIcon],
        reload,
      );
    else return reload();
  }
  commit() {
    if (this.detail || !this.dirtyTabs.has(this.tab) || !this.valid()) return;
    if (this.conflict) return this.notice.scrollIntoView({ block: "nearest" });
    return this.request(() => this.call("save", { revision: this.revision, config: this.config }));
  }
  canVisit(tab) {
    return this.admin || tab === 0 || tab === 2;
  }
  get visibleTabs() {
    return (this.narrow ? narrowTabs : tabs).filter((_, i) => this.canVisit(i));
  }
  // HA routes the native tab links. Room URLs also let Back return to the comparison.
  set route(route) {
    const raw = (route.prefix + route.path).split(/[?#]/)[0].replace(/\/$/, "");
    // Deep links from the former Plannings tab still open the same room.
    const path = raw.replace(/^\/climate-manager\/schedules(?=\/|$)/, tabs[1].path);
    const legacy = path !== raw;
    const tab = tabs.findIndex((t) => t.path === path || path.startsWith(t.path + "/"));
    const id = tab > 0 && tab < 3 ? path.slice(tabs[tab].path.length + 1) : "";
    if (!this.config) {
      this.tab = Math.max(tab, 0);
      this.initialRoom = id;
      this.showSchedules = true;
      return;
    }
    if (this.busy) return this.syncPath();
    const index = this.config.rooms.findIndex((r) => r.id === id);
    if (!legacy && this.tab === Math.max(tab, 0) && this.focusRoom === (index >= 0)
        && (index < 0 || this.index === index)) return;
    this.navigate(Math.max(tab, 0), index < 0 ? null : index, { legacy });
  }
  syncPath(push = false) {
    if (!this.isConnected || location.pathname.split("/")[1] !== "climate-manager") return;
    const room = this.focusRoom && this.config.rooms[this.index];
    const path = tabs[this.tab].path + (room ? "/" + room.id : "");
    if (location.pathname === path || (!this.tab && location.pathname === "/climate-manager")) return;
    if (push) history.pushState(null, "", path);
    else history.replaceState(history.state, "", path);
    window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: !push } }));
  }
  navigate(tab, index = null, { plan, day = this.day, legacy = false } = {}) {
    if (!this.canVisit(tab)) return this.syncPath();
    if (this.detail) {
      return this.leaveDrawer(() => this.navigate(tab, index, { plan, day, legacy }));
    }
    if (!this.valid()) return false;
    const push = index !== null && (!this.focusRoom || this.tab !== tab);
    this.focusRoom = index !== null;
    this.plan = plan ?? (index === this.index ? this.plan : 0);
    this.day = day;
    // Returning from a room keeps the comparison the user opened.
    if (legacy || (tab === 1 && this.tab !== 1)) this.showSchedules = true;
    this.tab = tab;
    this.index = index ?? 0;
    this.render(push);
  }
  backToList() {
    return iconButton("Toutes les pièces", "arrow-left", () => this.navigate(this.tab));
  }
  render(push = false) {
    this.analysis?.abort();
    this.stopClock();
    this.readings.clear();
    const rooms = this.config.rooms;
    if (!rooms.length) this.focusRoom = false;
    if (this.overviewRoom && (this.tab || !rooms.some((r) => r.id === this.overviewRoom))) this.overviewRoom = null;
    if (this.roomPanel && (this.roomPanel.id !== this.overviewRoom || this.roomPanel.narrow !== Boolean(this.narrow) ||
        !this.roomPanel.host.isConnected)) this.removeRoomPanel();
    if (!this.overviewRoom) this.closeDay();
    this.index = Math.min(this.index, Math.max(0, rooms.length - 1));
    const room = rooms[this.index];
    if (!this.main?.isConnected) this.layout();
    let top = this.restoreScroll || !this.page.clientHeight ? this.pageTop : this.page.scrollTop;
    const path = tabs[this.tab].path;
    const newTab = this.nav.route?.path !== path;
    if (newTab) this.nav.route = { prefix: "", path };
    this.syncPath(push);
    this.notice.hidden = !this.conflict;
    this.updateSave();
    if (this.detail) {
      this.drawer ??= mountDrawer(this, { el, iconButton });
      const body = this.drawer.body;
      body.oninput = (e) => { if (e.target.matches("ha-input")) this.changed(); };
      body.onchange = () => this.changed();
      redraw(body, () => body.replaceChildren(this.notice, ...this.detail.fields()));
      return;
    }
    this.drawer?.remove();
    this.drawer = null;
    this.updateHeading = null;
    const id = this.focusRoom ? room.id : null;
    const previous = lastViews.get(this.ha.connection);
    lastViews.delete(this.ha.connection);
    if (previous?.tab === this.tab && previous.room === id) {
      top = previous.top;
      this.restoreScroll = !this.page.clientHeight;
      this.listScroll = previous.list;
      this.analysisView = previous.analysis;
      this.historyDate = previous.date;
      this.historyHours = previous.hours;
      this.showSchedules = previous.schedules;
    } else if (newTab) {
      this.analysisView = {};
      this.listScroll = 0;
      top = 0;
    } else if (id !== this.displayedRoom) {
      this.analysisView = {};
      if (!this.displayedRoom) this.listScroll = top;
      top = id ? 0 : this.listScroll || 0;
    }
    this.displayedRoom = id;
    this.pageTop = top;
    redraw(this.page, () => this.renderPage(room), top);
  }
  renderPage(room) {
    this.main.replaceChildren(this.notice);
    if (this.dirtyTabs.has(this.tab)) {
      const resets = this.config.rooms.filter((r) => this.resetsLearning(r));
      if (resets.length) this.main.append(alertBox(
        resets.length === 1 && this.focusRoom && resets[0] === room
          ? resetWarning
          : "L’apprentissage repartira de zéro à l’enregistrement pour " + resets.map((r) => r.name).join(", ") + ".",
        "warning",
      ));
    }
    this.remindSave();
    return this.content(room);
  }
  remindSave() {
    if (this.detail || this.dirtyTabs.size < 2 || !this.dirtyTabs.has(this.tab) ||
        this.main.querySelector(".save-reminder")) return;
    const hint = note("Enregistrer applique ensemble les modifications de tous les onglets.");
    hint.classList.add("save-reminder");
    this.main.prepend(hint);
  }
  updateSave() {
    if (!this.admin) return;
    this.save.hidden = !this.dirtyTabs.has(this.tab);
    this.page.classList.toggle("with-action", this.dirtyTabs.has(this.tab));
    if (this.detail) this.save.remove();
    else if (this.save.parentNode !== this.nav) this.nav.append(this.save);
  }
  layout() {
    const nav = (this.nav = el("hass-tabs-subpage"));
    Object.assign(nav, {
      hass: this.ha,
      mainPage: this.admin,
      tabs: this.visibleTabs,
      route: { prefix: "", path: tabs[this.tab].path },
    });
    const title = el("span", "", "Climate Manager");
    title.slot = "header";
    this.notice = alertBox("");
    this.notice.hidden = true;
    this.notice.role = "alert";
    this.main = el("main");
    this.main.oninput = (e) => {
      if (e.target.matches("ha-input")) this.changed(null);
    };
    this.save = button("Enregistrer", () => this.commit(), "mdi:content-save-outline", "accent");
    this.save.slot = "fab";
    this.save.size = "l";
    this.page = el("div", "page ha-scrollbar", this.main);
    // HA can hide or detach the panel. By disconnectedCallback, scrollTop is
    // already zero, so remember the position while the page is visible.
    this.pageTop = 0;
    this.page.onscroll = () => {
      if (!this.restoreScroll && this.page.clientHeight) this.pageTop = Math.max(0, this.page.scrollTop);
    };
    this.pageObserver?.disconnect();
    this.pageObserver = new ResizeObserver(() => {
      if (!this.page.clientHeight) this.restoreScroll = true;
      else if (this.restoreScroll) {
        this.restoreScroll = false;
        this.page.scrollTop = this.pageTop;
      }
    });
    this.pageObserver.observe(this.page);
    nav.append(title, this.page);
    this.shadowRoot.replaceChildren(el("style", "", style), nav);
  }
  content(room) {
    if (this.tab === 3) {
      this.configuration();
      return;
    }
    if (!room) {
      this.draftNotice("Aucune pièce dans le brouillon.");
      if (!this.admin) {
        this.main.append(card("Aucune pièce disponible"));
        return;
      }
      this.main.append(
        card(
          "Configurer le chauffage",
          note("Ajoutez une pièce ou restaurez une configuration YAML de Climate Manager."),
          row(
            button("Ajouter une pièce", () => this.addRoom(), "mdi:plus", "accent"),
            button("Importer", () => this.navigate(3), "mdi:upload"),
          ),
        ),
      );
      return;
    }
    if (this.tab === 1 && !this.focusRoom)
      return this.showSchedules ? this.schedulesOverview() : this.profilesOverview();
    if (this.tab === 2) {
      if (this.dirty) this.main.append(note("Analyse de la dernière configuration enregistrée."));
      const current = this.saved.rooms.find((r) => r.id === room.id);
      if (this.focusRoom && !current) {
        this.main.append(
          card("Analyse", this.backToList(), note("Enregistrez cette pièce pour commencer son historique.")),
        );
        return;
      }
      const host = el("div", "inspection", note("Chargement de l’historique…"));
      this.main.append(host);
      const { signal } = (this.analysis = new AbortController());
      return import("./analysis.js")
        .then(({ showAnalysis }) => {
          if (!signal.aborted)
            return showAnalysis(this, this.focusRoom ? current : null, host, signal, {
              // A full redraw may already be waiting for this live update.
              refresh: (draw) => redraws.has(this.page) ? draw() : redraw(this.page, draw),
              heatingAction: ({ s, a }) => heatingAction(s, a?.hvac_action),
              el,
              icon,
              iconButton,
              dropdown,
              button,
              note,
              symbol,
              roomIcon,
              priority,
              temp,
              sensorTemperature,
              profile: (key) => profile(current, key),
              profileTheme, manualTheme,
              sources, confidence,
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
    this.roomEditor(room);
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
  stopClock() {
    clearTimeout(this.clockTimer);
    this.rulerObserver?.disconnect();
    this.rulerObserver = null;
  }
  startClock(today, update) {
    // Share one local clock. Only tick every second while a hold is visible.
    const waits = this.shadowRoot.querySelectorAll(".wait time");
    const tick = (now) => {
      if (!this.isConnected) return;
      if (now.date !== today.date) return this.admin ? this.render() : this.reload();
      this.style.setProperty("--now", now.minute / 14.4 + "%");
      update?.(now);
      let step = 60000;
      const stamp = Date.now();
      for (const time of waits) {
        const left = Math.ceil((Number(time.dataset.until) * 1000 - stamp) / 1000);
        time.parentElement.hidden = left <= 0;
        if (left <= 0) continue;
        step = 1000;
        const minutes = Math.floor(left / 60);
        const seconds = left % 60;
        if (time.closest(".reason") && minutes >= 60)
          time.textContent = Math.floor(minutes / 60) + " h " + String(minutes % 60).padStart(2, "0");
        else if (time.closest(".reason"))
          time.textContent = minutes + ":" + String(seconds).padStart(2, "0");
        else if (minutes >= 60)
          time.textContent = Math.floor(minutes / 60) + " h " + minutes % 60 + " min " + seconds + " s";
        else time.textContent = (minutes ? minutes + " min " : "") + seconds + " s";
      }
      this.clockTimer = setTimeout(
        () => tick(localTime(this.formatter, new Date())),
        step - (stamp % step),
      );
    };
    tick(today);
  }
  draftNotice(text) {
    if (!this.dirty) return;
    const [[tab, id]] = this.dirtyTabs;
    const index = this.config.rooms.findIndex((r) => r.id === id);
    this.main.append(alertBox(el("div", "notice-action",
      el("span", "", "Modifications en attente dans " + tabs[tab].name + ". " + text),
      tab === 1 && tab === this.tab && index < 0
        ? button("Annuler les modifications", () => this.reload(), "mdi:undo")
        : button("Reprendre", () => this.navigate(tab, index < 0 ? null : index), "mdi:arrow-right"),
    ), "info"));
  }
  overview() {
    if (this.startupUntil != null) {
      const banner = alertBox(
        this.startupUntil ? "Démarrage · Pilotage auto dans "
          : "Démarrage · En attente de Home Assistant",
        "info",
      );
      banner.classList.add("wait");
      banner.role = "status";
      if (this.startupUntil) banner.append(countdown(this.startupUntil));
      this.main.append(banner);
    }
    this.draftNotice("Commandes de l’accueil désactivées. Les consignes affichées viennent du pilotage en cours.");
    const today = this.today();
    const cards = grid(...this.config.rooms.map((r, i) => this.roomCard(r, i, today)));
    cards.classList.add("room-grid");
    this.main.append(cards);
    this.startClock(today, (now) => {
      if (this.dayView && this.dayView.minute !== now.minute) {
        this.dayView.minute = now.minute;
        this.dayView.paint();
      }
    });
  }
  closeDay() {
    this.dayView?.controller.abort();
    this.dayView = null;
  }
  decisionSensor(room) {
    if (!this.admin) return room.decision_sensor;
    return this.analysisInfo?.[room.id]?.sensor || Object.values(this.ha.states).find(
      (s) => s.attributes.room_id === room.id &&
        this.ha.entities?.[s.entity_id]?.platform === "climate_manager",
    )?.entity_id;
  }
  openDay(room, today) {
    const sensor = this.decisionSensor(room);
    const key = JSON.stringify([room.id, sensor, today.date, this.zone]);
    if (this.dayView?.key === key) return this.dayView;
    this.closeDay();
    const day = this.dayView = { key, controller: new AbortController(), spans: [] };
    const signal = day.controller.signal;
    if (sensor) import("./analysis.js").then(({ watchReportedDay }) => {
      if (!signal.aborted) watchReportedDay(this, signal, sensor, room.id, today.date, localTime, (spans) => {
        day.spans = spans;
        day.paint();
      });
    }).catch(() => { /* Keep gaps visible if history is unavailable. */ });
    return day;
  }
  measurementSensors(room, includeHumidity = true) {
    const device = this.ha.entities?.[room.climate]?.device_id;
    // Index the registry once. Device classes can arrive later with the states.
    if (device && !this.sensorsByDevice) {
      const byDevice = (this.sensorsByDevice = new Map());
      for (const [id, entry] of Object.entries(this.ha.entities)) {
        if (!entry.device_id || !id.startsWith("sensor.")) continue;
        if (!byDevice.has(entry.device_id)) byDevice.set(entry.device_id, []);
        byDevice.get(entry.device_id).push(id);
      }
    }
    const select = (kind) => {
      const chosen = room[kind + "_sensor"];
      if (chosen) return chosen;
      const matches = this.sensorsByDevice?.get(device)?.filter(
        (id) => this.ha.states[id]?.attributes.device_class === kind,
      );
      return matches?.length === 1 ? matches[0] : null;
    };
    const external = !!room.ambient_sensor || probes(room).length > 0;
    const info = this.analysisInfo?.[room.id];
    // Newly saved entities can reach the HA state stream after the save reply.
    const find = (key) => Object.values(this.ha.states).find(
      (s) => s.attributes[key] === room.id && this.ha.entities?.[s.entity_id]?.platform === "climate_manager",
    )?.entity_id;
    const temperature = external
      ? room.ambient_sensor || info?.ambient_sensor || (this.admin ? find("ambient_room") : room.temperature_sensor)
      : select("temperature");
    const fault = external && this.admin ? info?.measurement_fault || find("measurement_room") : null;
    return { temperature, fault, external, humidity: includeHumidity ? select("humidity") : null };
  }
  clearAdjustment(id) {
    clearTimeout(this.adjustments.get(id)?.timer);
    this.adjustments.delete(id);
  }
  adjust(room, target, temperature) {
    const id = room.id;
    this.clearAdjustment(id);
    if (temperature === target) return;
    const { actual, manual } = this.status[id];
    this.adjustmentErrors.delete(id);
    this.shadowRoot.querySelector(".adjustment-error[data-room=" + CSS.escape(id) + "]")?.remove();
    const token = this.session;
    const change = { temperature, revision: this.revision, actual, manual, target };
    this.adjustments.set(id, change);
    const fail = (message) => {
      if (token !== this.session || this.adjustments.get(id) !== change) return;
      this.clearAdjustment(id);
      this.adjustmentErrors.set(id, message);
      if (this.tab === 0) this.render();
    };
    // Group quick taps into one order. A successful call is not a valve echo.
    change.timer = setTimeout(async () => {
      change.sent = true;
      change.timer = setTimeout(() => fail("Consigne non confirmée par le thermostat."), 30000);
      this.readings.get(room.climate)?.();
      if (this.adjustments.get(id) !== change) return;
      try {
        await this.call("manual_temperature", {
          room_id: id, revision: change.revision, temperature,
          ...(manual ? {} : { auto_target: target }),
        });
      } catch (e) {
        fail(e.message || e.error?.message || "Échec de la commande.");
      }
    }, 350);
  }
  roomSetpoint(room, status, target, wave) {
    const value = el("strong");
    const reading = el("button", "reading", value, wave);
    const reported = status.manual || status.enabled === false || status.source === "gap";
    const display = (displayed) => {
      if (typeof displayed === "number") {
        const number = displayed.toLocaleString("fr-FR");
        value.classList.toggle("precise", number.length > 4);
        value.replaceChildren(number, el("span", "unit", " °C"));
      } else value.textContent = temp(displayed);
    };
    const show = (pending) => {
      const displayed = pending?.temperature ?? target;
      if (wave.classList.contains("sliding")) return displayed;
      display(displayed);
      const label = pending ? "Consigne demandée" : reported ? "Consigne relevée" : "Consigne calculée";
      linkReading(reading, label, displayed == null ? null : room.climate);
      return displayed;
    };
    const offline = status.actual == null && status.fault;
    if (room.can_control === false || !status.enabled || this.dirty ||
        (!offline && (!Number.isFinite(target) || !Number.isFinite(status.actual)))) {
      this.clearAdjustment(room.id);
      show();
      return { node: el("div", "value setpoint", reading) };
    }
    const step = (direction) => {
      const current = this.adjustments.get(room.id)?.temperature ?? target;
      return nextTemperature(this.ha.states[room.climate], current, direction);
    };
    const commit = (next) => {
      if (next === null || this.adjustments.get(room.id)?.sent) return;
      this.adjust(room, target, next);
      this.readings.get(room.climate)?.();
    };
    const tap = (direction) => {
      const next = step(direction);
      if (next === null) return;
      commit(next);
      if (matchMedia("(prefers-reduced-motion: no-preference)").matches)
        value.animate([{ transform: "translateY(" + direction * 3 + "px)", opacity: .7 },
          { transform: "none", opacity: 1 }], { duration: 180, easing: "ease-out" });
    };
    const minus = iconButton("Diminuer la consigne · " + room.name, "minus", () => tap(-1));
    const plus = iconButton("Augmenter la consigne · " + room.name, "plus", () => tap(1));
    if (offline) {
      this.clearAdjustment(room.id);
      show();
      minus.disabled = plus.disabled = true;
      return { node: el("div", "value setpoint offline", minus, reading, plus) };
    }
    const device = () => this.adjustments.has(room.id) || (step(-1) === null && step(1) === null)
      ? null : this.ha.states[room.climate];
    bindTemperatureDrag(reading, wave, target, device, display, commit);
    const refresh = () => {
      const change = this.adjustments.get(room.id);
      if (change) {
        // The switch to manual and a late echo of the Auto target can both
        // arrive before the valve confirms the user's request.
        const finished = change.sent && status.manual
          ? status.actual === change.temperature ||
            (status.actual !== change.actual && status.actual !== change.target)
          : status.manual !== change.manual || target !== change.target;
        if (finished || change.revision !== this.revision || this.ha.states[room.climate]?.state !== "heat")
          this.clearAdjustment(room.id);
      }
      const pending = this.adjustments.get(room.id);
      minus.disabled = !!pending?.sent || step(-1) === null;
      plus.disabled = !!pending?.sent || step(1) === null;
      return show(pending);
    };
    return { node: el("div", "value setpoint adjustable", minus, reading, plus), refresh };
  }
  roomMode(r, s, mark) {
    const label = "Pilotage automatique · " + r.name;
    let mode;
    if (mark) {
      const badge = el("span", "mode-badge", icon(s.manual ? "mdi:hand-back-right" : "mdi:autorenew"));
      mark.append(badge);
      mode = el("button", "reading mode", mark);
      mode.role = "switch";
      mode.ariaChecked = String(!s.manual);
      mode.ariaLabel = label;
    } else {
      mode = el("ha-switch", s.manual ? "" : "auto", s.manual ? "Manuel" : "Auto");
      mode.checked = !s.manual;
      mode.accessibleLabel = label;
    }
    mode.disabled = r.can_control === false || this.dirty || !this.status[r.id];
    mode.title = s.manual ? "Reprendre en Auto" : "Passer en Manuel";
    mode.addEventListener(mark ? "click" : "change", async () => {
      if (this.busy || mode.disabled) return;
      this.clearAdjustment(r.id);
      await this.request(() => this.call("mode", { room_id: r.id, manual: !s.manual, revision: this.revision }), () => {
        this.adjustmentErrors.delete(r.id);
      });
      if (!mark && mode.isConnected) mode.checked = !s.manual;
    });
    return mode;
  }
  roomCard(r, i, today) {
    const s = this.status[r.id] || {};
    const paused = s.enabled === false;
    const suspended = paused || s.manual;
    const setpoint = suspended || s.source === "gap" ? s.actual : s.target;
    const source = s.rule || sources[s.source] || "À enregistrer";
    const name = s.profile_name || (s.profile && profile(r, s.profile));
    const caption = paused ? sources.disabled : s.manual ? "Manuel"
      : s.source === "schedule" && name && !s.rule ? name
      : name && name !== source ? name + " · " + source : source;
    const when = s.next && localTime(this.formatter, new Date(s.next));
    const until = !this.dirty && !s.fault && !suspended && s.wait_until;
    // A confirmed opening can coincide with a separate valve recovery timer.
    const windowWait = s.window && s.source !== "window" && until;
    const contact = s.window && (s.source === "window" || windowWait)
      ? windowPill(s, windowWait) : null;

    const open = () => {
      this.overviewRoom = r.id;
      this.render();
    };
    const view = this.roomView(r, s, setpoint);
    const { base_target: base, tolerance } = s;
    let range;
    if (!suspended && tolerance > 0 && Number.isFinite(base)) {
      const degrees = (n) => n.toLocaleString("fr-FR") + "°";
      range = el("span", "profile-range", degrees(base - tolerance) + "\u2009–\u2009" + degrees(base + tolerance));
      view.control.node.append(range);
    }
    view.mark = el("span", "room-symbol", icon(roomIcon(this.ha, r)));
    view.mark.role = "img";
    const title = el("button", "reading room-title", el("span", "", r.name));
    title.title = r.name;
    title.onclick = open;
    const top = el("div", "room-top", this.roomMode(r, s, view.mark), title,
      iconButton("Détails · " + r.name, "dots-vertical", open));
    const reason = el("button", s.manual && !paused ? "reading reason manual" : "reading reason");
    reason.onclick = open;
    const footer = el("div", "room-footer", reason, view.measurements);
    const room = el("ha-card", "compact", top, view.control.node, footer);
    const views = [view];
    if (this.overviewRoom === r.id) {
      const detail = this.roomView(r, s, setpoint);
      views.push(detail);
      this.roomDetail(r, i, s, detail, { today, suspended, setpoint, caption, when, contact, until });
    }

    const normal = this.roomSummary(s, caption, when, contact, until);
    let lastIssue;
    const status = (issue, glyph, level) => {
      if (issue === lastIssue) return;
      lastIssue = issue;
      if (issue) {
        room.dataset.issue = level;
        reason.replaceChildren(el("span", "", icon("mdi:" + glyph), el("span", "caption", issue)), icon("mdi:chevron-right"));
      } else {
        delete room.dataset.issue;
        reason.replaceChildren(...normal);
      }
      reason.title = (issue || caption) + " · " + r.name;
    };
    this.watchRoom(r, s, setpoint, views, (available, mismatch, issue) => {
      if (range) range.hidden = this.adjustments.has(r.id);
      if (!available) return status("Vanne hors ligne", "wifi-off", "fault");
      if (this.adjustmentErrors.has(r.id)) return status("Échec de commande", "alert-outline", "fault");
      if (s.fault) return status("Défaut de pilotage", "alert-outline", "fault");
      if (issue) return status(issue, "thermometer-alert", "fault");
      if (!mismatch || contact || until) return status("");
      if (this.adjustments.has(r.id)) return status("En attente", "clock-outline", "warning");
      status("Écart de consigne", "alert-outline", "warning");
    });
    return room;
  }
  roomSummary(s, caption, when, contact, until) {
    if (contact) return [contact];
    const timer = s.manual && s.enabled ? s.manual_until : until;
    const name = s.profile_name || s.profile;
    const [glyph, color] = profileTheme(name, s.profile_style);
    const fixedRule = s.profile === "fixed" && s.rule;
    const symbol = s.manual ? manualTheme[0] : name && glyph;
    const text = el("span", "source", !timer && !fixedRule && symbol ? icon(symbol) : null,
      el("span", "caption", until ? "En attente" : fixedRule || caption));
    if (s.enabled && !until && name && !s.manual) {
      text.classList.add("colored");
      text.style.setProperty("--accent", color);
    }
    if (timer) return [text, el("span", "until wait", icon("mdi:timer-outline"), countdown(timer))];
    // A rule or a forced profile can outlast the next schedule transition.
    if (!when || !s.enabled || s.manual || s.source !== "schedule") return [text];
    return [text, el("span", "until", icon("mdi:clock-outline"), el("b", "", "Jusqu’à"), clock(when.minute))];
  }
  roomView(r, s, setpoint) {
    const wave = temperatureWave();
    const measured = el("strong");
    const air = el("button", "reading", icon("mdi:thermometer"), measured);
    return {
      control: this.roomSetpoint(r, s, setpoint, wave),
      measurements: el("div", "value measurements", air),
      air, measured, wave,
    };
  }
  watchRoom(r, s, setpoint, views, updateStatus) {
    const includeHumidity = views.some((view) => view.wet);
    let sensors;
    const update = (previous) => {
      const next = this.measurementSensors(r, includeHumidity);
      if (previous && next.temperature === sensors.temperature && next.humidity === sensors.humidity &&
          next.fault === sensors.fault && [r.climate, next.temperature, next.humidity, next.fault].every((id) => !id || this.ha.states[id] === previous.states[id]))
        return;
      sensors = next;
      const device = this.ha.states[r.climate];
      const available = device && !["unknown", "unavailable"].includes(device.state);
      const heat = heatingAction(device?.state, device?.attributes.hvac_action);
      const probe = this.ha.states[sensors.temperature];
      const degrees = sensorTemperature(probe?.state, probe?.attributes);
      const temperature = degrees ?? (!sensors.external && available ? device.attributes.current_temperature : null);
      const diagnostics = this.ha.states[sensors.fault]?.attributes;
      const valves = Object.entries(diagnostics?.valve_errors || {});
      const issue = sensors.external && degrees === null ? "Sonde indisponible" : valves.length ? "Échec de transmission" : "";
      const messages = [
        ...(sensors.external && degrees === null ? ["Aucune température valide."] : []),
        ...Object.entries(diagnostics?.excluded_sensors || {}).concat(valves).map(
          ([id, reason]) => (this.ha.states[id]?.attributes.friendly_name || id) + " · " + reason,
        ),
      ];
      const focused = this.shadowRoot.activeElement;
      for (const { control, measured, air, wet, percent, mark, activity, valve, wave, diagnostic } of views) {
        const displayed = control.refresh?.() ?? setpoint;
        const mismatch = available && s.actual != null && displayed != null && s.actual !== displayed;
        if (valve) valve.hidden = !mismatch;
        else updateStatus(available, mismatch, issue);
        if (diagnostic) {
          diagnostic.hidden = !messages.length;
          diagnostic.alertType = issue ? "error" : "warning";
          diagnostic.replaceChildren(...messages.map((text) => el("div", "", text)));
        }
        // Only independent probes have their own HA dialog.
        measured.textContent = temp(typeof temperature === "number" ? Math.round(temperature * 10) / 10 : null);
        linkReading(air, "Température mesurée", degrees === null ? null : r.temperature_sensor || sensors.temperature);
        if (wet) {
          const percentValue = humidity(this.ha.states[sensors.humidity]?.state);
          const rh = percentValue ?? (available ? humidity(device.attributes.current_humidity) : null);
          wet.hidden = rh === null;
          percent.textContent = rh === null ? "" : Math.round(rh) + " %";
          linkReading(wet, "Humidité relative", percentValue === null ? null : sensors.humidity);
        }
        const label = heat === 1 ? "En chauffe" : heat === 0 ? "Au repos" : "État de chauffe inconnu";
        if (mark) {
          mark.dataset.activity = heat === 1 ? "heating" : heat === 0 ? "idle" : "inactive";
          mark.ariaLabel = mark.title = label;
        } else activity.textContent = heat === 0 && s.source === "window" && !s.manual
          ? "Chauffage suspendu" : label;
        wave.classList.toggle("heating", heat === 1);
      }
      // Disabling a focused sensor button would send Escape to the page.
      const drawer = this.roomPanel?.drawer;
      if (focused?.disabled && drawer?.card.contains(focused))
        drawer.close.focus({ preventScroll: true });
    };
    update();
    this.readings.set(r.climate, update);
  }
  roomMeasurements(room, view, dialog) {
    const { measurements } = view;
    view.percent = el("span");
    view.wet = el("button", "reading humidity", icon("mdi:water-outline"), view.percent);
    measurements.append(view.wet);
    const ids = room.contacts;
    if (!ids?.length) return measurements;
    const toggle = el("button", "reading openings");
    const list = el("div", "contact-list");
    list.id = "room-contacts";
    toggle.setAttribute("aria-controls", list.id);
    const expand = (show) => {
      list.hidden = !show;
      toggle.ariaExpanded = String(show);
    };
    expand(!!dialog.querySelector(".openings[aria-expanded=true]"));
    toggle.onclick = () => expand(list.hidden);
    measurements.append(toggle);
    const update = (previous) => {
      const { states } = this.ha;
      if (previous && ids.every((id) => previous.states[id] === states[id])) return;
      let opened = 0, missing = 0;
      list.replaceChildren(...ids.map((id) => {
        const sensor = states[id];
        const open = sensor?.state === "on", closed = sensor?.state === "off";
        if (open) opened++;
        else if (!closed) missing++;
        const label = el("span", "", sensor?.attributes.friendly_name || id);
        if (open && sensor.last_changed) {
          const date = new Date(sensor.last_changed);
          const since = localTime(this.formatter, date);
          label.append(el("small", "", "Depuis " + (since.date === this.today().date
            ? clock(since.minute) : "le " + this.formatter.format(date))));
        }
        return row(label,
          el("strong", closed ? "closed" : "alert", open ? "Ouvert" : closed ? "Fermé" : "Indisponible"));
      }));
      const count = (n, label) => n + " " + label + (n > 1 ? "s" : "");
      const text = [
        opened && count(opened, "ouvert"), missing && count(missing, "indisponible"),
      ].filter(Boolean).join(" · ") || count(ids.length, "fermé");
      toggle.ariaLabel = "Ouvrants · " + text;
      toggle.classList.toggle("alert", !!(opened || missing));
      const glyph = opened ? "window-open-variant" : missing ? "alert-outline" : "window-closed-variant";
      toggle.replaceChildren(icon("mdi:" + glyph), text, icon("mdi:chevron-down"));
    };
    update();
    this.readings.set(toggle, update);
    return el("div", "", measurements, list);
  }
  removeRoomPanel() {
    this.comfortEditor?.close();
    this.roomPanel?.remove();
    this.roomPanel = null;
  }
  editComfort(room, key) {
    if (!this.admin || this.dirty || this.busy || this.comfortEditor?.open) return;
    const revision = this.revision;
    const profile = room.profiles[key];
    const title = "Profil " + profile.name;
    const dialog = el("dialog", "comfort-editor");
    dialog.autofocus = true;
    const close = iconButton("Fermer le réglage", "close", () => dialog.close());
    const target = temperatureWheel("Cible", profile.temperature, temp, update);
    const margin = temperatureWheel("Marge", profile.tolerance, (t) => t ? "± " + temp(t) : "Fixe", update);
    const preview = el("output");
    const error = el("p");
    error.role = "alert";
    const save = button("Enregistrer", async () => {
      if (this.busy || save.disabled) return;
      if (this.dirty || this.revision !== revision) {
        error.textContent = "Configuration modifiée. Fermez puis rouvrez le réglage.";
        return;
      }
      const config = structuredClone(this.saved);
      const current = config.rooms.find((r) => r.id === room.id).profiles[key];
      current.temperature = target.value;
      current.tolerance = margin.value;
      dialog.inert = true;
      await this.request(async () => {
        try {
          return await this.call("save", { revision, config });
        } catch (e) {
          error.textContent = e.message || e.error?.message || "Échec de l’enregistrement.";
          return null;
        }
      }, () => dialog.close());
      dialog.inert = false;
    }, "mdi:content-save-outline", "accent");
    function update() {
      const t = target.value, m = margin.value;
      target.limits(climateRange.min + m, climateRange.max - m);
      margin.limits(0, Math.min(t - climateRange.min, climateRange.max - t));
      preview.textContent = m ? "De " + temp(t - m) + " à " + temp(t + m) : "Consigne fixe à " + temp(t);
      save.disabled = t === profile.temperature && m === profile.tolerance;
    }
    dialog.ariaLabel = title;
    const grip = el("div", "comfort-grip");
    grip.onpointerdown = (event) => {
      grip.setPointerCapture(event.pointerId);
      grip.onpointerup = (end) => { if (end.clientY > event.clientY + 36) dialog.close(); };
    };
    dialog.append(el("div", "comfort-fields", grip, row(el("h2", "", title), close),
      el("p", "", "Tous les créneaux " + profile.name + " · " + room.name),
      el("div", "comfort-wheels", target.node, margin.node), preview, error, el("footer", "", save)));
    dialog.onclick = (event) => { if (event.target === dialog) dialog.close(); };
    dialog.onkeydown = (event) => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      dialog.close();
    };
    const { host, drawer } = this.roomPanel;
    const observer = new ResizeObserver(() => { dialog.style.width = host.clientWidth + "px"; });
    if (drawer) observer.observe(host);
    dialog.onclose = () => {
      observer.disconnect();
      dialog.remove();
      if (this.comfortEditor === dialog) this.comfortEditor = null;
      host.querySelector(".edit-comfort")?.focus({ preventScroll: true });
    };
    this.comfortEditor = dialog;
    this.shadowRoot.append(dialog);
    dialog.showModal();
    update();
  }
  mountRoomPanel(r) {
    const dismiss = () => {
      if (this.overviewRoom !== r.id) return;
      this.overviewRoom = null;
      this.render();
      const index = this.config.rooms.findIndex((room) => room.id === r.id);
      const title = this.main.querySelectorAll(".room-title")[index];
      requestAnimationFrame(() => title?.focus({ preventScroll: true }));
    };
    if (this.narrow) {
      const dialog = el("ha-adaptive-dialog", "room-detail");
      dialog.addEventListener("hass-more-info", () => { dialog.open = false; });
      dialog.addEventListener("closed", (e) => {
        if (e.target === dialog && dialog.isConnected) dismiss();
      });
      this.page.append(dialog);
      dialog.open = true;
      return { id: r.id, narrow: true, host: dialog, remove: () => dialog.remove() };
    }
    const drawer = mountDrawer(this, { el, iconButton }, { title: r.name, onClose: dismiss });
    drawer.card.classList.add("room-detail");
    drawer.card.addEventListener("hass-more-info", dismiss);
    return { id: r.id, narrow: false, host: drawer.card, drawer, remove: drawer.remove };
  }
  roomDetail(r, i, s, view, { today, suspended, setpoint, caption, when, contact, until }) {
    // Keep the shell, resize handle and history subscription across live updates.
    const { host: dialog, drawer } = this.roomPanel ??= this.mountRoomPanel(r);
    const offline = s.actual == null && s.fault;
    const mode = this.roomMode(r, s);
    if (offline) mode.disabled = true;
    const plan = !this.dirty && r.plans?.find((p) => p.name === s.plan);
    const analysis = iconButton("Analyse", "chart-line", () => {
      this.historyDate = null;
      this.navigate(2, i);
    });
    const tools = el("div", "room-tools", mode, analysis);
    tools.slot = drawer ? "actionItems" : "headerActionItems";
    if (this.admin) tools.append(iconButton("Réglages et planning", "cog-outline", () =>
      this.navigate(1, i, { plan: Math.max(0, r.plans.indexOf(plan)), day: today.day })));
    view.activity = el("div", "activity");
    const body = el("div", "room-body", this.roomMeasurements(r, view, dialog));
    if (s.fault && s.error) body.append(alertBox(s.error));
    if (r.ambient_sensor || probes(r).length) {
      view.diagnostic = alertBox("");
      view.diagnostic.style.overflowWrap = "anywhere";
      body.append(view.diagnostic);
    }
    if (this.adjustmentErrors.has(r.id)) {
      const modeLabel = s.manual ? "Manuel" : "Auto";
      const error = alertBox(this.adjustmentErrors.get(r.id) +
        " Mode " + modeLabel + " · Consigne relevée " + temp(s.actual));
      error.classList.add("adjustment-error");
      error.dataset.room = r.id;
      body.append(error);
    }
    view.valve = el("button", "reading valve", icon("mdi:clock-outline"),
      s.actual === "off" ? "Vanne à l’arrêt" : "Vanne à " + temp(s.actual));
    view.valve.setAttribute("aria-live", "polite");
    linkReading(view.valve, "Consigne indiquée par le thermostat", r.climate);
    if (offline) {
      if (setpoint != null) body.append(row("Consigne prévue", el("strong", "", temp(setpoint))));
    } else {
      body.append(el("div", "room-control", s.tolerance ? "Consigne actuelle" : "Consigne", view.control.node, view.activity, view.valve));
    }
    const slots = plan ? plan.week[today.day] : r.today;
    const showDay = !offline && s.enabled && slots;
    if (!showDay) this.closeDay();
    const info = el("div", "mini-info");
    const name = s.profile_name || profile(r, s.profile);
    const date = when && (when.date === today.date ? "" : days[when.day].slice(0, 3).toLowerCase() + ". ");
    const at = when && date + clock(when.minute);
    // Rules can override the next slot, and a manual hold can outlast it.
    const followsPlan = !suspended && s.source === "schedule" && !s.rule;
    const hint = suspended ? "Planning en pause" : !when ? "Aucun changement prévu"
      : (followsPlan ? "Jusqu’à " : "Planning · ") + at;
    const adaptive = !suspended && s.tolerance > 0 && Number.isFinite(s.base_target) && Number.isFinite(setpoint);
    const heading = adaptive
      ? el("strong", "", name === "Confort" ? "Confort adaptatif" : name + " · Adaptatif")
      : profileLabel(caption, s.manual ? manualTheme : profileTheme(name, s.profile_style));
    let subtitle = hint;
    if (adaptive) {
      const origin = followsPlan ? null : s.rule || sources[s.source];
      subtitle = [origin, when && hint].filter(Boolean).join(" · ");
    }
    const source = el("summary", "source",
      el("span", "source-text", heading, subtitle ? el("span", "next", subtitle) : null),
      icon("mdi:chevron-right"));
    const origin = el("details", "origin", source,
      row("Origine", el("span", "", s.rule || sources[s.source] || "—")),
      row("Consigne", el("span", "", temp(setpoint))),
      row("Vanne", el("span", "", temp(s.actual))));
    origin.open = !!dialog.querySelector(".origin[open]");
    const block = el("div", "room-profile", origin);
    if (!suspended && this.admin && !this.dirty && r.profiles?.[s.profile]) {
      const edit = iconButton("Modifier le profil " + name, "pencil", () => this.editComfort(r, s.profile));
      edit.className = "edit-comfort";
      block.append(edit);
    }
    if (adaptive) {
      info.classList.add("adaptive");
      block.classList.add("comfort");
      block.append(comfortGauge(s));
    }
    info.append(block);
    if (contact) info.append(el("div", "next",
      icon(s.window.open ? "mdi:window-open-variant" : "mdi:window-closed-variant"), s.contact || s.window.name));
    if (s.manual && s.enabled && s.manual_until)
      info.append(el("div", "next wait", icon("mdi:timer-outline"), "Retour en Auto dans ", countdown(s.manual_until)));
    if (until)
      info.append(el("div", "next wait", icon("mdi:timer-outline"), el("span", "", s.error || "En attente"), countdown(until)));
    const upcoming = [];
    if (when && s.enabled) {
      upcoming.push(el("span", "hours", suspended ? "Prévu · " + at : followsPlan ? "Ensuite" : "Au planning"));
      if (s.next_target == null) upcoming.push(el("span", "", "Fin du créneau"));
      else {
        const next = s.next_profile_name || profile(r, s.next_profile);
        upcoming.push(profileLabel(next, profileTheme(next, s.next_profile_style)), el("strong", "", temp(s.next_target)));
      }
    }
    if (showDay) roomDay(r, slots, today, s, upcoming, this.openDay(r, today), info);
    else if (upcoming.length) info.append(el("div", "transition", ...upcoming));
    body.append(info);
    if (drawer) {
      drawer.setTitle(r.name);
      drawer.header.querySelector('[slot="title"]').title = r.name;
      drawer.header.querySelector(".room-tools")?.remove();
      drawer.header.append(tools);
      redraw(drawer.body, () => drawer.body.replaceChildren(body));
      // Temporarily disabling the setpoint buttons can leave Escape on the page.
      if (document.activeElement === document.body) drawer.close.focus({ preventScroll: true });
    } else {
      const title = el("span", "", r.name);
      title.slot = "headerTitle";
      title.title = dialog.accessibleLabel = r.name;
      dialog.replaceChildren(title, tools, body);
    }
  }

  // HA loads the appropriate picker/editor lazily for each selector schema.
  form(schema, data, set, detail = this.detail) {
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
      if (!form.isConnected || (detail && this.detail !== detail)) return;
      set(e.detail.value, form);
      this.changed(detail);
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
      else if (this.drawer && !input.closest("ha-dialog")) this.changed();
    });
    return input;
  }
  pick(label, value, pairs, set, required = true, mode = "dropdown") {
    const options = pairs.map(([value, label]) => ({ value, label }));
    return this.selector(label, { select: { options, mode } }, value, set, required);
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
  dialog(title, text, [action, glyph], apply, input = null) {
    const dialog = el("ha-dialog", "", text ? el("p", "", text) : null, input);
    const cancel = button("Annuler", () => (dialog.open = false), "mdi:close");
    const ok = button(
      action,
      () => {
        if (input?.reportValidity?.() === false) return;
        dialog.open = false;
        apply();
      },
      glyph,
      "accent",
    );
    if (input?.classList.contains("import-summary")) dialog.classList.add("yaml-import");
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
  confirmDelete(title, text, apply) {
    this.leaveDrawer(() =>
      this.dialog(title, text, ["Supprimer", deleteIcon], () => this.edit(apply)),
    );
  }
  valid() {
    if (this.errors.size) return false;
    const form = this.drawer?.body || this.main;
    for (const control of form.querySelectorAll("ha-input:not([hidden]), ha-form")) {
      if (!control.reportValidity()) {
        const section = control.closest("details");
        if (section) section.open = true;
        control.scrollIntoView({ block: "center" });
        return false;
      }
    }
    return true;
  }
  leaveDrawer(action) {
    return this.detail ? this.closeDetail({ next: action }) : action();
  }
  // Closing an edited form updates only the draft. Opening and closing an
  // untouched form must not create anything or rewrite default values.
  openDetail(title, fields, apply, options = {}) {
    if (this.drawer) return this.leaveDrawer(() => this.openDetail(title, fields, apply, options));
    const opener = this.shadowRoot.activeElement;
    this.detail = { title, fields, apply, opener, ...options };
    this.render();
  }
  applyDetail() {
    const subject = this.detail.subject || (() => this.tab === 3 ? this.sharedSettings() : this.config.rooms[this.index]);
    const before = JSON.stringify(subject());
    const error = this.detail.apply();
    if (error) {
      this.message(error);
      return false;
    }
    this.detail = null;
    if (before !== JSON.stringify(subject())) this.changed(null);
    return true;
  }
  async closeDetail({ removed = false, discard = false, next } = {}) {
    const detail = this.detail;
    if (!detail || detail.closing) return;
    if (detail.modified && !removed && !discard) {
      detail.closing = true;
      const ready = !detail.beforeAccept || await detail.beforeAccept();
      if (detail !== this.detail) return;
      detail.closing = false;
      if (!ready || !this.valid() || !this.applyDetail()) {
        // Browser Back or a tab click may have changed the URL already.
        this.syncPath();
        detail.discard ??= button("Abandonner la saisie", () => this.closeDetail({ discard: true }), "mdi:undo");
        this.drawer.actions.append(detail.discard);
        return;
      }
    }
    const { opener } = detail;
    const controls = "ha-list-item-button,ha-button,ha-icon-button,button.reading";
    const position = [...this.main.querySelectorAll(controls)].indexOf(opener);
    this.detail = null;
    this.errors.clear();
    if (removed) this.changed();
    this.render();
    if (next) return next();
    const replacement = this.main.querySelectorAll(controls)[position];
    if (replacement && replacement.localName === opener.localName)
      requestAnimationFrame(() => {
        if (replacement.isConnected) replacement.focus({ preventScroll: true });
      });
  }
  addRoom() {
    if (!this.drawer && !this.valid()) return;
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
        },
        plans: [{ name: "Standard", conditions: [], week: newWeek() }],
        rules: [],
      },
      true,
    );
  }
  temperature(title, n, set) {
    return field(title, n, set, { type: "number", ...climateRange, required: true });
  }
  conditions(item, compact = false, title = "Conditions") {
    const list = Array.isArray(item.conditions) ? item.conditions : [item.conditions];
    const toggle = [
      this.jsonEditors.has(item) ? "Éditeur Home Assistant" : "Éditeur JSON",
      () => {
        if (!this.valid()) return;
        if (this.jsonEditors.has(item)) this.jsonEditors.delete(item);
        else this.jsonEditors.add(item);
        this.render();
      },
      this.jsonEditors.has(item) ? "mdi:home-assistant" : "mdi:code-json",
    ];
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
        button(...toggle),
      );
    }
    // A direct visit to this panel doesn't preload automation translations.
    this.ha.loadFragmentTranslation("config");
    const descriptions = el("div", "schedule-conditions");
    const summarize = () => {
      const room = this.config.rooms[this.index];
      const labels = [];
      const visit = (condition) => {
        if (Array.isArray(condition)) return condition.forEach(visit);
        if (!condition || typeof condition !== "object") return;
        if (condition.conditions) visit(condition.conditions);
        if (condition.condition !== "state" ||
            ![condition.entity_id].flat().includes(internalSchedule.entity_id)) return;
        for (const value of [condition.state].flat()) {
          const label = condition.attribute === "target" && Object.hasOwn(room.profiles, value)
            ? "profil " + profile(room, value)
            : !condition.attribute && value === "on" ? "créneau actif"
            : !condition.attribute && value === "off" ? "plage libre" : null;
          if (label) labels.push(note("Planning de la pièce · " + label));
        }
      };
      if (!item.targets) visit(item.conditions);
      descriptions.replaceChildren(...labels);
      descriptions.hidden = !labels.length;
    };
    const editor = this.selector(compact ? "" : "Conditions", { condition: {} }, list, (conditions) => {
      item.conditions = conditions || [];
      summarize();
      this.changed();
    });
    if (item.targets) {
      return el("div", "conditions", row(
        el("h3", "spacer", title),
        iconButton(toggle[0], "code-json", toggle[1]),
      ), editor);
    }
    summarize();
    const scheduleFields = el("div", "schedule-fields");
    const show = (...nodes) => {
      scheduleFields.replaceChildren(...nodes);
      if (nodes.length) scheduleFields.scrollIntoView({ block: "nearest" });
    };
    editor.hass = editorHass(this.ha);
    editor.addEventListener("hass-more-info", (event) => {
      if (event.detail.entityId !== internalSchedule.entity_id) return;
      event.stopPropagation();
      show(
        note("Une variante teste la semaine standard. Une règle teste la semaine retenue. Sur une plage libre, aucun profil n’est actif."),
        button("Ouvrir le planning", () => this.navigate(1, this.index), "mdi:calendar-month"),
      );
    });
    editor.addEventListener("context-request", (event) => {
      if (event.context !== "states") return;
      const receive = event.callback;
      event.callback = (states, unsubscribe) => receive(withSchedule(states), unsubscribe);
    });
    const schedule = ["Ajouter le planning de la pièce", () => this.addScheduleCondition(item, show), "mdi:calendar-plus"];
    return el(
      "div",
      "conditions",
      compact ? row(
        el("h3", "spacer", "Conditions"),
        dropdown(iconButton("Options des conditions", "dots-vertical"), [schedule, toggle]),
      ) : null,
      editor,
      descriptions,
      compact ? null : row(button(...schedule), button(...toggle)),
      scheduleFields,
    );
  }
  addScheduleCondition(item, show) {
    const room = this.config.rooms[this.index];
    const profiles = Object.keys(room.profiles).map((id) => ["profile:" + id, profile(room, id)]);
    let value = profiles[0][0];
    const choice = this.pick(
      "Profil ou état du planning",
      value,
      [...profiles, ["on", "Créneau actif"], ["off", "Plage libre"]],
      (v) => (value = v),
    );
    const add = () => this.edit(() => {
      const condition = { condition: "state", entity_id: "schedule.internal" };
      if (value.startsWith("profile:")) {
        condition.attribute = "target";
        condition.state = value.slice(8);
      } else condition.state = value;
      item.conditions = [item.conditions, condition].flat();
    });
    show(choice, row(
      button("Annuler", () => show(), "mdi:close"),
      button("Ajouter", add, "mdi:plus", "accent"),
    ));
  }
  target(room, value, set, label = "Cible") {
    const fixed = typeof value === "number";
    const choices = profileChoices(room);
    if (!fixed && !Object.hasOwn(room.profiles, value))
      choices.push([value, "Profil absent · " + value]);
    return row(
      this.pick(
        label,
        fixed ? "fixed" : value,
        [...choices, ["fixed", "Température fixe"]],
        (v) => this.edit(() => set(v === "fixed" ? 19 : v)),
      ),
      fixed ? this.temperature("Fixe (°C)", value, set) : null,
    );
  }
  stepper(label, value, unit, range, set) {
    const control = el("ha-control-number-buttons");
    Object.assign(control, { label, value, unit, locale: this.ha.locale, ...range });
    control.addEventListener("value-changed", (e) => {
      set(e.detail.value);
      if (!control.closest("ha-dialog")) this.changed();
    });
    return el("div", "stepper", el("span", "", label), control);
  }
  resetsLearning(room) {
    const saved = this.saved.rooms.find((r) => r.id === room.id);
    return saved && learningKey(saved) !== learningKey(room);
  }
  learningForm(room, fields, data, set) {
    const warning = alertBox(resetWarning, "warning");
    const update = (values) => {
      const draft = { ...room };
      for (const { name } of fields) draft[name] = values[name];
      if ("temperature_sensors" in draft) delete draft.temperature_sensor;
      warning.hidden = !this.resetsLearning(draft);
    };
    update(data);
    const form = this.form(fields, data, (values) => {
      set(values);
      update(values);
    });
    return el("div", "learning-form", form, warning);
  }
  pilot(r, creating = false) {
    const data = { name: r.name, climate: r.climate };
    let stop = !!r.prestop, enabled = !!r.preheat, maximum = r.preheat_max ?? 2;
    let policy = Number.isInteger(r.manual_duration) ? "timed" : r.manual_duration ?? "next";
    let minutes = policy === "timed" ? r.manual_duration : 60;
    this.openDetail(
      creating ? "Ajouter une pièce" : "Pilotage",
      () => [
        this.learningForm(r,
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
        el("h3", "", "Consigne manuelle"),
        this.pick("Durée de maintien", policy, [
          ["next", "Jusqu’au prochain changement de consigne automatique"],
          ["timed", "Pendant une durée définie"],
          ["indefinite", "Jusqu’au retour en Auto"],
        ], (value) => {
          policy = value;
          this.render();
        }, true, "list"),
        ...(policy === "timed" ? [
          field("Durée (min)", minutes, (value) => (minutes = value), {
            type: "number", min: 1, step: 1, required: true,
          }),
          note("Chaque réglage manuel relance le décompte."),
        ] : []),
        el("h3", "", "Anticipation de la chauffe"),
        this.selector("Anticipation intelligente", { boolean: {} }, enabled, (value) => {
          enabled = value;
          this.render();
        }),
        ...(enabled ? [
          this.stepper("Avance maximale", maximum, "h", { min: 0.5, max: 4, step: 0.5 }, (v) => (maximum = v)),
          note("La pièce vise la consigne à l’heure du créneau. Sans estimation fiable, le planning garde ses horaires. Une règle commune active suspend l’anticipation du planning."),
        ] : []),
        this.selector("Baisse anticipée", { boolean: {} }, stop, (value) => {
          stop = value;
          this.render();
        }),
        ...(stop ? [note("Si l’inertie suffit, la prochaine baisse du planning peut avancer de 30 min au maximum.")] : []),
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
        if (policy === "timed" && (!Number.isSafeInteger(minutes) || minutes < 1))
          return "Indiquez une durée en minutes entières positives.";
        if (policy === "next") delete r.manual_duration;
        else r.manual_duration = policy === "timed" ? minutes : policy;
        Object.assign(r, data, { name: data.name.trim() });
        if (stop) r.prestop = true;
        else delete r.prestop;
        if (enabled) {
          r.preheat = true;
          r.preheat_max = maximum;
        } else if (r.preheat) {
          delete r.preheat;
          delete r.preheat_max;
        }
        if (creating) {
          this.index = rooms.push(r) - 1;
          this.tab = 1;
          this.focusRoom = true;
          this.plan = 0;
        }
      },
      { expanded: true },
    );
  }
  measurements(r) {
    const excluded = Object.keys(this.ha.entities || {}).filter((id) =>
      this.ha.entities[id].platform === "climate_manager");
    const sensors = sensorField("temperature_sensors", "Sondes de température");
    Object.assign(sensors.selector.entity, { multiple: true, exclude_entities: excluded });
    const outputs = entityField("temperature_outputs", "Entrées de température externe", "number", true);
    outputs.selector.entity.exclude_entities = excluded;
    let ids = [...probes(r)], humiditySensor = r.humidity_sensor;
    let age = r.temperature_max_age ?? 60, send = !!r.send_temperature;
    let valves = [...(r.temperature_outputs || [])];
    this.openDetail(
      "Mesures",
      () => {
        const maximum = field("Âge maximal des mesures (min)", age, (v) => (age = v), {
          type: "number", min: 1, max: 1440, step: 1, required: true,
        });
        const help = note("Sans sélection, la carte recherche une sonde sur le thermostat.");
        const average = note("La pièce utilise la moyenne des sondes disponibles et à jour.");
        const sync = () => {
          help.hidden = !!ids.length;
          maximum.hidden = average.hidden = !help.hidden;
        };
        sync();
        const targets = el("div", "learning-form",
          note("Activez la source externe sur chaque vanne. Sélectionnez uniquement les entrées en °C destinées à la mesure ambiante."),
          this.form([outputs], { temperature_outputs: valves }, (data) => {
            valves = data.temperature_outputs || [];
          }),
          note("Envoi à chaque changement et toutes les 30 min. Sans mesure valide, les envois s’arrêtent."),
        );
        targets.hidden = !send;
        return [
          this.learningForm(r, [sensors], { temperature_sensors: ids }, (data) => {
            ids = data.temperature_sensors || [];
            sync();
          }),
          help, average, maximum,
          this.selector("Transmettre la température aux vannes", { boolean: {} }, send, (value) => {
            send = value;
            targets.hidden = !send;
          }),
          targets,
          this.form([sensorField("humidity_sensor", "Capteur d’humidité", "humidity")],
            { humidity_sensor: humiditySensor }, (data) => { humiditySensor = data.humidity_sensor; }),
        ];
      },
      () => {
        if (send && (!ids.length || !valves.length)) return "Choisissez au moins une sonde et une entrée de vanne.";
        if (send && this.config.rooms.some((o) => o !== r && o.send_temperature &&
            o.temperature_outputs.some((id) => valves.includes(id)))) return "Cette entrée de vanne appartient déjà à une pièce.";
        if (ids.length && (!Number.isInteger(age) || age < 1 || age > 1440))
          return "Indiquez un âge maximal de 1 à 1 440 minutes.";
        if (ids.length === 1) r.temperature_sensor = ids[0];
        else delete r.temperature_sensor;
        if (ids.length > 1) r.temperature_sensors = ids;
        else delete r.temperature_sensors;
        if (ids.length && age !== 60) r.temperature_max_age = age;
        else delete r.temperature_max_age;
        if (humiditySensor) r.humidity_sensor = humiditySensor;
        else delete r.humidity_sensor;
        if (send) r.send_temperature = true;
        else delete r.send_temperature;
        if (valves.length) r.temperature_outputs = valves;
        else delete r.temperature_outputs;
      },
      { expanded: true },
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
          this.learningForm(r,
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
  sharedSettings() {
    const { common_rules, vacation } = this.config;
    return vacation ? [...common_rules, vacation] : common_rules;
  }
  profileUses(r, id) {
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
    const labels = [];
    for (const rule of this.sharedSettings()) {
      if (Object.hasOwn(rule.targets, r.id) && (rule.targets[r.id] === id || uses(rule.conditions)))
        labels.push(rule === this.config.vacation ? "Mode vacances" : "Règle commune · " + rule.nom);
    }
    if (r.plans.some((p) => p.week.some((day) => day.some((slot) => slot.target === id))))
      labels.push("Créneaux du planning");
    if (r.plans.some((p) => uses(p.conditions))) labels.push("Conditions du planning");
    if (r.rules.some((rule) => rule.profil === id || uses(rule.conditions))) labels.push("Règles");
    return labels;
  }
  toleranceField(value, tolerance, set) {
    const hint = note("");
    hint.ariaLive = "polite";
    const stepper = this.stepper("Tolérance ±", tolerance, "°C",
      { min: 0, step: climateRange.step }, (next) => {
        tolerance = next;
        set(next);
        update(value);
      });
    const update = (base) => {
      value = base;
      stepper.lastChild.max = Math.min(value - climateRange.min, climateRange.max - value);
      hint.textContent = tolerance
        ? "De " + temp(value - tolerance) + " à " + temp(value + tolerance) + " selon le froid et le soleil."
        : "Consigne fixe. Augmentez la tolérance pour l’adapter au froid et au soleil.";
    };
    update(value);
    return { element: el("div", "tolerance", stepper, hint), update };
  }
  editProfile(r, id) {
    const original = id && r.profiles[id];
    let name = original?.name || "", value = original?.temperature ?? 20;
    let tolerance = original?.tolerance ?? 0;
    let [glyph, color] = profileTheme(name, original);
    let pickedIcon = !!id, pickedColor = !!id, copyStyle = false;
    const matchingProfiles = () => {
      const key = profileKey(name.trim());
      return this.config.rooms.filter((room) => room !== r).flatMap((room) =>
        Object.values(room.profiles).filter((p) => profileKey(p.name) === key));
    };
    const fields = () => {
      const hint = note("");
      hint.role = "status";
      const toggle = button("", () => {
        copyStyle = !copyStyle;
        updateCopy();
        this.changed();
      }, "mdi:content-copy");
      const copy = el("div", "profile-copy", toggle, hint);
      const updateCopy = () => {
        const count = matchingProfiles().length;
        copy.hidden = !count;
        const scope = count === 1 ? "à l’autre pièce" : "aux " + count + " autres pièces";
        toggle.firstChild.icon = copyStyle ? "mdi:undo" : "mdi:content-copy";
        toggle.lastChild.textContent = copyStyle ? "Annuler la copie" : "Appliquer " + scope;
        hint.textContent = copyStyle
          ? "À la fermeture, l’icône et la couleur seront copiées " + scope + " dans le brouillon."
          : "Seules l’icône et la couleur des profils du même nom seront copiées.";
      };
      const picker = this.selector("Icône", { icon: {} }, glyph, (next) => {
        pickedIcon = !!next;
        glyph = next || profileTheme(name.trim())[0];
      });
      const swatch = this.selector("Couleur", { ui_color: {} }, color, (next) => {
        pickedColor = !!next;
        color = next ? profileColor(swatch, next) : profileTheme(name.trim())[1];
        if (!pickedColor) swatch.value = color;
      });
      const limits = () => ({ ...climateRange, min: climateRange.min + tolerance, max: climateRange.max - tolerance });
      const margin = this.toleranceField(value, tolerance, (next) => {
        tolerance = next;
        Object.assign(center.lastChild, limits());
      });
      const center = this.stepper("Consigne", value, "°C", limits(), (next) => {
        value = next;
        margin.update(value);
      });
      updateCopy();
      return [
        field("Nom du profil", name, (v) => {
          if (profileKey(v.trim()) !== profileKey(name.trim())) copyStyle = false;
          name = v;
          const suggested = profileTheme(v.trim());
          if (!pickedIcon) picker.value = glyph = suggested[0];
          if (!pickedColor) swatch.value = color = suggested[1];
          updateCopy();
        }, { required: true, maxLength: 100 }),
        center, margin.element,
        el("div", "profile-style", picker, swatch), copy,
      ];
    };
    const remove = () => {
      if (Object.keys(r.profiles).length === 1)
        return this.message("Conservez au moins un profil dans cette pièce.");
      if (this.profileUses(r, id).length)
        return this.message(
          "Remplacez d’abord ce profil dans les règles ou le planning.",
        );
      delete r.profiles[id];
      this.closeDetail({ removed: true });
    };
    this.openDetail(
      id ? "Modifier le profil" : "Créer un profil",
      fields,
      () => {
        name = name.trim();
        const duplicate = Object.entries(r.profiles).some(
          ([key, p]) => key !== id && p.name.toLowerCase() === name.toLowerCase(),
        );
        if (!name || duplicate) return "Nom manquant ou déjà utilisé.";
        if (!/^[a-z0-9_-]{1,48}:[a-zA-Z0-9_.-]{1,128}$/.test(glyph))
          return "Choisissez une icône Home Assistant.";
        if (!color) return "Choisissez une couleur opaque ou un code hexadécimal valide.";
        const key = id ?? newProfileId(r, name);
        r.profiles[key] = { name, temperature: value, tolerance, icon: glyph, color };
        if (copyStyle) {
          for (const p of matchingProfiles()) Object.assign(p, { icon: glyph, color });
        }
        for (const rule of this.sharedSettings()) {
          const group = rule.profile_group;
          if (!group?.profile || !group.rooms.includes(r.id)) continue;
          if (rule.targets[r.id] === key && profileKey(name) !== profileKey(group.profile)) {
            // Keep the existing local ID as an exception after a rename.
            group.rooms = group.rooms.filter((room) => room !== r.id);
          } else if (!Object.hasOwn(rule.targets, r.id) && profileKey(name) === profileKey(group.profile)) {
            rule.targets[r.id] = key;
          }
        }
      },
      {
        expanded: true,
        secondaryAction: id ? button("Supprimer", remove, deleteIcon) : null,
        // A copy can change only the other rooms, even with an unchanged source.
        subject: () => copyStyle ? [r, ...matchingProfiles()] : r,
      },
    );
  }
  commonSummary(rule) {
    const rooms = this.config.rooms.filter((r) => Object.hasOwn(rule.targets, r.id));
    const scope = !rooms.length ? "Aucune pièce"
      : rooms.length === 1 ? rooms[0].name
      : rooms.length === this.config.rooms.length ? "Toutes les pièces" : rooms.length + " pièces";
    const labels = new Set(rooms.map((r) => {
      const value = rule.targets[r.id];
      return value === null ? "Planning sans anticipation" : typeof value === "number" ? temp(value) : profile(r, value);
    }));
    return [scope, labels.size === 1 ? [...labels][0] : labels.size && "Consignes par pièce",
      rule.minimum && "Minimum"].filter(Boolean).join(" · ");
  }
  minimumSetting(rule) {
    const help = note("Sans autre consigne, le thermostat conserve son réglage s’il est déjà plus élevé.");
    help.hidden = !rule.minimum;
    const input = this.selector("Utiliser comme minimum", { boolean: {} }, !!rule.minimum, (value) => {
      rule.minimum = value;
      help.hidden = !value;
    });
    return el("div", "", input, help);
  }
  commonTargets(rule, allowMinimum = true) {
    const { rooms } = this.config;
    const group = profileGroup(rule, rooms);
    const members = new Set(group.rooms);
    const common = group.profile !== undefined;
    const follows = (r) => members.has(r.id) && (!common || Object.hasOwn(rule.targets, r.id));
    const available = rooms.filter(follows);
    const exceptions = rooms.filter((r) => !follows(r));
    const names = new Map();
    for (const room of rooms) {
      for (const { name } of Object.values(room.profiles)) names.set(profileKey(name), name);
    }
    if (group.profile) names.set(profileKey(group.profile), group.profile);
    const choices = [...names].map(([key, name]) => ["p:" + key, name]);
    choices.push(["clock", "Planning sans anticipation"]);
    const selected = !common ? "" : group.profile === null ? "clock" : "p:" + profileKey(group.profile);
    const change = (value) => value && this.edit(() => {
      const name = value === "clock" ? null : names.get(value.slice(2));
      rule.profile_group = { profile: name, rooms: group.rooms };
      for (const room of rooms) {
        if (members.has(room.id)) setRoomTarget(rule, room.id, profileId(room, name));
      }
    });
    const add = available.length ? dropdown(
      button(common && !exceptions.length ? "Ajouter une exception" : "Ajouter", null, "mdi:plus"),
      available.map((room) => [
        room.name, () => this.commonException(rule, group, room), roomIcon(this.ha, room),
      ]),
    ) : null;
    const item = (room) => {
      const value = rule.targets[room.id];
      const missing = members.has(room.id);
      const label = missing ? "Profil « " + group.profile + " » absent · Règle ignorée"
        : value === undefined ? "Ne pas appliquer"
        : value === null ? "Planning sans anticipation"
        : typeof value === "number" ? "Température fixe · " + temp(value)
        : profile(room, value) + " · " + profileTemp(room.profiles[value]);
      const mark = icon(missing ? "mdi:alert-outline" : roomIcon(this.ha, room));
      if (missing) mark.className = "missing";
      return listEntry(mark, room.name, label, () => this.commonException(rule, group, room));
    };
    return [
      this.pick("Profil commun", selected, choices, change, common),
      common ? note(available.length + (available.length === 1 ? " pièce" : " pièces") + " sur " + rooms.length +
        (group.profile === null ? "" : " · Chaque pièce garde sa température.")) : null,
      el("div", "exceptions",
        common && !exceptions.length ? add : row(
          el("h3", "spacer", (common ? "Exceptions" : "Par pièce") +
            (exceptions.length ? " (" + exceptions.length + ")" : "")), add),
        exceptions.length ? el("ha-list-nav", "", ...exceptions.map(item)) : null,
      ),
      allowMinimum ? this.minimumSetting(rule) : null,
    ];
  }
  commonException(rule, group, room) {
    const id = room.id;
    const value = rule.targets[id];
    const common = group.profile !== undefined;
    const inherited = common && group.rooms.includes(id);
    const base = common ? profileId(room, group.profile) : undefined;
    const options = [];
    if (common) {
      const name = group.profile ?? "Planning sans anticipation";
      const label = base === undefined ? "Profil absent · " : "Profil commun · ";
      options.push(["default", label + name]);
    }
    for (const [key, name] of profileChoices(room)) {
      if (key !== base || (!inherited && value === key)) options.push(["p:" + key, name]);
    }
    options.push(["fixed", "Température fixe"]);
    if (base !== null || (!inherited && value === null)) options.push(["clock", "Planning sans anticipation"]);
    options.push(["skip", "Ne pas appliquer"]);
    let choice = inherited ? "default" : value === undefined ? "skip" : value === null ? "clock"
      : typeof value === "number" ? "fixed" : "p:" + value;
    let degrees = typeof value === "number" ? value : 19;
    const fixed = this.stepper("Température", degrees, "°C", climateRange, (n) => (degrees = n));
    const fields = el("div", "exception-fields");
    const update = (v) => {
      choice = v;
      if (v === "fixed") fields.append(fixed);
      else fixed.remove();
    };
    fields.append(this.pick("Consigne", choice, options, update, true, "list"));
    update(choice);
    this.dialog(room.name, "", ["Choisir", "mdi:check"], () => this.edit(() => {
      const restore = choice === "default";
      if (common) {
        const members = new Set(group.rooms);
        if (restore) members.add(id);
        else members.delete(id);
        rule.profile_group = { profile: group.profile, rooms: [...members] };
      }
      const target = restore ? base : choice === "skip" ? undefined
        : choice === "clock" ? null : choice === "fixed" ? degrees : choice.slice(2);
      setRoomTarget(rule, id, target);
    }), fields);
  }
  ruleSwitch(rules, index) {
    let rule = rules[index];
    const toggle = el("ha-switch", "rule-switch");
    const update = () => {
      toggle.checked = rule.enabled !== false;
      toggle.title = toggle.checked ? "Désactiver la règle" : "Activer la règle";
    };
    update();
    toggle.accessibleLabel = "Activer la règle · " + rule.nom;
    toggle.onclick = (event) => event.stopPropagation();
    toggle.onkeydown = (event) => event.stopPropagation();
    toggle.addEventListener("change", () => {
      const enabled = toggle.checked;
      // The open form may be invalid.
      toggle.checked = rule.enabled !== false;
      this.leaveDrawer(() => {
        if (!this.valid()) return;
        // Closing the editor can replace this rule and the switch itself.
        if (!rules.includes(rule)) rule = rules[index];
        const error = enabled && activationError(rule);
        if (error) return this.message("Pour activer « " + rule.nom + " » · " + error);
        // Keep the native switch mounted so it retains keyboard focus.
        rule.enabled = enabled;
        this.changed();
        if (!toggle.isConnected) return this.render();
        update();
        toggle.closest("ha-list-item-button").classList.toggle("inactive", !enabled);
        this.notice.hidden = !this.conflict;
        const header = this.main.querySelector(".room-settings");
        if (header) header.replaceWith(this.roomHeader(this.config.rooms[this.index]));
      });
    });
    return toggle;
  }
  ruleList(room) {
    const rules = room ? room.rules : this.config.common_rules;
    if (!rules.length) return null;
    const sortable = rules.length > 1;
    const move = (from, to) => {
      if (from === to || to < 0 || to >= rules.length) return;
      this.leaveDrawer(() => this.edit(() => {
        const [rule] = rules.splice(from, 1);
        rules.splice(to, 0, rule);
      }));
    };
    const list = el("ha-list-nav", "rule-list", ...rules.map((rule, i) => {
      const target = room?.profiles[rule.profil];
      const handle = room && !sortable
        ? symbol(...profileTheme(target?.name, target))
        : priority(i, sortable);
      const summary = room ? ruleTarget(room, rule) : this.commonSummary(rule);
      const open = () => this.leaveDrawer(() => this.ruleEditor(room, rules.includes(rule) ? rules.indexOf(rule) : i));
      const item = listEntry(handle, rule.nom, summary, open, this.ruleSwitch(rules, i));
      item.classList.toggle("inactive", rule.enabled === false);
      if (sortable) {
        handle.classList.add("rule-handle");
        handle.title = "Déplacer la règle · Alt + ↑ ou ↓";
        handle.onclick = (event) => event.stopPropagation();
        item.setAttribute("aria-keyshortcuts", "Alt+ArrowUp Alt+ArrowDown");
        item.onkeydown = (event) => {
          if (!event.altKey || !["ArrowUp", "ArrowDown"].includes(event.key)) return;
          event.preventDefault();
          event.stopPropagation();
          const to = i + (event.key === "ArrowUp" ? -1 : 1);
          move(i, to);
          const moved = this.main.querySelector(".rule-list")?.children[to];
          if (moved) requestAnimationFrame(() => {
            if (!moved.isConnected) return;
            moved.focus({ preventScroll: true });
            moved.scrollIntoView({ block: "nearest" });
          });
        };
      }
      return item;
    }));
    if (!sortable) return list;
    const wrapper = el("ha-sortable", "", list);
    wrapper.handleSelector = ".rule-handle";
    wrapper.addEventListener("item-moved", ({ detail }) => move(detail.oldIndex, detail.newIndex));
    return wrapper;
  }
  vacationEditor() {
    const saved = this.config.vacation;
    const settings = saved ? structuredClone(saved)
      : { return_entity: "", conditions: [], targets: {}, advance: "auto" };
    let minutes = settings.advance === "auto" ? 120 : settings.advance;
    const fields = () => {
      const auto = settings.advance === "auto";
      const date = this.selector("Date et heure de retour",
        { entity: { filter: { domain: "input_datetime" } } }, settings.return_entity || undefined,
        (id) => { settings.return_entity = id || ""; }, true);
      return [
        date,
        this.conditions(settings, true, "Conditions facultatives"),
        el("div", "rule-settings", el("div", "fields",
          el("h3", "", "Pièces et consignes"), ...this.commonTargets(settings, false),
        )),
        el("div", "rule-settings", el("div", "fields",
          this.pick("Anticipation du retour", auto ? "auto" : "fixed",
            [["auto", "Automatique"], ["fixed", "Fixe"]], (value) => {
              settings.advance = value === "auto" ? "auto" : minutes;
              this.render();
            }),
          auto ? note("Chaque pièce anticipe jusqu’à 4 h selon son apprentissage. Sans estimation fiable, elle attend l’heure du retour.")
            : field("Avance (min)", minutes, (value) => { settings.advance = minutes = value; },
              { type: "number", min: 0, max: 1440, step: 1, required: true }),
          note("La consigne visée est celle du planning à l’arrivée. Les règles communes reprennent dès la fin des conditions ou au plus tard 4 h après le retour prévu."),
        )),
      ];
    };
    this.openDetail("Mode vacances", fields, () => {
      if (!settings.return_entity) return "Choisissez une date et une heure de retour.";
      const attrs = this.ha.states[settings.return_entity]?.attributes;
      if (attrs?.has_date === false || attrs?.has_time === false)
        return "Choisissez une entité avec une date et une heure.";
      if (!Object.keys(settings.targets).length && !settings.profile_group?.rooms.length)
        return "Choisissez au moins une pièce.";
      this.config.vacation = settings;
    }, {
      expanded: true,
      secondaryAction: saved ? button("Supprimer", () => {
        delete this.config.vacation;
        this.closeDetail({ removed: true });
      }, deleteIcon) : null,
    });
  }
  ruleEditor(r, i) {
    const common = !r;
    const rules = common ? this.config.common_rules : r.rules;
    i ??= rules.length;
    const creating = i === rules.length;
    let rule = creating
      ? { nom: "Nouvelle règle", conditions: [], minimum: false, ...(common ? { targets: {} } : { profil: firstProfile(r) }) }
      : structuredClone(rules[i]);
    let yaml = null, original, pending = false;
    const label = el("span", "", "Modifier en YAML");
    const headerAction = dropdown(iconButton("Options de l’éditeur de règle", "dots-vertical"), [
      [label, () => convert(false), "mdi:playlist-edit"],
    ]);
    headerAction.placement = "bottom-end";
    const convert = async (accept) => {
      if (pending || this.errors.size) return false;
      if (accept && yaml === null) return true;
      const detail = this.detail, body = this.drawer.body;
      pending = body.inert = true;
      try {
        if (yaml === null) {
          const result = await this.call("export_rule", { rule });
          if (detail !== this.detail) return false;
          original = yaml = result.yaml;
        } else {
          // A new, incomplete rule can still switch back without changes.
          if (accept || yaml !== original) {
            const result = await this.call("import_rule", {
              yaml,
              // Only the main plan is needed for room validation. Skip unrelated conditions.
              rooms: (common ? this.config.rooms : [r]).map(({ rules, plans, ...room }) =>
                ({ ...room, plans: [plans[0]] })),
              ...(common ? {} : { room_id: r.id }),
            });
            if (detail !== this.detail) return false;
            rule = result.rule;
          }
          if (accept) return true;
          this.jsonEditors.delete(rule);
          yaml = null;
        }
        label.textContent = yaml === null ? "Modifier en YAML" : "Modifier visuellement";
        this.render();
        return true;
      } catch (e) {
        if (detail === this.detail) this.message(e.message || "Impossible de convertir la règle.");
        return false;
      } finally {
        pending = body.inert = false;
      }
    };
    const yamlEditor = () => {
      const editor = this.code(yaml, (value) => {
        if (!editor.isConnected || value === yaml) return;
        yaml = value;
        if (!this.conflict) this.notice.hidden = true;
        this.changed();
      });
      editor.className = "rule-yaml";
      editor.ariaLabel = "Règle en YAML";
      editor.linewrap = true;
      editor.autocompleteEntities = true;
      return editor;
    };
    let expanded;
    const section = (title, glyph, color, summary, ...fields) => {
      const value = el("small", "", summary());
      const header = el(
        "summary", "", symbol(glyph, color),
        el("span", "spacer", title, value), icon("mdi:chevron-down"),
      );
      const details = el("details", "", header, el("div", "fields", ...fields));
      details.name = "rule-settings";
      details.open = expanded === title;
      details.ontoggle = () => {
        if (!details.isConnected) return;
        if (details.open) {
          if (expanded !== title && details.querySelector(".rule-choices"))
            details.scrollIntoView({ block: "nearest" });
          expanded = title;
        } else {
          if (expanded === title) expanded = null;
          value.textContent = summary();
        }
      };
      return details;
    };
    const timing = () => {
      const hold = note("Ce choix s’applique une fois la durée minimale écoulée.");
      hold.hidden = !rule.min_duration;
      const duration = field("", rule.min_duration ?? 0, (v) => {
        if (v === 0 || v === "") delete rule.min_duration;
        else rule.min_duration = v;
        hold.hidden = !rule.min_duration;
      }, {
        type: "number", accessibleLabel: "Durée minimale", inputSuffix: "min",
        withoutSpinButtons: true, placeholder: "0", min: 0, max: 1440, step: 1,
      });
      const skip = "Passer à la règle suivante";
      const pause = "Suspendre l’envoi des consignes";
      const option = (required, title, description) => {
        const radio = el("input");
        Object.assign(radio, { type: "radio", name: "missing-data", checked: !!rule.required === required });
        radio.onchange = () => { rule.required = required; };
        return el("label", "rule-option", radio, el("span", "", title, el("small", "", description)));
      };
      const choices = el("div", "rule-choices",
        option(false, skip, "Les autres règles et le planning prennent le relais."),
        option(true, pause, "Le thermostat garde sa consigne jusqu’au retour de la donnée."),
      );
      choices.role = "radiogroup";
      choices.ariaLabel = "Si une condition ne peut pas être vérifiée";
      return [
        el("div", "rule-duration", symbol("mdi:timer-outline", "var(--primary-color)"),
          el("span", "spacer", "Durée minimale", note("À partir de l’activation")), duration,
        ),
        section("Donnée indisponible", "mdi:help-circle-outline", "var(--primary-color)",
          () => rule.required ? pause : skip,
          choices, hold,
        ),
      ];
    };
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
      (creating ? "Ajouter une règle" : "Modifier la règle") + (common ? " commune" : ""),
      () => yaml !== null ? [yamlEditor()] : [
        field("Nom de la règle", rule.nom, (v) => (rule.nom = v), {
          required: true,
          maxLength: 100,
        }),
        this.conditions(rule, true),
        el("div", "rule-settings",
          common ? section("Pièces et consignes", "mdi:home-thermometer-outline", "var(--primary-color)",
            () => this.commonSummary(rule), ...this.commonTargets(rule),
          ) : section("Consigne", "mdi:thermometer", "var(--orange-color, #ff9800)",
            () => ruleTarget(r, rule),
            this.target(r, rule.profil || rule.temperature, setTarget),
            this.minimumSetting(rule),
          ),
          ...timing(),
        ),
      ],
      () => {
        rule.nom = rule.nom.trim();
        if (!rule.nom) return "Indiquez le nom de la règle.";
        const error = rule.enabled !== false && activationError(rule);
        if (error) return error;
        if (common) {
          if (rule.minimum && Object.values(rule.targets).includes(null))
            return "Choisissez une consigne pour le minimum.";
          if (!creating && JSON.stringify(rule.conditions) !== JSON.stringify(rules[i].conditions))
            delete rule.origin;
        }
        if (creating && common) rules.unshift(rule);
        else rules[i] = rule;
      },
      {
        expanded: true, headerAction, beforeAccept: () => convert(true),
        secondaryAction: creating ? null : button("Supprimer", () => {
          rules.splice(i, 1);
          this.closeDetail({ removed: true });
        }, deleteIcon),
      },
    );
  }
  comparisonRow(room, content, action) {
    const name = el("span", "room-name", symbol(roomIcon(this.ha, room)), el("span", "room-label", room.name));
    const arrow = icon("mdi:chevron-right");
    arrow.className = "chevron";
    const line = button(el("span", "compare-grid", name, content, arrow), action);
    line.className = "comparison-row";
    line.variant = "neutral";
    return line;
  }
  allRooms(open) {
    const trigger = button("Toutes les pièces", null, "mdi:home-outline");
    trigger.accessibleLabel = "Toutes les pièces";
    trigger.append(icon("mdi:chevron-down", "end"));
    return dropdown(trigger, this.config.rooms.map((r, i) => [
      r.name, () => open(i), roomIcon(this.ha, r),
    ]));
  }
  comparisonTools(open) {
    const modes = ["Profils", "Plannings"].map((label, i) => {
      const schedules = i === 1;
      const item = button(label, () => {
        if (this.showSchedules === schedules) return;
        this.leaveDrawer(() => {
          this.showSchedules = schedules;
          this.render();
        });
      }, schedules ? "mdi:calendar-month" : "mdi:thermometer");
      item.variant = "neutral";
      const active = this.showSchedules === schedules;
      item.ariaPressed = active;
      item.classList.toggle("active", active);
      return item;
    });
    const add = button(el("span", "", "Ajouter une pièce"), () => this.addRoom(), "mdi:plus");
    add.title = add.accessibleLabel = "Ajouter une pièce";
    return el("div", "tools", this.allRooms(open), add, el("div", "modes", ...modes));
  }
  profilesOverview() {
    this.draftNotice("Les profils affichés sont ceux du brouillon.");
    const rooms = this.config.rooms;
    // IDs are local to each room. Keep the actual profile objects so an edit
    // only touches the selected temperatures, including after a rename.
    const profiles = new Map();
    for (const room of rooms) {
      for (const p of Object.values(room.profiles)) {
        const key = profileKey(p.name);
        if (!profiles.has(key)) profiles.set(key, []);
        profiles.get(key).push({ room, p });
      }
    }
    const selected = profiles.get(this.profileFilter);
    if (!selected) this.profileFilter = null;
    const filters = el("div", "profile-filters");
    filters.classList.toggle("long", [...profiles.keys()].some((key) => key.length > 8));
    filters.role = "group";
    filters.ariaLabel = "Afficher les consignes par profil";
    const filter = (key, p) => {
      const [glyph, color] = p ? profileTheme(p.name, p) : ["mdi:view-grid-outline", "var(--primary-color)"];
      const b = el("button", "reading", icon(glyph), el("span", "", p?.name ?? "Tous"));
      if (p) b.title = p.name;
      b.style.setProperty("--accent", color);
      b.ariaPressed = this.profileFilter === key;
      b.onclick = () => this.leaveDrawer(() => {
        this.profileFilter = this.profileFilter === key ? null : key;
        this.render();
        this.main.querySelector('.profile-filters [aria-pressed="true"]').focus({ preventScroll: true });
      });
      filters.append(b);
    };
    filter(null);
    for (const [key, members] of profiles) filter(key, members[0].p);
    const cards = el("div", "profile-cards");
    if (selected) {
      const groups = new Map();
      for (const member of selected) {
        const t = member.p.temperature + "/" + member.p.tolerance;
        if (!groups.has(t)) groups.set(t, []);
        groups.get(t).push(member);
      }
      const sorted = [...groups.values()].sort((a, b) => b.length - a.length ||
        a[0].p.temperature - b[0].p.temperature || a[0].p.tolerance - b[0].p.tolerance);
      for (const members of sorted) cards.append(this.temperatureGroup(members));
    } else {
      // Keep tiles in palette order even if profiles were created in a different order.
      const byRoom = new Map(rooms.map((room) => [room, []]));
      for (const members of profiles.values()) {
        for (const { room, p } of members) byRoom.get(room).push(p);
      }
      rooms.forEach((room, i) => cards.append(this.profileRoom(room, i, byRoom.get(room))));
    }
    this.main.append(el("div", "comparison profiles-view",
      this.comparisonTools((i) => this.navigate(1, i)), filters, cards));
  }
  profileRoomLink(room, action) {
    const link = el("button", "reading room-name", symbol(roomIcon(this.ha, room)),
      el("span", "", room.name), icon("mdi:chevron-right"));
    link.title = room.name;
    link.onclick = action;
    return link;
  }
  profileRoom(room, index, profiles) {
    const values = el("div", "profile-values");
    const themes = profiles.map((p) => profileTheme(p.name, p));
    // Two custom profiles can use exactly the same symbol. Keep them distinguishable.
    const named = new Set(themes.map(([glyph]) => glyph)).size !== profiles.length;
    values.classList.toggle("named", named);
    profiles.forEach((p, i) => {
      const [glyph, color] = themes[i];
      const b = el("button", "reading", icon(glyph), named ? el("span", "", p.name) : null,
        el("strong", "", temp(p.temperature).replace(" °C", "°"), toleranceLabel(p)));
      b.style.setProperty("--accent", color);
      b.title = p.name;
      b.ariaLabel = [room.name, p.name, profileTemp(p)].join(" · ");
      b.onclick = () => this.editSetpoints([{ room, p }]);
      values.append(b);
    });
    return el("ha-card", "profile-room", this.profileRoomLink(room, () => this.navigate(1, index)), values);
  }
  temperatureGroup(members) {
    const { p } = members[0];
    const [glyph, color] = profileTheme(p.name, p);
    const count = roomCount(members.length);
    const header = el("button", "reading group-level",
      symbol(glyph, color), el("strong", "", temp(p.temperature), toleranceLabel(p)), el("span", "", count),
      icon("mdi:pencil-outline"), el("span", "", "Modifier"));
    header.style.setProperty("--accent", color);
    header.ariaLabel = "Modifier la consigne " + p.name + " de " + profileTemp(p) + " pour " + count;
    header.onclick = () => this.editSetpoints(members);
    const list = el("div", "group-list", ...members.map((entry) =>
      this.profileRoomLink(entry.room, () => this.editSetpoints([entry]))));
    return el("ha-card", members.length > 2 ? "profile-group large" : "profile-group", header, list);
  }
  editSetpoints(members) {
    const { room, p } = members[0];
    const many = members.length > 1;
    const chosen = new Set(members);
    const initial = p.temperature;
    let value = initial, tolerance = p.tolerance;
    const fields = () => {
      const theme = profileTheme(p.name, p);
      const heading = el("div", "setpoint-summary", profileLabel(p.name, theme),
        el("span", "muted", "Actuellement " + profileTemp(p)));
      const display = el("strong");
      display.ariaLive = "polite";
      const move = (step) => {
        value = Math.min(climateRange.max - tolerance, Math.max(climateRange.min + tolerance, value + step));
        refresh();
        this.changed();
      };
      const minus = iconButton("Baisser de 0,5 °C", "minus", () => move(-climateRange.step));
      const plus = iconButton("Augmenter de 0,5 °C", "plus", () => move(climateRange.step));
      const adjust = el("div", "profile-adjust", minus, display, plus);
      adjust.style.setProperty("--accent", theme[1]);
      const count = el("span", "muted");
      const summary = el("div", "setpoint-summary", el("strong", "", "Pièces concernées"), count);
      const rows = many ? members.map((member) => {
        const box = el("input");
        box.type = "checkbox";
        box.checked = chosen.has(member);
        box.ariaLabel = member.room.name;
        box.onchange = () => {
          if (box.checked) chosen.add(member);
          else chosen.delete(member);
          refresh();
        };
        return el("label", "", box, el("span", "", member.room.name), el("strong"));
      }) : [];
      const margin = this.toleranceField(value, tolerance, (next) => {
        tolerance = next;
        refresh();
      });
      const refresh = () => {
        display.textContent = temp(value);
        margin.update(value);
        minus.disabled = value <= climateRange.min + tolerance;
        plus.disabled = value >= climateRange.max - tolerance;
        if (!many) return;
        count.textContent = chosen.size + " / " + members.length;
        rows.forEach((row, i) => {
          const change = chosen.has(members[i]) && (value !== initial || tolerance !== p.tolerance);
          row.lastChild.textContent = change && tolerance !== p.tolerance
            ? profileTemp({temperature: value, tolerance})
            : temp(initial) + (change ? " → " + temp(value) : "");
          row.classList.toggle("updated", change);
        });
      };
      refresh();
      const controls = [heading, adjust, margin.element];
      return many ? [...controls, summary, el("div", "setpoint-rooms", ...rows)] : controls;
    };
    this.openDetail(many ? "Modifier le groupe" : room.name, fields, () => {
      for (const { p } of chosen) Object.assign(p, { temperature: value, tolerance });
    }, {
      expanded: many,
      subject: () => members.map(({ p }) => [p.temperature, p.tolerance]),
    });
  }
  schedulesOverview() {
    this.draftNotice("Brouillon · semaine standard. Les variantes actives ne sont pas affichées.");
    const today = this.today();
    const day = this.day ?? today.day;
    const live = day === today.day;
    const rooms = this.config.rooms;
    // Conditions can only be evaluated for now. Never project a variant onto a future day.
    const plans = rooms.map((room) => {
      if (!live || this.dirty) return 0;
      return Math.max(0, room.plans.findIndex((p) => p.name === this.status[room.id]?.plan));
    });
    const open = (i) => this.navigate(1, i, { day, plan: plans[i] });
    const weekdays = days.map((name, i) =>
      this.dayButton(i, name.slice(0, 3), () => this.navigate(1, null, { day: i }), i === day),
    );
    const ruler = scale();
    const lines = rooms.map((r, i) => {
      const plan = r.plans[plans[i]];
      const track = dayTrack(r, dayIntervals(plan.week[day]));
      const line = this.comparisonRow(r, el("span", "timeline", track), () => open(i));
      if (plans[i]) line.querySelector(".room-label").append(el("small", "", plan.name));
      line.accessibleLabel = [r.name, plan.name, days[day], ...[...track.children].map((s) => s.title)].join(" · ");
      return line;
    });
    const view = el(
      "ha-card", "comparison schedules-view",
      this.comparisonTools(open),
      el("div", "weekdays", ...weekdays),
      el("div", "compare-grid axis", el("span", "", days[day]), ruler),
      ...lines,
    );
    view.classList.toggle("live", live);
    this.main.append(view);
    if (!live) return;
    const time = el("time");
    ruler.append(time);
    const ticks = ruler.querySelectorAll("span");
    // Tick anchors have zero width. Measure the text, including the end labels.
    const range = document.createRange();
    const fitLabels = () => {
      const current = time.getBoundingClientRect();
      for (const tick of ticks) {
        range.selectNodeContents(tick);
        const label = range.getBoundingClientRect();
        const overlaps = label.right > current.left - 4 && label.left < current.right + 4;
        tick.style.visibility = overlaps ? "hidden" : "";
      }
    };
    this.rulerObserver = new ResizeObserver(fitLabels);
    this.rulerObserver.observe(ruler);
    this.startClock(today, (now) => {
      time.textContent = clock(now.minute);
      fitLabels();
    });
  }
  roomChoices() {
    return this.config.rooms.map((other, i) => [
      other.name,
      () => this.navigate(this.tab, i),
      roomIcon(this.ha, other),
    ]);
  }
  roomHeading(r, choices, color, subtitle = null) {
    const picker = button(r.name, null, symbol(roomIcon(this.ha, r), color));
    picker.title = r.name;
    picker.append(icon("mdi:chevron-down", "end"));
    return el(
      "div", "room-heading",
      this.backToList(),
      el("div", "sheet-picker", dropdown(picker, choices), subtitle),
    );
  }
  roomHeader(r) {
    const rooms = this.config.rooms;
    const options = dropdown(iconButton("Options de la pièce", "dots-vertical"), [
      ...(this.dirty ? [["Annuler les modifications", () => this.reload(), "mdi:undo"]] : []),
      [
        "Supprimer la pièce",
        () =>
          this.confirmDelete(
            "Retirer " + r.name + " et ses plannings ?",
            "Le thermostat conservera son réglage.",
            () => {
              for (const rule of this.sharedSettings()) {
                delete rule.targets[r.id];
                const group = rule.profile_group;
                if (group) group.rooms = group.rooms.filter((key) => key !== r.id);
                if (!Object.keys(rule.targets).length && !group?.rooms.length) {
                  if (rule === this.config.vacation) delete this.config.vacation;
                  else rule.enabled = false;
                }
              }
              rooms.splice(this.index, 1);
              this.focusRoom = false;
              this.plan = 0;
            },
          ),
        deleteIcon,
      ],
    ]);
    const pending = this.dirtyTabs.has(1) &&
      JSON.stringify(this.saved.rooms.find((room) => room.id === r.id)) !== JSON.stringify(r);
    const subtitle = el("small");
    const heading = this.roomHeading(r, this.roomChoices(), null, subtitle);
    const mark = heading.querySelector(".room-symbol");
    this.updateHeading = () => {
      const status = this.status[r.id];
      subtitle.classList.toggle("paused", pending || status?.enabled === false || !!status?.manual);
      subtitle.textContent = pending ? "Modifications non enregistrées" : pilotState(status);
      mark.style.setProperty("--room-color", temperatureColor(r.strategy, status?.target));
    };
    this.updateHeading();
    return el(
      "ha-card",
      "sheet-top room-settings",
      heading,
      el("div", "sheet-actions", options),
    );
  }
  watchLearning(signal, roomId, receive, failed) {
    const request = { type: "climate_manager/learning" };
    if (roomId) request.room_id = roomId;
    else request.compact = true;
    this.ha.connection.subscribeMessage((results) => {
      if (!signal.aborted) receive(results);
    }, request).then((stop) => {
      if (signal.aborted) stop();
      else signal.addEventListener("abort", () => stop(), { once: true });
    }).catch(() => { if (!signal.aborted) failed(); });
  }
  roomEditor(r) {
    const common = this.config.common_rules.filter((rule) =>
      rule.enabled !== false && Object.hasOwn(rule.targets, r.id));
    const profiles = Object.entries(r.profiles).map(([id, value]) => {
      const [glyph, color] = profileTheme(value.name, value);
      const uses = this.profileUses(r, id).join(" · ") || "Non utilisé";
      const item = button(
        el("span", "profile-content", el("span", "profile-title", value.name),
          el("strong", "setpoint-value", temp(value.temperature), toleranceLabel(value))),
        () => this.leaveDrawer(() => this.editProfile(r, id)), symbol(glyph, color),
      );
      item.className = "profile";
      item.variant = "neutral";
      item.style.setProperty("--accent", color);
      item.title = value.name + " · " + uses;
      item.accessibleLabel = value.name + " · " + profileTemp(value) + " · " + uses;
      return item;
    });
    const longNames = Object.values(r.profiles).some((value) => value.name.length > 9);
    const n = r.contacts.length;
    const device = this.ha.states[r.climate]?.attributes.friendly_name || r.climate;
    const anticipation = [
      r.preheat && "Chauffe anticipée jusqu’à " + (r.preheat_max ?? 2).toLocaleString("fr-FR") + " h",
      r.prestop && "Baisse anticipée",
    ].filter(Boolean).join(" · ") || "Anticipation désactivée";
    const rules = el("ha-card", "room-rules",
      el("div", "sheet-title", el("h2", "", "Règles"),
        iconButton("Ajouter une règle", "plus", () => this.ruleEditor(r))),
      this.ruleList(r),
      r.rules.length > 1 ? note("La première règle applicable l’emporte.") : null,
      common.length ? el("ha-list-nav", r.rules.length ? "common-link" : "", listEntry(
        symbol("mdi:home-thermometer-outline"), "Règles communes",
        common.map((rule) => rule.nom).join(" · "), () => this.navigate(3),
      )) : null,
      !r.rules.length && !common.length ? note("Aucune règle pour cette pièce.") : null,
    );
    const sheet = grid(
      el("ha-card", "profiles",
        el("div", "sheet-title", el("h2", "", "Profils"), iconButton("Créer un profil", "plus", () => this.editProfile(r))),
        el("div", longNames ? "profile-tiles long" : "profile-tiles", ...profiles),
      ),
      this.planning(r),
      el("div", "sheet-side", rules,
        el("ha-card", "room-controls",
          el("div", "sheet-title", el("h2", "", "Réglages de la pièce")),
          el("ha-list-nav", "",
            listEntry(symbol("mdi:tune-variant"), "Pilotage", device + " · " + anticipation, () => this.pilot(r)),
            listEntry(
              symbol("mdi:thermometer-water"), "Mesures",
              probes(r).length > 1 || r.send_temperature
                ? probes(r).length + (probes(r).length > 1 ? " sondes" : " sonde") +
                  (r.send_temperature ? " · " + r.temperature_outputs.length + (r.temperature_outputs.length > 1 ? " vannes" : " vanne") : "")
                : [r.temperature_sensor, r.humidity_sensor].filter(Boolean).map(
                (id) => this.ha.states[id]?.attributes.friendly_name || id,
              ).join(" · ") || "Détection automatique",
              () => this.measurements(r),
            ),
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
    const planner = el("ha-card", "planner schedule", this.planHeader(r, p));
    if (this.plan) {
      const count = p.conditions.length;
      const summary = count === 1 ? p.conditions[0]?.alias || "1 condition" : count + " conditions";
      const edit = button(summary + " · Modifier la variante", () => this.variant(r, p), "mdi:tune-variant");
      edit.classList.add("plan-conditions");
      planner.append(edit);
    }
    planner.append(this.calendar(r, p));
    return planner;
  }
  planHeader(r, p) {
    const others = this.config.rooms.filter((o) => o !== r);
    const trigger = button(p.name, null, "mdi:calendar-month");
    trigger.title = p.name;
    trigger.append(icon("mdi:chevron-down", "end"));
    const picker = dropdown(trigger, [
      ...r.plans.map((plan, i) => [
        plan.name,
        () => this.navigate(1, this.index, { plan: i }),
        i === this.plan ? "mdi:check" : "mdi:calendar-month",
      ]),
      ["Ajouter une variante", () => this.variant(r), "mdi:plus"],
    ]);
    picker.classList.add("plan-menu");
    const options = [];
    if (others.length)
      options.push([
        "Reprendre une semaine",
        () => this.leaveDrawer(() => this.copyWeek(r, p, others)),
        "mdi:content-copy",
      ]);
    if (this.plan)
      options.push(
        ["Modifier la variante", () => this.variant(r, p), "mdi:pencil-outline"],
        [
          "Supprimer la variante",
          () =>
            this.confirmDelete(
              "Supprimer la variante " + p.name + " ?",
              "Ses conditions et ses créneaux seront retirés du brouillon.",
              () => {
                r.plans.splice(this.plan, 1);
                this.plan = 0;
              },
            ),
          deleteIcon,
        ],
      );
    return el("div", "sheet-title schedule-top",
      el("h2", "", "Planning"), picker,
      options.length ? dropdown(iconButton("Options du planning", "dots-vertical"), options) : null,
    );
  }
  dayButton(i, content, action, selected) {
    const b = button(content, action, "mdi:calendar-today");
    b.accessibleLabel = days[i];
    b.variant = "neutral";
    b.ariaPressed = selected;
    b.classList.toggle("selected", selected);
    return b;
  }
  calendar(r, p) {
    const grouped = this.groupDays ?? this.narrow;
    const label = grouped ? "Voir les 7 jours" : "Regrouper les jours";
    const toggle = button(el("span", "", el("span", "full", label),
      el("span", "short", grouped ? "7 jours" : "Grouper")), () => {
      this.leaveDrawer(() => {
        this.groupDays = !grouped;
        this.render();
        const next = this.main.querySelector(".week-toggle");
        requestAnimationFrame(() => { if (next.isConnected) next.focus({ preventScroll: true }); });
      });
    }, grouped ? "mdi:unfold-more-horizontal" : "mdi:unfold-less-horizontal");
    toggle.className = "week-toggle";
    toggle.title = toggle.accessibleLabel = label;
    toggle.ariaExpanded = !grouped;
    const selected = this.day ?? this.today().day;
    const rows = dayGroups(p.week, grouped).map((group) => {
      const track = dayTrack(r, dayIntervals(p.week[group[0]]));
      const b = button(track, () => this.dayEditor(r, p, group), el("span", "day-label", dayLabel(group, true)));
      b.append(icon("mdi:chevron-right", "end"));
      b.title = [dayLabel(group), ...[...track.children].map((s) => s.title)].join(" · ");
      b.accessibleLabel = dayLabel(group);
      b.classList.toggle("selected", group.includes(selected));
      b.variant = "neutral";
      return b;
    });
    return el("div", "calendar", el("div", "week", scale(), ...rows), toggle);
  }
  dayEditor(r, p, group) {
    const intervals = dayIntervals(p.week[group[0]]);
    const copy = group.length < days.length
      ? iconButton("Copier la journée", "content-copy", () => this.leaveDrawer(() => this.copyDay(p, group)))
      : null;
    const context = () => note(r.name + " · " + p.name + " · " + dayLabel(group) +
      (group.length > 1 ? " · Les " + group.length + " jours seront modifiés ensemble." : ""));
    const edit = (s) => this.slotEditor(r, p, group, s, copy, context);
    if (intervals.length === 1 && intervals[0].target !== undefined) return edit(intervals[0]);
    const gap = intervals.find((s) => s.target === undefined);
    const fields = () => [
      context(),
      el("div", "slot-preview", dayTrack(r, intervals), scale()),
      el("ha-list-nav", "day-slots", ...intervals.map((s) => {
        const { label, degrees, color } = slotInfo(r, s.target);
        const mark = symbol(profileTheme(label, r.profiles[s.target])[0], color);
        const entry = listEntry(mark, intervalLabel(s), label, () => edit(s),
          degrees == null ? null : el("span", "slot-temp", temp(degrees)));
        if (s.target === undefined) {
          mark.classList.add("free");
          entry.classList.add("free-slot");
        }
        return entry;
      })),
      gap ? button("Ajouter un créneau", () => edit(gap), "mdi:plus") : note("Sélectionnez un créneau pour le modifier ou le diviser."),
    ];
    this.openDetail(dayLabel(group), fields, null, { expanded: true, headerAction: copy });
  }
  slotEditor(r, p, group, original, copy, context) {
    const slots = p.week[group[0]];
    const assign = (values) => {
      for (const day of group) p.week[day] = structuredClone(values);
    };
    const creating = original.target === undefined;
    const edit = new SlotEdit(slots, original, firstProfile(r));
    const { slot } = edit;
    const fields = () => {
      const timeline = el("div", "slot-preview");
      const summary = el("div", "changes");
      summary.ariaLive = "polite";
      const update = () => {
        const { day: preview, changes } = edit.project();
        if (changes && !this.conflict) this.notice.hidden = true;
        // An empty temperature is transient while editing the numeric field.
        const ready = changes?.every((s) => s.target !== "");
        timeline.replaceChildren(dayTrack(r, ready ? preview : slots), scale(), summary);
        summary.replaceChildren();
        if (!ready || changes.length === 1) return;
        for (const s of changes) {
          const { label, degrees } = slotInfo(r, s.target);
          summary.append(el("div", "", intervalLabel(s) + " · " + label + " · " + temp(degrees)));
        }
      };
      update();
      if (edit.split)
        return [
          context(),
          timeline,
          timeField("Heure de séparation", edit.split.at, (v) => {
            edit.split.at = v;
            update();
          }),
          this.target(r, edit.split.target, (v) => {
            edit.split.target = v;
            update();
          }, "Seconde plage"),
        ];

      const link = (label, key) => this.selector(label, { boolean: {} }, edit[key], (value) => {
        edit[key] = value;
        update();
      });
      const links = [];
      if (edit.previous) links.push(link("Ajuster aussi la fin du créneau précédent", "moveStart"));
      if (edit.next) links.push(link("Ajuster aussi le début du créneau suivant", "moveEnd"));
      return [
        context(),
        timeline,
        el(
          "div",
          "times",
          timeField("Début", slot.start, (v) => {
            slot.start = v;
            update();
          }),
          timeField("Fin", slot.end, (v) => {
            slot.end = v;
            update();
          }, true),
        ),
        ...links,
        this.target(r, slot.target, (v) => {
          slot.target = v;
          update();
        }),
        creating
          ? note("Sur une plage libre, sans règle applicable, le thermostat conserve sa consigne.")
          : row(
              button("Diviser", () => {
                if (!this.valid()) return;
                const { error } = edit.project();
                if (error) return this.message(error);
                if (slot.end - slot.start < 2)
                  return this.message("Plage trop courte pour être divisée.");
                edit.divide();
                this.changed();
                this.detail.title = "Diviser le créneau";
                this.drawer.setTitle(this.detail.title);
                this.render();
              }, "mdi:call-split"),
              button(
                "Supprimer",
                () => {
                  assign(slots.filter((s) => s !== original));
                  this.closeDetail({ removed: true });
                },
                deleteIcon,
              ),
            ),
      ];
    };
    this.openDetail(creating ? "Ajouter un créneau" : "Modifier le créneau", fields, () => {
      const result = edit.project();
      if (result.error) return result.error;
      assign(result.day);
    }, { expanded: true, headerAction: copy });
  }
  copyDay(p, group) {
    const selected = new Set();
    const update = () => {
      buttons.forEach((b, i) => {
        b.classList.toggle("selected", selected.has(i));
        b.ariaPressed = selected.has(i);
      });
      this.changed();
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
      b.disabled = group.includes(i);
      return b;
    });
    const preset = (weekend) => {
      selected.clear();
      days.forEach((_, i) => {
        if (!group.includes(i) && (weekend ? i >= 5 : i < 5)) selected.add(i);
      });
      update();
    };
    this.openDetail("Copier la journée", () => [
      note(dayLabel(group) + " · Les créneaux des jours sélectionnés seront remplacés dans le brouillon."),
      row(
        button("Lun. – ven.", () => preset(false), "mdi:briefcase-outline"),
        button("Week-end", () => preset(true), "mdi:sofa-outline"),
      ),
      el("div", "weekdays", ...buttons),
    ], () => {
      for (const i of selected) p.week[i] = structuredClone(p.week[group[0]]);
    });
  }
  copyWeek(r, p, others) {
    let week;
    const warning = alertBox("", "warning");
    warning.role = "status";
    const update = (source) => {
      const result = prepareWeek(source, r);
      week = result.week;
      warning.hidden = !!week;
      warning.replaceChildren();
      if (!week) warning.append(
        "Profils à créer dans « " + r.name + " » avant la copie",
        el("ul", "", ...result.missing.map((name) => el("li", "", name))),
      );
    };
    const choice = this.pick(
      "Pièce source",
      "",
      others.map((o) => [o.id, o.name]),
      (id) => update(others.find((o) => o.id === id)),
    );
    warning.hidden = true;
    this.openDetail("Reprendre une semaine", () => [
      note("La semaine standard de la pièce source remplacera « " + p.name +
        " ». Les profils gardent leurs températures locales. Les températures fixes de la semaine source sont copiées."),
      el("div", "copy-week", choice, warning),
    ], () => {
      if (week) p.week = week;
    });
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
    return this.request(async (token) => {
      const { yaml } = await this.call("export");
      if (this.session !== token) return;
      const link = el("a");
      link.download = "climate-manager.yaml";
      link.href = URL.createObjectURL(new Blob([yaml], { type: "application/yaml" }));
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    });
  }
  canImport(token, revision) {
    if (!token || token !== this.session) return false;
    if (this.conflict || this.revision !== revision || token.pending?.revision > revision) {
      this.showConflict();
      return false;
    }
    if (this.dirty || this.detail) {
      this.message("Enregistrez vos modifications ou rechargez la page avant l’import.");
      return false;
    }
    return true;
  }
  importYaml(file, token = this.session, base = this.revision) {
    if (!file || !this.canImport(token, base)) return;
    return this.request(async () => {
      if (file.size > 1024 * 1024) throw new Error("Le fichier YAML dépasse 1 Mio.");
      const yaml = await file.text();
      if (!this.canImport(token, base)) return;
      const { config, revision } = await this.call("import", { yaml });
      if (!this.canImport(token, base) || !this.canImport(token, revision)) return;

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
          note("Règles communes · " + config.common_rules.length),
          config.vacation ? note("Retour de vacances · " + config.vacation.return_entity) : null,
          note("Température extérieure · " + (config.outdoor_temperature_sensor || "Non définie")),
          config.solar_irradiance_sensor ? note("Rayonnement solaire · " + config.solar_irradiance_sensor) : null,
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
        "Importer le YAML ?",
        "« Enregistrer » remplacera les réglages de la maison et de toutes les pièces.",
        ["Charger le brouillon", "mdi:upload"],
        () => {
          if (!this.canImport(token, revision)) return;
          this.request(async () => {
            const current = await this.call("get");
            if (!this.canImport(token, revision) || !this.canImport(token, current.revision)) return;
            this.edit(() => {
              this.config = config;
              this.index = this.plan = 0;
              this.day = null;
              this.tab = config.rooms.length ? 1 : 3;
              this.focusRoom = !!config.rooms.length;
              this.page.scrollTop = 0;
            });
          });
        },
        summary,
      );
    });
  }
  configuration() {
    const c = this.config;
    const outdoor = "outdoor_temperature_sensor";
    const solar = "solar_irradiance_sensor";
    const file = el("input");
    file.type = "file";
    file.hidden = true;
    file.accept = ".yaml,.yml";
    let session, revision;
    file.onchange = () => {
      this.importYaml(file.files[0], session, revision);
      file.value = "";
    };
    const download = button("Exporter YAML", () => this.exportYaml(), "mdi:download", "accent");
    const upload = button("Importer YAML", () => this.leaveDrawer(() => {
      session = this.session;
      revision = this.revision;
      if (this.canImport(session, revision)) file.click();
    }), "mdi:upload");
    this.main.append(
      el("ha-card", "common-rules",
        row(el("h2", "spacer", "Règles communes"),
          c.rooms.length ? iconButton("Ajouter une règle commune", "plus", () => this.ruleEditor(null)) : null),
        this.ruleList(null),
        note(c.rooms.length
          ? "La première règle applicable modifie le planning des pièces choisies. Les règles de chaque pièce restent prioritaires."
          : "Ajoutez une pièce pour créer une règle commune."),
      ),
      ...(c.rooms.length ? [el("ha-card", "vacation",
        el("ha-list-nav", "", listEntry(
          symbol("mdi:palm-tree", "var(--primary-color)"), "Configurer le mode vacances",
          c.vacation ? this.commonSummary(c.vacation) + " · " +
            (c.vacation.advance === "auto" ? "Anticipation automatique" : "Avance de " + c.vacation.advance + " min")
            : "Profils pendant l’absence et reprise du planning",
          () => this.vacationEditor(),
        )),
      )] : []),
      card(
        "Apprentissage thermique",
        this.form(
          [sensorField(outdoor, "Température extérieure"),
            sensorField(solar, "Rayonnement solaire", "irradiance")],
          { [outdoor]: c[outdoor], [solar]: c[solar] },
          (data) => {
            for (const key of [outdoor, solar]) {
              if (data[key]) c[key] = data[key];
              else delete c[key];
            }
          },
          null, // This form always belongs to Configuration, even with a rule drawer open.
        ),
        note("La température extérieure affine les prévisions de chauffe et de refroidissement. Elle est nécessaire pour anticiper les baisses de consigne."),
        note("Le rayonnement solaire instantané (W/m²) permet d’apprendre l’effet du soleil dans chaque pièce à partir des 14 derniers jours disponibles."),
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

// HA can reconnect in a tab where the previous custom element is still registered.
// The integration uses the versioned directory name as the element name.
const panelName = new URL(import.meta.url).pathname.split("/").at(-2);
if (!customElements.get(panelName)) customElements.define(panelName, ClimateManagerPanel);
