// Loaded only in the Analysis tab. Recorder owns both retention and live updates.
const DAY = 86400000;
const dayOffset = (date, n) => new Date(Date.parse(date) + n * DAY).toISOString().slice(0, 10);
const known = (state) => state && !["unknown", "unavailable"].includes(state.s);
const numeric = (value) =>
  value !== null && value !== "" && Number.isFinite(Number(value)) ? Number(value) : null;
const setpoint = (s) => (s.manual || s.source === "disabled" ? s.actual : s.target);

// Find the first instant of the HA calendar date. A day can last 23 or 25 hours.
function midnight(date, localDate) {
  let lo = Date.parse(date) / 60000 - 1440,
    hi = lo + 2880;
  while (lo < hi) {
    const mid = Math.floor((lo + hi) / 2);
    if (localDate(new Date(mid * 60000)) < date) lo = mid + 1;
    else hi = mid;
  }
  return lo * 60000;
}

function indexAt(points, at) {
  let lo = 0,
    hi = points.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid][0] <= at) lo = mid + 1;
    else hi = mid;
  }
  return lo - 1;
}

// Recorder includes acknowledgements and other attribute updates. Only group
// the journal, so the chart can still inspect the exact state at any instant.
function journalEvents(snapshots) {
  const events = [];
  const fields = ["source", "plan", "profile", "profile_name", "rule", "strategy",
    "base_target", "correction", "correction_reason", "target", "contact"];
  const fault = (s) => s.fault === false ? null : (s.error ?? null);
  const sameDecision = (a, b) => fields.every((key) => (a[key] ?? null) === (b[key] ?? null));
  for (const point of snapshots) {
    const [t, s] = point;
    const passive = s.manual || s.source === "disabled";
    let previous = events.at(-1);
    // At startup a restored thermostat may briefly lack a setpoint. Keep
    // unresolved gaps, prolonged outages and unrelated faults visible.
    if (passive && s.actual != null && previous && t - previous[0] <= 120000) {
      const last = previous[1];
      if (last.actual == null && sameDecision(s, last) &&
          (!fault(last) || last.error === "Thermostat ou consigne indisponible")) {
        events.pop();
        previous = events.at(-1);
      }
    }
    const prior = previous?.[1];
    if (!prior || !sameDecision(s, prior) ||
        (passive && s.actual !== prior.actual) || fault(s) !== fault(prior)) {
      events.push(point);
    }
  }
  return events;
}

// HA creates the ECharts canvas before applying the chart options. Refresh its
// pixel density locally, keeping the native layout and pointer coordinates.
function sharpenChart(element) {
  const chart = element.chart;
  const painter = chart?.getZr?.()?.painter;
  const ratio = Math.max(2, Math.ceil(window.devicePixelRatio || 1));
  if (!painter?.eachBuiltinLayer || !painter.refresh || !Number.isFinite(painter.dpr) ||
      painter.dpr === ratio) return;
  const layers = [];
  painter.eachBuiltinLayer((layer) => layers.push(layer));
  if (layers.some((layer) => !layer.resize || !layer.initContext)) return;
  painter.dpr = ratio;
  for (const layer of layers) {
    layer.dpr = ratio;
    layer.resize(chart.getWidth(), chart.getHeight());
    layer.initContext();
  }
  painter.refresh(true);
}

const css = `
.inspection .explanation>.muted{margin:0 15px 13px}
.heat-view .tools{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:0 6px;padding:0 4px 6px}
.heat-view .tools ha-dropdown{display:block;width:fit-content;max-width:100%}
.heat-view .tools ha-dropdown ha-button{display:block}
.heat-view .tools ha-dropdown ha-button::part(base){font-size:19px;padding-inline:0;justify-content:start}
.heat-view .tools .weekdays{width:auto;grid-template-columns:repeat(3,60px);grid-column:2;grid-row:1/3;background:var(--secondary-background-color);border-radius:11px;padding:2px}
.heat-view .weekdays ha-button::part(base){font-size:14px}
.heat-view .tools .weekdays ha-icon,.heat-view .tools ha-button::part(start){display:none}
.heat-view .heat-row,.heat-view .compare-grid{display:grid;grid-template-columns:max(180px,24%) 44px minmax(0,1fr) 116px 18px;column-gap:6px}
.heat-view .compare-grid{padding:6px 0}
.heat-view .compare-grid:not(.axis){min-height:56px}
.heat-view .heat-row>.comparison-row{grid-area:1/1/2/-1}
.heat-view .comparison-row::part(base){gap:0;border-width:0}
.heat-view .comparison-row::part(label){padding:0}
.heat-view .heat-track,.heat-view .scale{grid-column:3}
.heat-view .room-name{min-height:44px}
.heat-view .learning-status{grid-area:1/2;z-index:1;place-self:center;--ha-icon-button-size:44px;width:44px;height:44px;--mdc-icon-size:20px;color:var(--secondary-text-color)}
.heat-view ha-tooltip{--max-width:min(280px,100vw - 24px)}
.heat-view ha-tooltip strong{display:block;font-weight:500}
.heat-view ha-tooltip span{display:block;margin-top:4px;font-weight:400}
.heat-view .room-symbol{border-radius:50%;background:color-mix(in srgb,var(--primary-color) 12%,transparent);color:var(--primary-color)}
.heat-view .legend{justify-content:center;padding-inline:0}
.learning-total{font-size:14px;color:var(--secondary-text-color)}
.learning-total strong{font-weight:500;white-space:nowrap}
.thermal .learning-status{display:flex;gap:5px;align-items:center;line-height:1.4;margin-top:2px}
.learning-status ha-icon{flex:none}
.learning-status.ready,.learning-total .ready{color:color-mix(in srgb,var(--success-color) 65%,var(--primary-text-color))}
.learning-status.warning{color:var(--error-color)}
.learning-status.collecting{color:color-mix(in srgb,var(--orange-color,#ff9800) 61%,var(--primary-text-color))}
.heat-view .totals{display:flex;justify-content:end;align-items:center;gap:8px;white-space:nowrap}
.heat-view .totals strong{font-weight:500}
.heat-view .totals small{text-align:right;min-width:42px}
.heat-view .heat-track{display:flex;border-radius:6px;overflow:hidden;height:18px;color:var(--secondary-text-color);font-size:13px}
.heat-view .heat-track>span{flex:none}
.heat-view .heating{background:#db7437}
.heat-view .resting{background:color-mix(in srgb,var(--primary-text-color) 9%,var(--card-background-color))}
.heat-view .unknown{background:repeating-linear-gradient(120deg,transparent 0 4px,var(--secondary-text-color) 4px 5px)}
.heat-view>.muted{text-align:right;padding:4px 6px}
@container(max-width:665px){
 .heat-view .heat-row,.heat-view .compare-grid{grid-template-columns:minmax(0,1fr) 44px 102px 16px;column-gap:2px}
 .heat-view .compare-grid:not(.axis){padding:3px 0 11px;row-gap:2px}
 .heat-view .learning-status{align-self:start;margin-top:4px}
 .heat-view .room-symbol{width:32px;height:32px;--mdc-icon-size:19px}
 .heat-view .room-label{font-size:14px}
 .heat-view .heat-track{grid-column:1/-1;grid-row:2;height:15px}
 .heat-view .totals{grid-column:3;font-size:14px;gap:4px}
 .heat-view .compare-grid.axis .totals{display:none}
 .heat-view>.muted{text-align:start;padding-inline:0}
 .heat-view .scale{grid-column:1/-1;font-size:12px}
 .heat-view .tools{padding-inline:0}
 .heat-view .tools .weekdays{grid-row:1;grid-template-columns:repeat(3,44px);gap:0}
 .heat-view .tools ha-dropdown ha-button::part(base){font-size:16px;gap:2px}
 .learning-total{grid-column:1/-1;font-size:13px;margin-top:4px}
}
@container(max-width:325px){
 .heat-view .room-symbol{display:none}
 .heat-view .tools ha-dropdown ha-button::part(base){font-size:15px}
}

.room-analysis{display:grid;align-items:start;gap:12px}
.room-analysis .thermal{container-type:inline-size;gap:8px;font-variant-numeric:tabular-nums}
@container(min-width:940px){
 .room-analysis{grid-template-columns:minmax(0,1fr) 336px;grid-template-rows:auto auto 1fr;row-gap:0}
 .room-analysis .thermal{grid-column:2;grid-row:1/-1;padding:16px}
 .room-analysis .analysis-body{margin-top:12px}
}
.thermal details{border-top:1px solid var(--divider-color)}
.thermal summary,.thermal-overview,.thermal-metrics,.thermal-body,.thermal-recent{display:grid;align-items:center;gap:12px}
.thermal summary{cursor:pointer;list-style:none}
.thermal-room>summary{grid-template-columns:1fr auto;padding:10px 0 0;gap:10px;min-height:44px}
.thermal-room[open]>summary{padding-bottom:14px}
.thermal-room>summary>.muted{grid-column:1/-1}
.thermal-room .learning-status{font-size:15px;font-weight:500;--mdc-icon-size:18px}
.thermal summary::-webkit-details-marker{display:none}
.thermal-toggle,.thermal-cycle ha-icon,.thermal-extra summary{color:var(--primary-color)}
.thermal-toggle{display:flex;align-items:center;gap:6px;font-size:14px;font-weight:500;--mdc-icon-size:20px}
.thermal-room[open] .thermal-toggle ha-icon,.thermal-cycle[open]>summary ha-icon,.thermal-extra[open]>summary ha-icon{transform:rotate(180deg)}
.thermal small:not(.learning-status),.thermal strong{display:block}
.thermal strong{font-weight:500;line-height:1.5}
.thermal-live{grid-column:1/-1;display:grid;grid-template-columns:1fr 1fr;gap:6px 12px;padding:10px 12px;border-radius:10px;background:color-mix(in srgb,var(--orange-color,#ff9800) 9%,transparent)}
.thermal-live>span:first-child{grid-column:1/-1;display:flex;align-items:center;justify-content:space-between;font-size:14px;font-weight:500}
.thermal-live>span:last-child{text-align:end}
.thermal-live .thermal-stat strong{font-size:18px}
.thermal-extra summary{grid-template-columns:1fr auto;min-height:44px;font-size:14px;--mdc-icon-size:20px}
.thermal-overview{grid-column:1/-1;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));align-items:start}
.thermal-overview:empty{display:none}
.thermal-overview .thermal-stat{display:flex;flex-direction:column;gap:2px}
.thermal-body{padding-bottom:8px;gap:14px}
.thermal-body>ha-button{justify-self:end}
.thermal-counts{display:grid;grid-template-columns:1fr 1fr minmax(max-content,1fr);text-align:center;padding:10px 0;border-radius:10px;background:color-mix(in srgb,var(--primary-text-color) 5%,transparent)}
.thermal-counts>span{padding:0 6px}
.thermal-counts>span+span{border-inline-start:1px solid var(--divider-color)}
.thermal-counts strong{font-size:18px}
.thermal-groups{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,290px),1fr));align-items:start;gap:14px 28px}
.thermal-groups:empty{display:none}
.thermal-metrics{gap:4px}
.thermal-metrics .thermal-stat{display:flex;align-items:baseline;justify-content:space-between;gap:10px}
.thermal-metrics .thermal-stat strong{flex:none;text-align:end}
.thermal-metrics h3,.thermal-recent h3{font-weight:500}
.thermal-recent{gap:0}
.thermal-comfort{display:grid;gap:8px}
.comfort-row{display:grid;gap:3px;padding:8px 0;border-top:1px solid var(--divider-color)}
.comfort-row>div{display:flex;flex-wrap:wrap;justify-content:space-between;gap:4px 14px}
.comfort-row>div span{color:var(--primary-color);font-weight:500}
.thermal-recent>.muted{margin:4px 0 8px}
.thermal-cycle>summary{grid-template-columns:auto 1fr auto auto;min-height:44px;--mdc-icon-size:20px}
.thermal-cycle[open]{padding-bottom:10px}
.thermal small.thermal-meta,.thermal small.thermal-flow{display:flex;flex-wrap:wrap;gap:2px 20px}
.thermal-estimates{color:var(--primary-text-color);font-weight:500}
.thermal-bar{position:relative;display:block;background:var(--divider-color);height:8px;border-radius:4px}
.thermal-bar span{display:block;background:#db7437;height:100%;border-radius:4px}
.thermal-bar i{position:absolute;top:-4px;height:16px;border-inline-start:2px dashed var(--primary-text-color)}
@container(max-width:760px){
 .thermal-overview{grid-template-columns:1fr;gap:6px}
 .thermal-overview .thermal-stat{flex-direction:row;align-items:baseline;justify-content:space-between;gap:10px}
 .thermal-overview small{font-size:14px}
 .thermal-overview strong{flex:none;max-width:52%;text-align:end}
 .thermal-cycle summary{font-size:14px;column-gap:8px}
}
.inspection{container-type:inline-size}
.inspection .history{padding:0 12px 10px;gap:0}
.inspection .sheet-top{padding:6px 0;gap:6px}
.inspection .dates,.inspection .event-selector,.inspection .detail-heading,.inspection .proof,.inspection .basis,.inspection .outcome{display:flex;align-items:center;gap:6px}
.inspection .dates{margin-left:auto;--ha-icon-button-size:44px}
.inspection .dates ha-selector{width:172px;min-width:0}
.inspection .dates ha-icon-button,.inspection .event-selector{color:var(--primary-color)}
.inspection .keys{display:flex;align-items:center;flex-wrap:wrap;gap:4px;border-top:1px solid var(--divider-color)}
.inspection .keys ha-button::part(base){padding:8px 12px;color:var(--primary-text-color);font-size:13px;font-variant-numeric:tabular-nums}
.inspection .keys .muted-series{opacity:.55;text-decoration:line-through}
.inspection .short-temp{display:none}
.inspection .key{color:var(--series);--mdc-icon-size:18px}
.inspection .key.target{border-bottom:2px dashed currentColor}
.inspection .history ha-chart-base{display:block;width:100%}
.inspection .history .muted{margin:8px 0}
.inspection .analysis-body{display:grid;grid-template-columns: minmax(0,.92fr) minmax(0,1.08fr);align-items:start;gap:12px}
.inspection .analysis-body ha-card{gap:0;padding:0;overflow:hidden}
.inspection .journal{--ha-row-item-padding-inline:12px;--ha-row-item-padding-block:8px;--ha-row-item-gap:9px}
.inspection .journal .room-symbol{width:29px;height:29px;--mdc-icon-size:17px}
.inspection .journal time{margin-right:8px}
.inspection .journal time,.inspection .amount{font-variant-numeric:tabular-nums;font-weight:500;white-space:nowrap;align-self:center}
.inspection .journal time{font-size:13px}
.inspection ha-list-item-button.current{background:color-mix(in srgb,var(--primary-color) 13%,transparent)}
.inspection .detail-heading{padding:13px 15px;justify-content:space-between;min-height:53px;flex-wrap:wrap}
.inspection .detail-heading h2{font-size:17px}
.inspection .detail-heading .paging{display:flex;align-items:center;--ha-icon-button-size:40px}
.inspection .detail-heading:has(.paging){padding-block:5px}
.inspection .event-selector{display:none;--ha-icon-button-size:44px;justify-content:space-between;background:color-mix(in srgb,var(--primary-color) 11%,transparent)}
.inspection .event-selector ha-button::part(base){height:auto;min-height:44px;padding-inline:10px}
.inspection .basis{padding:0 15px 13px;gap:10px}
.inspection .basis .room-symbol{width:32px;height:32px;--mdc-icon-size:18px}
.inspection .basis .muted{margin-top:3px}
.inspection .checks{padding:10px 15px;border-top:1px solid var(--divider-color)}
.inspection .checks h3{margin:2px 0 4px;color:var(--secondary-text-color);font-size:13px}
.inspection .rule-button{width:100%;display:block}
.inspection .rule-button::part(base){width:100%;padding:8px 10px;border-radius:12px;text-align:left}
.inspection .rule-button::part(label){flex:1;color:var(--primary-text-color)}
.inspection .rule-button .priority{font-size:12px}
.inspection .rule-button ha-icon{--mdc-icon-size:18px;color:var(--secondary-text-color)}
.inspection .matched,.inspection .pass{color:var(--success-color)}
.inspection .matched{background:color-mix(in srgb,var(--success-color) 10%,transparent);padding:3px 8px;border-radius:14px}
.inspection .rule-info{border-inline-start:1px solid var(--divider-color);margin:0 0 7px 11px;padding-left:17px;display:grid;gap:7px;font-size:13px}
.inspection .outcome{--mdc-icon-size:17px;gap:8px}
.inspection .outcome ha-icon,.inspection .proof ha-icon{flex:none}
.inspection .skipped{color:var(--secondary-text-color)}
.inspection .proof{border-top:1px solid var(--divider-color);padding:12px 15px;font-size:13px;gap:9px;--mdc-icon-size:19px}
.inspection .proof .amount{font-size:15px}
.inspection .issue{color:var(--warning-color)}
@container(max-width:690px){
 .inspection .analysis-body{grid-template-columns:1fr}
 .inspection .journal,.inspection .detail-at{display:none}
 .inspection .event-selector{display:flex}
 .inspection .keys{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));column-gap:5px}
 .inspection .keys ha-button::part(base){width:100%;justify-content:start;padding:7px 9px;gap:5px}
 .inspection .history{padding-inline:9px}
 .inspection .dates{gap:0}
 .inspection .sheet-picker ha-button::part(base){font-size:17px;min-height:44px}
}
@container(max-width:395px){
 .inspection .sheet-top{gap:0}
 .inspection .rule-info{margin-left:3px;padding-left:10px}
 .inspection .key{--mdc-icon-size:16px}
 .inspection .long-temp{display:none}
 .inspection .short-temp{display:inline}
 .inspection .keys ha-button::part(base){font-size:12px}
}
@container(max-width:335px){.inspection .keys ha-button::part(label){line-height:1.35}.inspection .sheet-picker ha-button::part(base){font-size:15px}.inspection .dates{max-width:100%;margin-inline-start:auto}}
`;

function durationLabel(ms) {
  const minutes = Math.round(ms / 60000);
  return Math.floor(minutes / 60) + " h " + String(minutes % 60).padStart(2, "0");
}

function streamHistory(panel, signal, ids, start, end, receive, failed) {
  if (!ids.length) return;
  panel.ha.connection
    .subscribeMessage(receive, {
      type: "history/stream",
      entity_ids: ids,
      start_time: new Date(start).toISOString(),
      ...(end ? { end_time: new Date(end).toISOString() } : {}),
      significant_changes_only: false,
    })
    .then((unsubscribe) => {
      if (signal.aborted) unsubscribe();
      else signal.addEventListener("abort", () => unsubscribe(), { once: true });
    })
    .catch(() => { if (!signal.aborted) failed(); });
}

// Merge adjacent actions, retaining gaps instead of counting them as idle time.
function heatWindow(samples, start, end) {
  const spans = [];
  let from = start, value = null, knownMs = 0, heatedMs = 0;
  const append = (until) => {
    if (until <= from) return;
    if (value !== null) knownMs += until - from;
    if (value === 1) heatedMs += until - from;
    spans.push({ from, until, value });
    from = until;
  };
  for (const [t, next] of samples) {
    if (t > end) break;
    if (next === value) continue;
    append(t);
    value = next;
  }
  append(end);
  return { spans, heatedMs, knownMs };
}

// A setpoint may change mid-cycle, independently of the valve's activity.
// Split the fill at those instants. Without a visible setpoint, use the
// activity axis for a small band instead of inventing a temperature.
function heatingAreas(spans, targets, color) {
  const area = (opacity) => ({
    silent: true, label: { show: false }, itemStyle: { color, opacity }, data: [],
  });
  const target = area(0.28);
  const heat = area(0.86);
  for (const { from, until, value } of spans) {
    if (value !== 1) continue;
    let t = from;
    while (t < until) {
      const i = indexAt(targets, t);
      const end = Math.min(until, targets[i + 1]?.[0] ?? until);
      const degrees = targets[i]?.[1];
      const section = degrees == null ? heat : target;
      section.data.push([{ xAxis: t }, { xAxis: end, yAxis: degrees ?? 0.055 }]);
      t = end;
    }
  }
  return { target, heat };
}

// Reaching the minimum alone doesn't guarantee comparable cycles.
function learningStatus(data) {
  const status = (text, glyph, hint, state = "") => ({ text, glyph: "mdi:" + glyph, hint, state });
  if (!data) return status("Indisponible", "alert-circle-outline");
  if (data.loading) return status("Chargement…", "history");
  if (data.slow_heating) {
    const hint = data.slow_heating === "cold_water" ? "Eau peu chaude. Vérifiez le circuit."
      : data.slow_heating === "warm_water" ? "Eau plus chaude que la pièce. Vérifiez la vanne."
      : "Vérifiez le circuit de chauffage et la vanne.";
    return status("Chauffe insuffisante", "alert-outline", hint, "warning");
  }
  if (data.tested) return status("Opérationnel", "check-circle-outline",
    data.observing ? "Prévisions disponibles pour les chauffes comparables." : "Observation en pause.", "ready");
  if (!data.observing)
    return status("En pause", "pause-circle-outline", "Vérifiez le mode Auto, les ouvrants et la sonde.");
  if (!data.count && !data.partials && data.started == null) {
    if (data.peaks || data.rests)
      return status("En cours", "progress-clock", "En attente d’une première montée.", "collecting");
    return status("En attente", "clock-outline", "La consigne doit augmenter en mode Auto.");
  }
  const progress = data.needed ? "Cycles utiles · " + data.usable + "/" + (data.usable + data.needed) : "En cours";
  const last = data.recent.at(-1);
  const hint = data.started != null ? "Montée en cours."
    : last && last.minutes == null && last.end_air == null ? "Consigne non atteinte en 4 h."
    : data.needed ? "Encore au moins " + data.needed +
      (data.needed === 1 ? " cycle comparable." : " cycles comparables.")
    : "En attente de conditions similaires.";
  return status(progress, "progress-clock", hint, "collecting");
}

const skippedReasons = {
  small_gap: "Moins de 0,3 °C à gagner.",
  low_gain: "Hausse inférieure à 0,5 °C avant la baisse de consigne.",
  short_cycle: "Montée de moins de 15 min.",
  insufficient_heat: "Moins de 10 min de chauffe confirmées.",
  short_heat: "Ancien seuil de 20 min de chauffe non atteint.",
  duration: "Durée de chauffe hors limites.",
  gap: "Plus de 45 min entre deux relevés.",
  setpoint: "Consigne modifiée en cours de chauffe.",
  unconfirmed: "Consigne non confirmée par le thermostat.",
  temperature: "Température manquante ou trop ancienne.",
  unavailable: "Données indisponibles.",
  mode: "Thermostat hors mode chauffage.",
  manual: "Passage en mode manuel.",
  disabled: "Pilotage désactivé.",
  fault: "Erreur de pilotage.",
  opening: "Ouverture détectée.",
  water_sensor: "Sonde d’eau modifiée.",
};

function showLearning(panel, host, signal, ui, room) {
  const { el, note, icon, button, temp } = ui;
  const table = el("div", "thermal-table");
  const title = el("h2", "", "Apprentissage thermique");
  const card = el("ha-card", "thermal", title, table);
  host.append(card);
  const number = (n, unit, decimals = 1) => n == null ? "—"
    : n.toLocaleString("fr-FR", { maximumFractionDigits: decimals }) + " " + unit;
  const minutes = (n) => number(n, "min", 0);
  const rate = (n) => number(n, "°C/h", 2);
  const gain = (n) => number(n, "°C", 2);
  const when = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone, day: "2-digit", month: "2-digit",
    hour: "2-digit", minute: "2-digit",
  });
  function stat(label, value, format = String) {
    if (value == null) return null;
    return el("span", "thermal-stat", el("small", "", label), el("strong", "", format(value)));
  }
  const count = (label, n) => el("span", "", el("strong", "", n),
    el("small", "", n > 1 ? label + "s" : label));
  const group = (heading, ...items) => el("section", "thermal-metrics", el("h3", "", heading), ...items);
  const increase = (value) => (value > 0 ? "+" : "") + gain(value);
  function liveRise(stats) {
    if (stats?.speed == null) return null;
    const elapsed = stats.elapsed_minutes;
    return el("span", "thermal-live",
      el("span", "", "Montée en cours", el("small", "",
        elapsed < 60 ? minutes(elapsed) : durationLabel(elapsed * 60000))),
      stat("Gain", stats.gain, increase),
      stat("Vitesse provisoire", stats.speed, rate));
  }
  function heatingInfo(stats) {
    if (!stats) return null;
    const groups = [];
    if (stats.heating_minutes != null && stats.end_air == null) groups.push("Chauffe " + minutes(stats.heating_minutes));
    if (stats.water_mean != null) {
      groups.push("Eau moyenne " + number(stats.water_mean, "°C"));
      if (stats.water_minutes + 0.5 < (stats.heating_minutes ?? stats.minutes)) {
        groups.push("Eau mesurée sur " + minutes(stats.water_minutes));
      }
    }
    if (stats.others_mean != null) {
      groups.push("Autres pièces en chauffe · Moy. " + stats.others_mean.toLocaleString("fr-FR", { maximumFractionDigits: 1 }));
    }
    return groups.length ? el("small", "thermal-flow", ...groups.map((text) => el("span", "", text))) : null;
  }
  const reset = () => panel.dialog(
    "Réinitialiser l’apprentissage de « " + room.name + " » ?",
    "Les observations de cette pièce seront supprimées. Les réglages et l’historique Home Assistant seront conservés.",
    ["Réinitialiser", "mdi:delete-outline"],
    async () => {
      if (signal.aborted) return;
      try {
        await panel.call("reset_learning", { room_id: room.id, revision: panel.revision });
      } catch (e) {
        if (!signal.aborted) panel.message(e.message || "Réinitialisation impossible.");
      }
    },
  );
  function recent(data, expanded) {
    const rows = data.recent;
    if (!rows.length) return null;
    const max = Math.max(1, ...rows.flatMap((r) => [r.minutes || 0, r.estimate || 0]));
    return el("section", "thermal-recent", el("h3", "", "Dernières montées"),
      rows.some((r) => r.estimate != null) ? note("Durée en orange · Prévision en pointillés") : null,
      ...rows.slice().reverse().map((r) => {
        const partial = r.end_air != null;
        const timeout = !partial && r.minutes == null;
        const bar = el("span", "thermal-bar");
        if (r.minutes != null) {
          const fill = el("span");
          fill.style.width = r.minutes / max * 100 + "%";
          bar.append(fill);
        }
        if (r.estimate != null) {
          const marker = el("i");
          marker.style.left = r.estimate / max * 100 + "%";
          bar.append(marker);
        }
        const start = r.started ?? r.time;
        const cycle = el("details", "thermal-cycle",
          el("summary", "", el("span", "", when.format(start * 1000)), bar,
            el("strong", "", partial ? "Partielle" : timeout ? "Non atteinte" : minutes(r.minutes)),
            icon("mdi:chevron-down")),
          el("small", "thermal-meta", el("span", "", [
            partial ? temp(r.air) + " → " + temp(r.end_air) + " en " + minutes((r.time - start) / 60)
              : timeout ? (r.final_air == null ? "Après 4 h" : temp(r.air) + " → " + temp(r.final_air) + " en 4 h")
              : r.air != null ? temp(r.air) + " → " + temp(r.target) : "Écart initial " + gain(r.gap),
            timeout && r.target != null ? "Consigne " + temp(r.target) : null,
            timeout && r.speed != null ? rate(r.speed) : null,
            partial ? "Consigne " + temp(r.target) + " · Chauffe " + minutes(r.heating_minutes) + " · " + rate(r.speed) : null,
            r.valve_gap != null ? "Écart vanne " + gain(r.valve_gap) : null,
            r.outdoor != null ? "Extérieur " + temp(r.outdoor) : null,
          ].filter(Boolean).join(" · ")),
          r.estimate == null && r.revised_estimate == null ? null : el("span", "thermal-estimates", [
            r.estimate != null ? "Estimation initiale " + minutes(r.estimate) : null,
            r.revised_estimate != null ? "À 15 min → " + minutes(r.revised_estimate) : null,
          ].filter(Boolean).join(" · "))),
          levels(r, expanded), heatingInfo(r),
        );
        cycle.dataset.key = "cycle-" + room.id + "-" + start;
        cycle.open = expanded.has(cycle.dataset.key);
        return cycle;
      }));
  }
  function comfort(info) {
    if (!info || (!info.plan && !info.recent.length)) return null;
    const at = (seconds) => when.format(seconds * 1000);
    const plan = info.plan;
    const clock = new Intl.DateTimeFormat("fr-FR", {
      timeZone: panel.ha.config.time_zone, hour: "2-digit", minute: "2-digit",
    });
    const goal = (p) => (p.vacation ? "Retour · " : "") + at(p.due) + " · " + temp(p.target);
    const outcomes = { running: "En cours", interrupted: "Interrompue", missed: "Cible non atteinte" };
    const details = [];
    if (plan && plan.state !== "active") {
      const fallback = plan.vacation ? "Avance fixe de retour" : "Horaire du planning";
      const message = {
        warm: "Température déjà atteinte",
        unavailable: "Données insuffisantes · " + fallback,
        ready: "Départ prévu",
        planned: "Départ prévu",
      }[plan.state];
      details.push(el("div", "", el("strong", "", goal(plan)), note(message +
        (plan.start == null ? "" : " le " + at(plan.start) + " · Durée estimée " + minutes(plan.minutes)))));
    }
    if (info.total) details.push(
      stat("Écart absolu médian", info.error, minutes),
      stat("Cibles atteintes à ± 10 min", info.on_time, (v) => number(v, "%", 0)),
    );
    return el("section", "thermal-comfort", group("Anticipation", ...details),
      ...info.recent.map((item) => {
        const delta = item.arrival == null ? null : Math.round((item.arrival - item.due) / 60);
        const result = delta == null ? outcomes[item.result] : delta === 0 ? "À l’heure"
          : minutes(Math.abs(delta)) + (delta < 0 ? " d’avance" : " de retard");
        const hour = (value) => clock.format(value * 1000);
        return el("div", "comfort-row",
          el("div", "", el("strong", "", goal(item)), el("span", "", result)),
          el("small", "", "Envoi " + hour(item.sent) + " · Estimation " + minutes(item.minutes)
            + (item.arrival == null ? "" : " · Atteinte " + hour(item.arrival))));
      }),
    );
  }
  function extra(key, label, info, expanded) {
    if (!info) return null;
    const details = el("details", "thermal-extra",
      el("summary", "", label, icon("mdi:chevron-down")), info);
    details.dataset.key = key;
    details.open = expanded.has(key);
    return details;
  }
  function levels(row, expanded) {
    const entries = Object.entries(row.levels ?? {});
    if (!entries.length) return null;
    return extra("levels-" + row.started, "Paliers confirmés · " + entries.length,
      el("div", "thermal-metrics thermal-levels", note("Temps depuis le départ"),
        ...entries.map(([level, elapsed]) => stat(temp(Number(level)), elapsed, minutes))), expanded);
  }
  const clock = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone, hour: "2-digit", minute: "2-digit",
  });
  function line(data, expanded) {
    const rises = data.count + (data.partials || 0);
    const overview = el("span", "thermal-overview",
      stat("Chauffe médiane", data.speed, rate),
      stat(data.cooling_now == null ? "Refroidissement médian" : "Refroidissement estimé", data.cooling_now ?? data.cooling, rate),
      stat("Inertie après arrêt", data.gain, increase),
      stat("Écart de prévision", data.error, minutes),
    );
    const { text, glyph, state, hint } = learningStatus(data);
    const live = data.observing ? liveRise(data.live_heat) : null;
    const forecast = data.revised ?? data.current;
    const arrival = forecast && (data.started + forecast.minutes * 60) * 1000;
    const summary = el("summary", "",
      el("small", "learning-status " + state, icon(glyph), text),
      el("span", "thermal-toggle", "Détails", icon("mdi:chevron-down")),
      live,
      data.slow_heating ? el("span", "muted", hint)
        : data.confirming ? el("span", "muted", "Consigne atteinte, confirmation en cours.")
        : forecast ? el("span", "muted", arrival <= Date.now() ? "Durée prévue dépassée"
          : "Consigne vers " + clock.format(arrival) + " · Confiance " + ui.confidence[forecast.confidence])
        : !live && hint ? el("span", "muted", hint) : null,
      overview,
    );
    const counts = data.loading ? null : el("div", "thermal-counts",
      count("Montée", rises), count("Arrêt", data.peaks), count("Refroidissement", data.rests),
    );
    let clear = null;
    const skipped = data.last_skipped;
    if (rises || data.peaks || data.rests || skipped || data.started != null || data.preheat?.recent.length) {
      clear = button("Réinitialiser", reset, "mdi:restore");
      clear.disabled = panel.dirty || data.loading;
    }
    const estimate = (p) => minutes(p.minutes) + " · " + p.matches + " cycles";
    const groups = el("div", "thermal-groups",
      data.current || data.revised ? group("Durée prévue",
        stat("Au départ", data.current, estimate),
        stat("Après 15 min", data.revised, estimate)) : null,
      rises || data.peaks ? group("Chauffe et inertie",
        data.partials ? stat("Montées partielles", data.partials) : null,
        ...(data.count ? [
          stat("Cibles atteintes", data.reached + " / " + data.count),
          stat("Délai de réaction", data.delay, minutes),
          stat("Durée médiane", data.minutes, minutes),
        ] : []),
        stat("Pic après l’arrêt", data.lag, minutes),
        stat("Dépassement", data.overshoot, increase)) : null,
      data.tested ? group("Prévisions",
        stat("Prévisions vérifiées", data.tested),
        stat("Erreur avec la durée habituelle", data.baseline_error, minutes),
        ...(data.paired ? [
          note("Erreur médiane sur les mêmes montées (" + data.paired + ")"),
          stat("Au départ", data.paired_error, minutes),
          stat("Après 15 min", data.revised_error, minutes),
        ] : [])) : null,
    );
    const details = el("details", "thermal-room", summary, el("div", "thermal-body",
      counts,
      skipped ? el("div", "thermal-skipped",
        el("strong", "", "Dernière montée écartée · " + when.format(skipped.time * 1000)),
        note(skippedReasons[skipped.reason] || "Mesure interrompue.")) : null,
      !data.loading && !rises && data.started == null && !skipped
        ? note("En Auto, il faut au moins 0,3 °C à gagner quand la consigne augmente.") : null,
      levels({ started: data.started, levels: data.live_heat?.levels }, expanded),
      extra("circuit-" + data.started, "Circuit de chauffage", heatingInfo(data.live_heat), expanded),
      comfort(data.preheat), groups, recent(data, expanded), clear));
    details.dataset.key = "room-" + room.id;
    details.open = expanded.has(details.dataset.key);
    return details;
  }
  const receive = (results) => {
    if (signal.aborted) return;
    const expanded = new Set([...table.querySelectorAll("details[open]")].map((d) => d.dataset.key));
    const data = results[room.id];
    table.replaceChildren(data ? line(data, expanded) : note("En attente de données"));
  };
  panel.watchLearning(signal, room.id, receive,
    () => table.replaceChildren(note("Apprentissage indisponible.")));
}

function showHeating(panel, host, signal, ui) {
  const { el, note, button, iconButton, comparisonRow, heatingAction } = ui;
  const hours = panel.historyHours ?? 24;
  const period = hours * 3600000;
  const format = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone,
    ...(hours === 168 ? { day: "2-digit", month: "2-digit" } :
      { hour: "2-digit", minute: "2-digit", hourCycle: "h23" }),
  });
  const open = (i) => {
    panel.historyDate = null;
    panel.navigate(3, i);
  };
  const periods = [6, 24, 168].map((n) => {
    const control = button(n === 168 ? "7 j" : n + " h", () => {
      if (hours === n) return;
      panel.historyHours = n;
      panel.render();
    }, n === 168 ? "mdi:calendar-week" : "mdi:clock-outline");
    control.variant = "neutral";
    control.classList.toggle("selected", hours === n);
    control.ariaPressed = hours === n;
    return control;
  });
  const ticks = Array.from({ length: 5 }, () => el("span"));
  const notice = note("Chargement de l’historique…");
  const legend = ["En chauffe", "Au repos", "Sans données"];
  const classes = ["heating", "resting", "unknown"];
  const buffers = new Map();
  const total = el("strong", "", "Chargement…");
  const summary = el("div", "learning-total", "Apprentissage ", total);
  const saved = new Map(panel.saved.rooms.map((r) => [r.id, r]));
  const rows = panel.config.rooms.map((r, i) => {
    const room = saved.get(r.id);
    const track = el("span", "heat-track");
    const duration = el("strong", "", "—"), percent = el("small", "", "—");
    const line = comparisonRow(room || r, track, () => open(i), el("span", "totals", duration, percent));
    if (!room) {
      track.textContent = "À enregistrer";
      return line;
    }
    // Keep the learning button outside the room button so tapping it never navigates.
    const status = iconButton("Chargement…", "history", null);
    status.id = "learning-" + i;
    status.hideTitle = true;
    status.hidden = true;
    const tip = el("ha-tooltip");
    tip.for = status.id;
    tip.trigger = "hover click";
    // Touch can synthesize mouseover and focus just before the click.
    status.onpointerenter = (event) => {
      tip.trigger = event.pointerType === "touch" ? "click" : "hover click";
    };
    status.addEventListener("focusin", (event) => {
      if (event.composedPath()[0].matches(":focus-visible")) tip.open = true;
    });
    status.onblur = () => { tip.open = false; };
    buffers.set(room.climate, { samples: new Map(), track, duration, percent, line, room, status, tip });
    return el("div", "heat-row", line, status, tip);
  });
  const card = el(
    "ha-card", "comparison heat-view",
    el("div", "tools", panel.allRooms(open), el("div", "weekdays", ...periods), buffers.size ? summary : null),
    el("div", "compare-grid axis", el("span", "", "Pièce"), el("div", "scale", ...ticks), el("span", "totals", "Chauffe")),
    ...rows,
    el("div", "legend", ...legend.map((name, i) => el("small", "", el("span", classes[i]), name))),
    notice,
  );
  host.replaceChildren(el("style", "", css), card);
  if (!buffers.size) {
    notice.textContent = "Enregistrez les pièces pour commencer leur historique.";
    return;
  }
  // WebKit can skip the click used by ha-tooltip to dismiss on non-interactive areas.
  document.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "touch") return;
    for (const { status, tip } of buffers.values()) {
      if (tip.open && !event.composedPath().includes(status)) tip.open = false;
    }
  }, { capture: true, signal });
  function updateLabel({ line, room, learning = "Chargement…", duration, percent }) {
    line.accessibleLabel = room.name + " · " + learning + " · " +
      (duration.textContent === "—" ? "Sans données" : "Chauffe " + duration.textContent + " · " + percent.textContent);
  }
  function updateLearning(results) {
    let ready = 0, loading = false, missing = false;
    for (const item of buffers.values()) {
      const data = results?.[item.room.id];
      if (!data) missing = true;
      else if (data.loading) loading = true;
      else if (data.tested) ready++;
      const { text, glyph, state, hint } = learningStatus(data);
      const { status, tip, room } = item;
      item.learning = text;
      updateLabel(item);
      status.className = "learning-status " + state;
      status.label = "Apprentissage · " + room.name + " · " + text;
      status.querySelector("ha-icon").icon = glyph;
      status.hidden = false;
      tip.replaceChildren(el("strong", "", text), ...(hint ? [el("span", "", hint)] : []));
    }
    total.classList.toggle("ready", !missing && !loading && ready > 0);
    total.textContent = missing ? "Indisponible" : loading ? "Chargement…"
      : ready + "/" + buffers.size + (buffers.size === 1 ? " pièce" : " pièces");
  }
  panel.watchLearning(signal, null, updateLearning, () => updateLearning(null));
  let frame, timer;
  function paint() {
    frame = null;
    if (signal.aborted) return;
    const end = Date.now(), start = end - period;
    ticks.forEach((tick, i) => { tick.textContent = format.format(start + i * period / 4); });
    for (const data of buffers.values()) {
      const { samples, track, duration, percent } = data;
      if (!data.points) data.points = [...samples].sort(([a], [b]) => a - b);
      // A rolling window needs only one state from before its left edge.
      const first = indexAt(data.points, start);
      if (first > 0) {
        for (const [t] of data.points.splice(0, first)) samples.delete(t);
      }
      const { spans, knownMs, heatedMs } = heatWindow(data.points, start, end);
      duration.textContent = knownMs ? durationLabel(heatedMs) : "—";
      percent.textContent = knownMs ? Math.round(100 * heatedMs / knownMs) + " %" : "—";
      updateLabel(data);
      track.replaceChildren(...spans.map(({ from, until, value }) => {
        const index = value === null ? 2 : 1 - value;
        const segment = el("span", classes[index]);
        segment.style.width = (until - from) / period * 100 + "%";
        segment.title = legend[index] + " · " + format.format(from) + " – " + format.format(until);
        return segment;
      }));
    }
  }
  function queue() {
    if (!frame && !signal.aborted && !document.hidden) frame = requestAnimationFrame(paint);
  }
  document.addEventListener("visibilitychange", queue, { signal });
  timer = setInterval(queue, 60000);
  signal.addEventListener("abort", () => {
    clearInterval(timer);
    cancelAnimationFrame(frame);
  }, { once: true });
  streamHistory(panel, signal, [...buffers.keys()], Date.now() - period, null, ({ states }) => {
    if (signal.aborted) return;
    notice.hidden = true;
    for (const [id, rows] of Object.entries(states || {})) {
      const data = buffers.get(id);
      if (!data) continue;
      for (const state of rows) data.samples.set(Math.floor(state.lu * 1000), heatingAction(state));
      data.points = null;
    }
    queue();
  }, () => {
    notice.hidden = false;
    notice.textContent = "Historique Home Assistant indisponible.";
    queue();
  });
}

export function showAnalysis(panel, room, host, signal, ui) {
  if (!room) return showHeating(panel, host, signal, ui);
  const {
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
    profile,
    temperatureColor,
    sources,
    alertBox,
    localTime,
  } = ui;
  const today = panel.today().date;
  const date = panel.historyDate || today;
  const localDate = (d) => localTime(panel.formatter, d).date;
  const start = midnight(date, localDate),
    end = midnight(dayOffset(date, 1), localDate);
  const live = date === today;
  const formatter = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.zone,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
  const time = (stamp) => formatter.format(stamp);
  const selectDate = (next) => {
    if (!next || next > today || signal.aborted) return false;
    panel.historyDate = next === today ? null : next;
    panel.render();
  };
  const dateField = panel.selector(live ? "Aujourd’hui" : "Date", { date: {} }, date, selectDate);
  // HA's date selector doesn't forward a maximum to its native picker.
  dateField.addEventListener("show-dialog", ({ detail }) => {
    if (detail.dialogTag === "ha-dialog-date-picker") detail.dialogParams.max = today;
  });
  const next = iconButton("Jour suivant", "chevron-right", () => selectDate(dayOffset(date, 1)));
  next.disabled = live;
  const rooms = panel.saved.rooms.flatMap((r) => {
    const i = panel.config.rooms.findIndex((item) => item.id === r.id);
    return i < 0 ? [] : [[r.name, () => panel.navigate(3, i), roomIcon(panel.ha, r)]];
  });
  const top = el(
    "div",
    "sheet-top",
    panel.roomHeading(room, rooms, "var(--primary-color)"),
    el(
      "div",
      "dates",
      iconButton("Jour précédent", "chevron-left", () => selectDate(dayOffset(date, -1))),
      dateField,
      next,
    ),
  );
  const graph = el("div"),
    journal = el("ha-card", "journal"),
    details = el("ha-card", "explanation");
  const body = el("div", "analysis-body", journal, details);
  const notice = el("div");
  const layout = el("div", "room-analysis", el("ha-card", "history", top, notice, graph));
  host.replaceChildren(el("style", "", css), layout);
  showLearning(panel, layout, signal, ui, room);
  layout.append(body);
  const info = panel.analysisInfo[room.id];
  const decision =
    info.sensor ||
    Object.values(panel.ha.states).find(
      (s) =>
        s.attributes.room_id === room.id &&
        panel.ha.entities?.[s.entity_id]?.platform === "climate_manager",
    )?.entity_id;
  const watched = info.entities.filter((id) => panel.ha.states[id]?.attributes.device_class === "humidity");
  const sensors = panel.measurementSensors(room);
  const humidity = sensors.humidity || (watched.length === 1 ? watched[0] : null);
  const inputs = new Set();
  for (const item of [...room.rules, ...room.plans.slice(1)]) {
    for (const c of [item.conditions].flat()) {
      if (c.condition !== "numeric_state" || c.enabled === false) continue;
      for (const id of [c.above, c.below, c.entity_id]) {
        if (typeof id === "string" && info.entities.includes(id) && inputs.size < 6) inputs.add(id);
      }
    }
  }
  const ids = [...new Set([decision, room.climate, sensors.temperature, humidity, ...inputs].filter(Boolean))];
  const history = new Map(ids.map((id) => [id, new Map()]));
  let readings, target, heating;
  const hidden = new Set();
  const chart = el("ha-chart-base");
  chart.height = "240px";
  chart.selectMode = "point";
  chart.zoomSlider = "never";
  const sharpen = () => sharpenChart(chart);
  chart.addEventListener("chart-setup", sharpen, { signal });
  window.addEventListener("resize", sharpen, { signal });
  const keys = el("div", "keys");
  let snapshots = [],
    events = [],
    series = [],
    selected = null,
    page = 0,
    redraw,
    timer;
  const pageSize = 7;
  let lastDecision, lastCount;
  const onSelect = (stamp) => {
    selected = stamp;
    const i = indexAt(events, stamp);
    page = Math.floor(Math.max(i, 0) / pageSize);
    renderSelection(i);
  };
  chart.addEventListener("chart-select", (e) => {
    if (Number.isFinite(e.detail?.start)) onSelect(Math.min(e.detail.start, Date.now()));
  });
  const pointsFor = (id, map) =>
    Array.from(history.get(id) || [], ([t, s]) => [t, known(s) ? map(s) : null]).sort(
      (a, b) => a[0] - b[0],
    );
  const sequence = (points, until) => {
    if (!points.length) return points;
    return [...points, [until, points.at(-1)[1]]];
  };

  function update() {
    if (signal.aborted) return;
    const until = Math.min(end, Date.now());
    readings = new Map([...inputs].map((id) => [id, pointsFor(id, (s) => numeric(s.s))]));
    const air = sensors.temperature
      ? pointsFor(sensors.temperature, (s) => ui.sensorTemperature(s.s, s.a))
      : pointsFor(room.climate, (s) => numeric(s.a?.current_temperature));
    const wet = humidity
      ? pointsFor(humidity, (s) => numeric(s.s))
      : pointsFor(room.climate, (s) => numeric(s.a?.current_humidity));
    const activity = pointsFor(room.climate, ui.heatingAction);
    // Keep decision references stable across ambient sensor updates.
    if (!target) {
      const decisions = pointsFor(decision, (s) =>
        s.a?.room_id === room.id ? { ...s.a, source: s.s } : null,
      );
      snapshots = decisions.filter(([, s]) => s);
      events = journalEvents(snapshots);
      target = [];
      for (const [t, s] of decisions) {
        const degrees = s ? numeric(setpoint(s)) : null;
        const last = target.at(-1)?.[1];
        if (degrees === last) continue;
        // ECharts ends a step at the preceding sample when it encounters null.
        // Hold the last setpoint up to the gap, never across it.
        if (degrees === null && last != null) target.push([t, last]);
        target.push([t, degrees]);
      }
    }
    heating = heatWindow(activity, start, until);
    series = [
      ["temp", "Température", "#238acf", air, "mdi:thermometer"],
      ["target", "Consigne", "#e58b25", target, "mdi:thermostat"],
      ["humidity", "Humidité", "#39aa9a", wet, "mdi:water-percent"],
      ["heat", "Chauffe", "#e47556", activity, "mdi:fire"],
    ]
      .filter(([, , , points]) => points.some(([, v]) => v !== null))
      .map(([id, name, color, points, glyph]) => ({
        id,
        glyph,
        name,
        color,
        points,
        data: sequence(points, until),
        format: (v) =>
          id === "heat"
            ? durationLabel(heating.heatedMs)
            : v == null
              ? "—"
              : id === "humidity"
                ? Math.round(v) + " %"
                : temp(Math.round(v * 10) / 10),
      }));
    if (series.length && series.every((s) => hidden.has(s.id))) hidden.clear();
    const i = selected === null ? events.length - 1 : indexAt(events, selected);
    const lastPage = Math.floor(Math.max(0, events.length - 1) / pageSize);
    page = selected === null ? lastPage : Math.min(page, lastPage);
    if (!series.length)
      graph.replaceChildren(note("Aucune mesure enregistrée pour cette journée."));
    else if (!chart.isConnected) graph.replaceChildren(keys, chart);
    renderSelection(i);
  }
  function renderSelection(i) {
    const stamp = selected ?? (live ? Date.now() : (snapshots.at(-1)?.[0] ?? end));
    if (series.length) {
      keys.replaceChildren(
        ...series.map((s) => {
          const value = s.points[indexAt(s.points, stamp)]?.[1];
          const key = icon(s.glyph);
          key.className = "key " + s.id;
          key.style.setProperty("--series", s.color);
          const b = button(
            el(
              "span",
              "",
              s.id === "temp"
                ? el(
                    "span",
                    "",
                    el("span", "short-temp", "Mesure"),
                    el("span", "long-temp", s.name),
                  )
                : s.name,
              " · ",
              s.format(value).replace(" °C", " °C"),
            ),
            () => {
              if (!hidden.delete(s.id)) {
                if (series.filter((m) => !hidden.has(m.id)).length < 2) return;
                hidden.add(s.id);
              }
              renderSelection(i);
            },
            key,
          );
          b.ariaPressed = !hidden.has(s.id);
          b.classList.toggle("muted-series", hidden.has(s.id));
          return b;
        }),
      );
      renderChart(stamp);
    }
    // Ambient samples should not rebuild the journal or collapse an open rule.
    const current = selected === null ? snapshots.at(-1) : snapshots[indexAt(snapshots, stamp)];
    if (lastDecision === current && lastCount === events.length) return;
    lastDecision = current;
    lastCount = events.length;
    journal.hidden = !events.length;
    renderJournal(i);
    renderDecision(i, current);
  }

  function renderChart(stamp) {
    const visible = series.filter((s) => !hidden.has(s.id));
    const heat = visible.find((s) => s.id === "heat");
    const areas = heatingAreas(
      heat ? heating.spans : [],
      visible.find((s) => s.id === "target")?.points ?? [],
      heat?.color,
    );
    const max = Math.min(end, Date.now());
    const min = Math.max(start, Math.min(max - 3600000, ...visible.map((s) => s.points[0][0])));
    const ink = "#788b98";
    const humidities = visible.find((s) => s.id === "humidity")?.points;
    const lower = humidities?.reduce((v, [, n]) => (n == null ? v : Math.min(v, n)), 100);
    const upper = humidities?.reduce((v, [, n]) => (n == null ? v : Math.max(v, n)), 0);
    const labels = { hideOverlap: true, fontSize: 13 };
    chart.options = {
      animation: false,
      useUTC: true,
      grid: { top: 23, bottom: 9, left: 6, right: 7, containLabel: true },
      xAxis: {
        type: "time",
        min,
        max,
        axisLabel: { ...labels, formatter: time },
        axisPointer: { label: { formatter: ({ value }) => time(value) } },
        splitNumber: 6,
      },
      yAxis: [
        {
          type: "value",
          scale: true,
          axisLabel: { ...labels, formatter: "{value} °C" },
          splitNumber: 4,
          minInterval: 0.5,
          min: ({ min }) => Math.floor(min - 0.4),
          max: ({ max }) => Math.ceil(max + 0.4),
          show: visible.some((s) => s.id === "target" || s.id === "temp"),
        },
        {
          type: "value",
          scale: true,
          axisLabel: { ...labels, formatter: "{value} %" },
          minInterval: 1,
          min: lower == null ? 0 : Math.max(0, Math.floor(lower - 4)),
          max: upper == null ? 100 : Math.min(100, Math.ceil(upper + 4)),
          splitNumber: 3,
          splitLine: { show: false },
          show: visible.some((s) => s.id === "humidity"),
        },
        { type: "value", show: false, min: 0, max: 1 },
      ],
      tooltip: {
        trigger: "axis",
        confine: true,
        axisPointer: { type: "line" },
        order: "seriesAsc",
      },
    };
    chart.data = visible.map((s) => ({
      id: s.id,
      name: s.name,
      type: "line",
      data: s.data,
      showSymbol: s.id !== "heat" && s.points.length === 1,
      symbolSize: 6,
      connectNulls: false,
      step: s.id === "target" || s.id === "heat" ? "end" : false,
      sampling: s.id === "temp" || s.id === "humidity" ? "minmax" : undefined,
      yAxisIndex: s.id === "humidity" ? 1 : s.id === "heat" ? 2 : 0,
      color: s.color,
      lineStyle: {
        width: s.id === "heat" ? 0 : s.id === "humidity" ? 1.5 : 2.4,
        type: s.id === "target" ? "dashed" : "solid",
        opacity: s.id === "humidity" ? 0.6 : 1,
      },
      markArea: areas[s.id],
      tooltip: {
        valueFormatter: (v) =>
          s.id === "heat" ? (v == null ? "—" : v ? "Oui" : "Non") : s.format(v),
      },
    }));
    chart.data.push({
      id: "cursor",
      type: "line",
      silent: true,
      showSymbol: false,
      yAxisIndex: 2,
      data: [
        [stamp, 0],
        [stamp, 1],
      ],
      lineStyle: { color: ink, width: 1.5 },
      endLabel: {
        show: true,
        formatter: time(stamp),
        position: "top",
        align: stamp - min > (max - min) * 0.8 ? "right" : "left",
        offset: [0, -10],
        color: ink,
        fontSize: 13,
      },
      tooltip: { show: false },
    });
  }
  function name(s) {
    if (s.source === "disabled") return sources.disabled;
    if (s.source === "forced") return sources.forced + " · " + (s.profile_name || profile(s.profile));
    if (s.manual) return "Manuel";
    if (s.rule) return s.rule;
    if (s.source === "schedule") return s.profile_name || profile(s.profile);
    return sources[s.source] || "Décision";
  }
  function arrow(label, prev, action, disabled) {
    const control = iconButton(label, prev ? "chevron-left" : "chevron-right", action);
    control.disabled = disabled;
    return control;
  }
  function renderJournal(i) {
    const count = Math.ceil(events.length / pageSize);
    const turn = (n) => {
      page += n;
      renderJournal(i);
    };
    const pages =
      count <= 1
        ? note(events.length + " entrée" + (events.length === 1 ? "" : "s"))
        : el(
            "div",
            "paging",
            arrow("Page précédente", true, () => turn(-1), page === 0),
            note(page + 1 + " / " + count),
            arrow("Page suivante", false, () => turn(1), page + 1 >= count),
          );
    const entries = events.slice(page * pageSize, page * pageSize + pageSize).map(([t, s], n) => {
      const start = el("time", "", time(t));
      start.slot = "start";
      const degrees = setpoint(s);
      const mark = symbol(
        s.rule ? "mdi:tune-variant" : "mdi:thermometer",
        temperatureColor(s.strategy ?? room.strategy, degrees),
      );
      mark.slot = "start";
      const value = el("span", "amount", temp(degrees));
      value.slot = "end";
      const item = el(
        "ha-list-item-button",
        i === page * pageSize + n ? "current" : "",
        mark,
        start,
        value,
        icon("mdi:chevron-right", "end"),
      );
      item.headline = s.contact || name(s);
      item.wrapHeadline = true;
      item.onclick = () => onSelect(t);
      item.setAttribute("aria-label", time(t) + " · " + item.headline + " · " + value.textContent);
      return item;
    });
    journal.replaceChildren(
      el("div", "detail-heading", el("h2", "", "Journal des décisions"), pages),
      el("ha-list-nav", "", ...entries),
    );
  }
  function describe(c, slot, t) {
    if (c.alias) return c.alias;
    const entity = c.entity_id;
    const id = Array.isArray(entity) ? entity[0] : entity;
    const label = panel.ha.states[id]?.attributes.friendly_name || id;
    const state = (v) => ({ on: "actif", off: "inactif" })[v] || String(v);
    if (id === "schedule.internal") {
      const expected = c.attribute === "target" ? profile(c.state) : state(c.state);
      if (c.attribute === "target" && c.state === slot)
        return "Créneau " + profile(slot) + " actif sur le planning interne";
      return (
        "Planning interne · " +
        expected +
        " demandé · " +
        (slot == null ? "hors créneau" : c.attribute === "target" ? profile(slot) : "actif")
      );
    }
    if (c.condition === "numeric_state" && label) {
      const at = (entity) => {
        const values = readings.get(entity);
        return values?.[indexAt(values, t)]?.[1];
      };
      const reading = c.attribute || c.value_template ? null : at(id);
      const bound = (v) => at(v) ?? panel.ha.states[v]?.attributes.friendly_name ?? v;
      const unit = panel.ha.states[id]?.attributes.unit_of_measurement || "";
      return [
        label,
        reading != null ? reading + " " + unit : null,
        c.above != null ? "> " + bound(c.above) : null,
        c.below != null ? "< " + bound(c.below) : null,
      ]
        .filter(Boolean)
        .join(" ");
    }
    if (c.condition === "state" && label)
      return label + (c.attribute ? " · " + c.attribute : "") + " · " + state(c.state);
    return (
      {
        and: "Groupe ET",
        or: "Groupe OU",
        not: "Groupe NON",
        template: "Modèle Home Assistant",
        time: "Horaire",
        sun: "Soleil",
        zone: "Zone",
        device: "Appareil",
      }[c.condition] ||
      c.condition ||
      "Condition Home Assistant"
    );
  }
  function checks(title, items, codes, t, slot, s, variant) {
    const group = el("div", "checks", el("h3", "", title));
    items.forEach((item, j) => {
      const code = codes[j],
        match = code === -1 || code === -5 || code === -6;
      const applied = match && (variant || s.source === "rule");
      const label = code === -4 ? "Activation en attente"
        : code === -6 ? "Maintenue"
        : code === -5 ? "Désactivation en attente"
        : applied
        ? variant
          ? "Retenue"
          : "Appliquée"
        : match
          ? "Minimum atteint"
          : code == null
            ? "Non évaluée"
            : code === -3
              ? "Hors créneau"
              : code === -2
                ? "Indisponible"
                : "Non retenue";
      const data = el("div", "rule-info");
      if (code === -4)
        data.append(note("Conditions remplies. Activation après " + item.activation + " min en continu."));
      else if (code === -6)
        data.append(note("Condition indisponible. Maintien limité à " + item.deactivation + " min."));
      else if (code === -5)
        data.append(note("Conditions non remplies. Règle maintenue jusqu’à " + item.deactivation + " min en continu."));
      else if (code === -3)
        data.append(
          note("Aucun créneau explicite. Le profil de repli ne valide pas cette condition."),
        );
      else if (code === -2) data.append(note("Entrée indisponible ou condition en erreur."));
      else if (code == null) data.append(note("Évaluation arrêtée à la première correspondance."));
      else {
        const conditions = [item.conditions].flat().filter((c) => c.enabled !== false);
        conditions.forEach((c, k) => {
          const pass = match || k < code,
            skipped = !match && k > code;
          const sign = icon(pass ? "mdi:check" : skipped ? "mdi:minus" : "mdi:close");
          sign.classList.add(pass ? "pass" : skipped ? "skipped" : "issue");
          const text = el("span", "", describe(c, slot, t));
          const result = pass ? "Validée" : skipped ? "Non évaluée" : "Échouée";
          text.setAttribute("aria-label", result + " · " + text.textContent);
          data.append(el("div", "outcome", sign, text, skipped ? note(result) : null));
        });
        if (match && !variant) {
          const action = item.minimum
            ? "Minimum"
            : item.profil
              ? profile(item.profil)
              : "Température fixe";
          data.append(
            el(
              "div",
              "outcome",
              el("span", "spacer", action),
              el("span", "amount", temp(s.analysis.base[1]) + " → " + temp(s.target)),
            ),
          );
        }
      }
      data.hidden = !match;
      const trigger = button(variant ? item.name : item.nom, () => {
        data.hidden = !data.hidden;
        update();
      }, priority(j));
      trigger.className = "rule-button";
      const result = el("small", applied ? "matched" : "", label);
      result.slot = "end";
      const chevron = icon("mdi:chevron-down", "end");
      const update = () => {
        trigger.setAttribute("aria-expanded", String(!data.hidden));
        chevron.icon = data.hidden ? "mdi:chevron-down" : "mdi:chevron-up";
      };
      update();
      trigger.append(result, chevron);
      group.append(trigger, data);
    });
    return group;
  }
  function renderDecision(i, snapshot) {
    const active = events[i] ?? snapshot;
    const trigger = button(active ? time(active[0]) + " · " + name(active[1]) : "Décisions", null, "mdi:history");
    trigger.append(icon("mdi:chevron-down", "end"));
    const offset = Math.max(i - 25, 0);
    const mobile = el(
      "div",
      "event-selector",
      arrow("Décision précédente", true, () => onSelect(events[i - 1][0]), i < 1),
      dropdown(
        trigger,
        events
          .slice(offset, offset + 51)
          .map(([t, s], n) => [
            time(t) + " · " + name(s),
            () => onSelect(t),
            n + offset === i ? "mdi:check" : "mdi:clock-outline",
          ]),
      ),
      arrow("Décision suivante", false, () => onSelect(events[i + 1][0]), i + 1 >= events.length),
    );
    if (!active) {
      details.replaceChildren(
        el(
          "div",
          "detail-heading",
          note(
            events.length
              ? "Aucune décision à cette heure."
              : "Aucune décision enregistrée pour cette journée.",
          ),
        ),
      );
      if (events.length) details.prepend(mobile);
      return;
    }
    const [t, s] = snapshot;
    const a = s.analysis;
    const paused = s.source === "disabled";
    const title = paused
      ? sources.disabled
      : s.manual
        ? "Pilotage manuel"
        : s.target == null
          ? "Décision en attente"
          : "Pourquoi " + temp(s.target) + " ?";
    const planned = a?.planned_name || (typeof a?.slot === "number" ? "Fixe" : profile(a?.slot ?? room.assignments.idle));
    const context = [
      a?.base?.[0] !== "schedule" ? sources[a?.base?.[0]] : a?.present ? "Présent" : null,
      a?.closed ? "Fenêtre fermée" : null,
      s.source === "window" ? s.contact || "Fenêtre ouverte" : null,
      s.source === "forced" ? name(s) : null,
    ].filter(Boolean);
    const basis = el(
      "div",
      "basis",
      symbol("mdi:calendar-clock", temperatureColor(s.strategy ?? room.strategy, a?.planned)),
      el(
        "div",
        "spacer",
        s.plan || "Planning",
        a ? " · " + planned + (a.slot == null ? " par défaut" : "") : "",
        context.length ? note(context.join(" · ")) : null,
      ),
      a ? el("span", "amount", temp(a.planned)) : null,
    );
    const body = [
      mobile,
      el(
        "div",
        "detail-heading",
        el("h2", "", title),
        el(
          "span",
          "muted detail-at",
          active[0] === start ? "En début de journée" : "Décision de " + time(active[0]),
        ),
      ),
      basis,
    ];
    if (paused || s.manual) {
      body.push(note("Le thermostat conserve sa propre consigne."));
    } else if (s.source === "prestop" && s.next) {
      body.push(note("L’inertie permet d’avancer la baisse prévue à " + time(Date.parse(s.next)) + "."));
    } else if (s.source === "preheat" && s.preheat) {
      const p = s.preheat;
      body.push(note((p.vacation ? "Retour de vacances" : "Chauffe anticipée") +
        " · " + temp(p.target) + " pour " + time(p.due * 1000) +
        " · Durée estimée " + Math.round(p.minutes) + " min"));
    } else if (s.source === "forced") {
      body.push(note("Le profil forcé est prioritaire sur le planning, le mode maison et les règles."));
    } else if (a?.definition === info.definition) {
      if (room.plans.length > 1)
        body.push(checks("Variantes", room.plans.slice(1), a.variants, t, a.standard, s, true));
      if (a.base && room.rules.length)
        body.push(checks("Règles par ordre de priorité", room.rules, a.rules, t, a.slot, s, false));
      if (a.base && !room.rules.length)
        body.push(el("div", "checks", note(sources[s.source] || name(s))));
    } else
      body.push(
        el(
          "div",
          "checks",
          note(
            name(s) +
              " · " +
              (a
                ? "Configuration modifiée depuis cette décision."
                : "Détail des conditions non enregistré."),
          ),
        ),
      );
    const ok = s.actual != null && s.actual === s.target;
    const checking = s.source !== "window" && s.contact;
    const waiting = checking || (s.fault === false && s.error) ||
      (s.pending && "Confirmation en attente");
    const verdict = paused
      ? "Aucun ordre transmis"
      : s.manual
        ? "Suivi suspendu"
        : waiting || (ok ? "Consigne conforme" : "Écart de consigne");
    if (s.error && s.fault !== false) body.push(alertBox(s.error, "warning"));
    body.push(
      el(
        "div",
        "proof",
        icon(
          s.manual || paused
            ? "mdi:information-outline"
            : waiting
              ? "mdi:clock-outline"
              : ok
                ? "mdi:check-circle-outline"
                : "mdi:alert-outline",
        ),
        el("div", "spacer", verdict, note("Consigne relevée")),
        el("span", "amount", temp(s.actual)),
      ),
    );
    details.replaceChildren(...body);
  }
  function receive({ states }) {
    if (signal.aborted) return;
    for (const [id, rows] of Object.entries(states || {})) {
      const buffer = history.get(id);
      if (!buffer) continue;
      if (id === decision) target = undefined;
      for (const row of rows) {
        const t = Math.max(start, Math.floor(row.lu * 1000));
        if (t < end) buffer.set(t, row);
      }
    }
    if (!redraw)
      redraw = requestAnimationFrame(() => {
        redraw = null;
        update();
      });
  }
  signal.addEventListener(
    "abort",
    () => {
      clearTimeout(timer);
      cancelAnimationFrame(redraw);
    },
    { once: true },
  );
  if (live) {
    // Recorder can be behind the live state on first open. Merge by timestamp.
    for (const id of ids) {
      const state = panel.ha.states[id];
      if (state)
        history.get(id).set(Math.max(start, Date.parse(state.last_updated)), {
          s: state.state,
          a: state.attributes,
        });
    }
    const tick = () => {
      if (Date.now() >= end) return panel.render();
      timer = setTimeout(
        () => {
          if (!document.hidden) update();
          tick();
        },
        Math.min(60000, end - Date.now() + 100),
      );
    };
    tick();
    update();
  } else graph.replaceChildren(note("Chargement de l’historique…"));
  streamHistory(panel, signal, ids, start, end, receive, () => {
    notice.replaceChildren(note("Historique Home Assistant indisponible."));
    update();
  });
}
