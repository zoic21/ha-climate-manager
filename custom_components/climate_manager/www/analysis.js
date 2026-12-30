// Loaded on demand by Analysis and the open thermostat's timeline.
const DAY = 86400000;
// Stable Recorder values. Non-negative values identify a failed condition.
const outcome = {
  match: -1, unavailable: -2, noSlot: -3, held: -5, heldUnavailable: -6,
};
const dayOffset = (date, n) => new Date(Date.parse(date) + n * DAY).toISOString().slice(0, 10);
const known = (state) => state && !["unknown", "unavailable"].includes(state.s);
const numeric = (value) =>
  value !== null && value !== "" && Number.isFinite(Number(value)) ? Number(value) : null;
const passive = (s) => s.manual || s.source === "disabled" || s.source === "gap";
const setpoint = (s) => (passive(s) ? s.actual : s.target);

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
    let previous = events.at(-1);
    // At startup a restored thermostat may briefly lack a setpoint. Keep
    // unresolved gaps, prolonged outages and unrelated faults visible.
    if (passive(s) && s.actual != null && previous && t - previous[0] <= 120000) {
      const last = previous[1];
      if (last.actual == null && sameDecision(s, last) &&
          (!fault(last) || last.error === "Thermostat ou consigne indisponible")) {
        events.pop();
        previous = events.at(-1);
      }
    }
    const prior = previous?.[1];
    if (!prior || !sameDecision(s, prior) ||
        (passive(s) && s.actual !== prior.actual) || fault(s) !== fault(prior)) {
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
.thermal-pause{display:flex;align-items:center;gap:8px;color:var(--secondary-text-color);font-size:14px;line-height:1.4;overflow-wrap:anywhere;text-wrap:balance}
.thermal-pause ha-icon{flex:none;--mdc-icon-size:18px}
.learning-status.collecting{color:color-mix(in srgb,var(--orange-color,#ff9800) 61%,var(--primary-text-color))}
.heat-view .learning-status.warning{color:var(--orange-color,#ff9800)}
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
 .room-analysis.live{grid-template-columns:minmax(0,1fr) 336px;grid-template-rows:auto auto 1fr;row-gap:0}
 .room-analysis .thermal{grid-column:2;grid-row:1/-1;padding:16px}
 .room-analysis.live .analysis-body{margin-top:12px}
}
.thermal-header,.thermal-eta,.thermal-section>summary{display:flex;align-items:center;gap:10px}
.thermal-header{justify-content:space-between;flex-wrap:wrap;gap:6px;padding-bottom:6px}
.thermal-header h2{font-size:18px}
.thermal-header .learning-status{font-size:12px;font-weight:500;--mdc-icon-size:16px;padding:4px 8px;border-radius:20px;background:color-mix(in srgb,currentColor 9%,transparent)}
.thermal-room{font-size:14px;line-height:1.4}
.thermal-room strong{font-weight:500}
.thermal-room>.muted,.thermal-eta,.thermal-warning{margin-bottom:6px}
.thermal-warning{color:var(--error-color)}
.thermal-eta{border-radius:11px;padding:13px 12px;background:color-mix(in srgb,var(--primary-color) 10%,transparent)}
.thermal-eta ha-icon{color:var(--primary-color);flex:none}
.thermal-eta strong{font-size:27px;margin-inline-start:auto;white-space:nowrap;letter-spacing:-.6px}
.thermal-eta strong small{font-size:12px;letter-spacing:normal;text-align:end}
.thermal-eta span{font-weight:500;text-wrap:balance}
.thermal-room small{display:block;font-weight:400}
.thermal summary{cursor:pointer;list-style:none;min-height:56px;padding:10px 0}
.thermal summary::-webkit-details-marker{display:none}
.thermal summary>ha-icon:last-child{flex:none;color:var(--secondary-text-color);--mdc-icon-size:18px}
.thermal details[open]>summary>ha-icon:last-child{transform:rotate(180deg)}
.thermal-section+.thermal-section,.thermal-comfort{border-top:1px solid var(--divider-color)}
.thermal-section>summary>span{flex:1;font-weight:500}
.thermal-section>summary>strong{font-size:16px;white-space:nowrap}
.thermal-section>summary>ha-icon:first-child{display:grid;place-items:center;flex:none;width:36px;height:36px;border-radius:50%;--mdc-icon-size:20px;background:color-mix(in srgb,var(--accent) 13%,transparent);color:color-mix(in srgb,var(--accent) 80%,var(--primary-text-color))}
.thermal-heating{--accent:var(--orange-color,#ff9800)}
.thermal-cooling{--accent:var(--blue-color,#2196f3)}
.thermal-inertia{--accent:var(--deep-purple-color,#673ab7)}
.thermal-detail{padding:11px 12px;background:color-mix(in srgb,var(--primary-text-color) 4%,transparent);border-radius:10px;margin-bottom:12px;font-size:13px}
.thermal-detail h3{font-size:inherit;font-weight:500;margin-bottom:8px}
.thermal-band{display:grid;grid-template-columns:1fr auto 1fr;gap:6px 4px;align-items:baseline}
.thermal-band+.thermal-band{margin-top:12px}
.thermal-band strong{text-align:end}
.thermal-bar{grid-column:1/-1;background:color-mix(in srgb,var(--primary-text-color) 9%,transparent);border-radius:4px}
.thermal-bar>span{display:block;border-radius:inherit;height:5px;background:color-mix(in srgb,var(--accent) 85%,var(--primary-text-color))}
.thermal-metrics{display:grid;gap:5px}
.thermal-stat{display:flex;align-items:baseline;justify-content:space-between;gap:8px}
.thermal-stat strong{flex:none;text-align:end}
.thermal-comfort{display:grid;gap:8px;padding-block:10px}
.thermal-pause{padding:6px 0 12px}
.thermal-actions{display:flex;align-items:center;justify-content:space-between;gap:4px;flex-wrap:wrap}
.comfort-row{display:grid;gap:3px;padding:8px 0;border-top:1px solid var(--divider-color)}
.comfort-row>div{display:flex;flex-wrap:wrap;justify-content:space-between;gap:4px 14px}
.comfort-row>div span{color:var(--primary-color);font-weight:500}
@container(max-width:335px){
 .thermal-header h2{font-size:17px}
 .thermal-header .learning-status{padding:0;background:none}
 .thermal-eta{padding:11px 10px}
 .thermal-eta ha-icon{display:none}
 .thermal-section>summary{gap:6px}
 .thermal-section>summary>ha-icon:first-child{width:32px;height:32px}
 .thermal-section>summary>strong{font-size:15px}
 .thermal-room small{font-size:12px}
}
.inspection{container-type:inline-size}
.inspection .history{padding:0 12px 10px;gap:0}
.inspection .sheet-top{padding:6px 0;gap:6px}
.inspection .dates,.inspection .event-selector,.inspection .detail-heading,.inspection .proof,.inspection .basis,.inspection .outcome{display:flex;align-items:center;gap:6px}
.inspection .dates{margin-left:auto;--ha-icon-button-size:44px}
.inspection .dates ha-selector{width:172px;min-width:0;height:56px}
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
.inspection .journal ha-list-item-button::part(headline){overflow-wrap:anywhere}
.inspection .journal time,.inspection .amount{font-variant-numeric:tabular-nums;font-weight:500;white-space:nowrap;align-self:center}
.inspection .journal time{margin-inline-start:7px;font-size:13px}
.inspection ha-list-item-button.current{background:color-mix(in srgb,var(--primary-color) 13%,transparent)}
.inspection .detail-heading{padding:13px 15px;justify-content:space-between;min-height:53px;flex-wrap:wrap}
.inspection .detail-heading h2{font-size:17px}
.inspection .detail-heading .paging{display:flex;align-items:center;--ha-icon-button-size:40px}
.inspection .detail-heading:has(.paging){padding-block:5px}
.inspection .event-selector{display:none;--ha-icon-button-size:44px;justify-content:space-between;background:color-mix(in srgb,var(--primary-color) 11%,transparent)}
.inspection .event-selector ha-icon-button{flex:none}
.inspection .event-selector ha-button{display:block;max-width:100%}
.inspection .event-selector ha-button::part(base){width:100%;height:auto;min-height:44px;padding-inline:10px}
.inspection .event-selector ha-button::part(label){overflow-wrap:anywhere}
.inspection .basis{padding:0 15px 13px;gap:10px}
.inspection .basis .room-symbol{width:32px;height:32px;--mdc-icon-size:18px}
.inspection .basis .muted{margin-top:3px}
.inspection .checks{padding:10px 15px;border-top:1px solid var(--divider-color)}
.inspection .checks h3{margin:2px 0 4px;color:var(--secondary-text-color);font-size:13px}
.inspection .rule-button{width:100%;display:block}
.inspection .rule-button::part(base){width:100%;padding:8px 10px;border-radius:12px;text-align:left}
.inspection .rule-button::part(label){flex:1;overflow-wrap:anywhere;color:var(--primary-text-color)}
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
  if (ms > 0 && !minutes) return "< 1 min";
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

// Keep only the reported setpoint and its provenance. Never substitute a
// requested target or today's editable schedule for a missing recording.
export function watchReportedDay(panel, signal, sensor, roomId, date, localTime, receive) {
  const local = (d) => localTime(panel.formatter, d);
  const localDate = (d) => local(d).date;
  const start = midnight(date, localDate);
  const end = midnight(dayOffset(date, 1), localDate);
  const minutes = (end - start) / 60000;
  // The axis is a wall clock. Leave skipped minutes blank and use the
  // later observation when the clock repeats an hour in autumn.
  const wall = minutes === 1440 ? null : Array.from({ length: minutes },
    (_, i) => local(new Date(start + i * 60000)).minute);
  const changes = new Map();
  function project() {
    const day = new Array(1440);
    let latest;
    for (let i = 0; i < minutes; i++) {
      if (changes.has(i)) latest = changes.get(i);
      day[wall ? wall[i] : i] = latest;
    }
    const spans = [];
    for (let i = 0; i < day.length; i++) {
      if (i && day[i]?.key === day[i - 1]?.key) spans.at(-1).end++;
      else spans.push({ start: i, end: i + 1, value: day[i]?.value });
    }
    receive(spans);
  }
  // Recorder uses strict timestamp bounds. Include an event at exactly 00:00.
  streamHistory(panel, signal, [sensor], start - 1, null, ({ states }) => {
    if (signal.aborted) return;
    for (const row of states?.[sensor] || []) {
      const stamp = row.lu * 1000;
      if (!Number.isFinite(stamp) || stamp >= end) continue;
      const minute = Math.max(0, Math.floor((stamp - start) / 60000));
      if (changes.get(minute)?.stamp > stamp) continue;
      const a = row.a;
      let value;
      if (known(row) && a?.room_id === roomId && (Number.isFinite(a.actual) || a.actual === "off")) {
        value = { actual: a.actual, source: a.manual ? "manual" : row.s, rule: a.rule,
          name: a.profile_name, profile: a.profile, style: a.profile_style,
          mismatch: !a.manual && a.target != null && a.actual !== a.target };
      }
      changes.set(minute, { stamp, value, key: JSON.stringify(value) });
    }
    project();
  }, () => { if (!signal.aborted) receive([]); });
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

function learningStatus(data) {
  const status = (text, glyph, hint, state = "") => ({
    text, glyph: "mdi:" + glyph, hint: data?.cooling_down ? null : hint, state,
  });
  if (!data) return status("Indisponible", "alert-circle-outline");
  if (data.loading) return status("Chargement…", "history");
  if (data.learned) return status("Apprentissage terminé", "check-circle-outline",
    data.ready ? null : "Confiance faible sur les derniers 0,5 °C.", "ready");
  if (!data.count)
    return status("En attente", "clock-outline", "Première mesure dès +0,5 °C ou 15 min de chauffe.");
  const final = data.heating?.find((band) => band.gap === 0.5);
  const hint = final?.rises === 0 ? "Aucune montée mesurée sur les derniers 0,5 °C." : null;
  return status("En apprentissage", "progress-clock", hint, "collecting");
}

function observationNote(data) {
  if (data?.pause_reason) return "Observation suspendue · " + data.pause_reason;
  if (data?.loading) return null;
  if (data?.external_gain) return "La pièce se réchauffe au repos. Mesure écartée.";
  return null;
}

function showLearning(panel, host, signal, ui, room) {
  const { el, note, icon, button, temp } = ui;
  const title = el("h2", "", "Apprentissage thermique");
  const card = el("ha-card", "thermal", title);
  host.append(card);
  const number = (n, unit, decimals = 1) => n == null ? "—"
    : n.toLocaleString("fr-FR", { maximumFractionDigits: decimals }) + " " + unit;
  const minutes = (n) => number(n, "min", 0);
  const rate = (n) => n == null ? null : number(n, "°C/h", 2);
  const gain = (n) => number(n, "°C", 2);
  const when = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone, day: "2-digit", month: "2-digit",
    hour: "2-digit", minute: "2-digit",
  });
  function stat(label, value, format = String) {
    if (value == null) return null;
    return el("span", "thermal-stat", el("small", "", label), el("strong", "", format(value)));
  }
  const group = (heading, ...items) => el("section", "thermal-metrics", el("h3", "", heading), ...items);
  const increase = (value) => (value > 0 ? "+" : "") + gain(value);
  const feedback = el("small", "muted");
  feedback.setAttribute("role", "status");
  const recalculate = button("Recalculer", async () => {
    recalculate.disabled = true;
    feedback.textContent = "Recalcul en cours…";
    try {
      const { recalculated, maintenance } = await panel.call("recalculate_learning", {
        room_id: room.id, revision: panel.revision,
      });
      feedback.textContent = [
        recalculated ? (recalculated === 1 ? "1 cycle recalculé." : recalculated + " cycles recalculés.") : "",
        maintenance ? (maintenance === 1 ? "1 maintien exclu." : maintenance + " maintiens exclus.") : "",
      ].filter(Boolean).join(" ") || "Aucun cycle complet à recalculer sur 7 jours.";
    } catch (e) {
      feedback.textContent = e.message || "Recalcul impossible.";
    } finally {
      recalculate.disabled = panel.dirty || panel.conflict;
    }
  }, "mdi:calculator-variant-outline");
  recalculate.title = "Recalculer la chauffe des 7 derniers jours avec l’historique Home Assistant";
  const reset = () => panel.dialog(
    "Réinitialiser l’apprentissage de « " + room.name + " » ?",
    "Les observations de cette pièce seront supprimées. Les réglages et l’historique Home Assistant seront conservés.",
    ["Réinitialiser", "mdi:delete-outline"],
    async () => {
      if (signal.aborted) return;
      try {
        await panel.call("reset_learning", { room_id: room.id, revision: panel.revision });
        feedback.textContent = "";
      } catch (e) {
        if (!signal.aborted) panel.message(e.message || "Réinitialisation impossible.");
      }
    },
  );
  function rates(heating, bands, min, span) {
    if (!bands.length) return el("div", "thermal-detail", note(heating
      ? "En attente d’une première mesure de chauffe." : "Aucune mesure par écart de température."));
    const step = heating ? 0.5 : 5;
    const unit = heating ? "cycle" : "mesure";
    const label = heating ? "Écart consigne − pièce" : "Écart intérieur − extérieur";
    return el("div", "thermal-detail thermal-rates", el("h3", "", label), ...bands.map((band) => {
      const bar = el("span");
      bar.style.marginInlineStart = (Math.min(0, band.rate) - min) / span * 100 + "%";
      bar.style.width = Math.abs(band.rate) / span * 100 + "%";
      return el("div", "thermal-band",
        el("span", "", (band.gap - step).toLocaleString("fr-FR") + " à " + temp(band.gap)),
        el("small", "", band.count + " " + unit + (band.count > 1 ? "s" : "")),
        el("strong", "", rate(band.rate)), el("div", "thermal-bar", bar));
    }));
  }
  function comfort(info) {
    if (!info || (!info.plan && !info.recent.length)) return null;
    const at = (seconds) => when.format(seconds * 1000);
    const plan = info.plan;
    const goal = (p) => at(p.due) + " · " + temp(p.target);
    const outcomes = { running: "En cours", interrupted: "Interrompue", missed: "Cible non atteinte" };
    const details = [];
    if (plan && plan.state !== "active") {
      const message = {
        warm: "Température déjà atteinte",
        unavailable: "Données insuffisantes · Horaire du planning",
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
  const clock = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone, hour: "2-digit", minute: "2-digit",
  });
  const date = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone, day: "2-digit", month: "2-digit",
  });
  function render(data) {
    const expanded = new Set([...card.querySelectorAll("details[open]")].map((d) => d.dataset.key));
    function section(key, glyph, label, value, ...content) {
      const summary = el("summary", "", icon("mdi:" + glyph), el("span", "", label),
        value == null ? null : el("strong", "", value), icon("mdi:chevron-down"));
      const details = el("details", "thermal-section thermal-" + key, summary, ...content);
      details.dataset.key = key;
      details.open = expanded.has(key);
      return details;
    }
    const { text, glyph, state, hint } = learningStatus(data);
    const header = el("div", "thermal-header", title,
      el("small", "learning-status " + state, icon(glyph), text));
    const forecast = data.current;
    const observation = observationNote(data);
    let message = hint && !observation && (data.count || !data.live_heat) ? note(hint) : null;
    if (data.holding) message = note("Maintien en température");
    if (forecast) {
      const arrival = forecast.arrival * 1000;
      const day = date.format(arrival);
      message = el("div", "thermal-eta", icon("mdi:clock-outline"),
        el("span", "", "Température cible atteinte vers", el("small", "", "Confiance " + ui.confidence[forecast.confidence])),
        el("strong", "", clock.format(arrival), day === date.format() ? null : el("small", "", day)));
    }
    if (data.slow_heating) message = el("p", "thermal-warning", "Chauffe insuffisante · Vérifiez le circuit de chauffage et la vanne.");

    // Both series use the same zero and scale, even when only one section is open.
    const speeds = [...data.heating, ...data.cooling_by_gap].map((band) => band.rate);
    const min = Math.min(0, ...speeds);
    const span = Math.max(0, ...speeds) - min || 1;
    const heatingSection = section("heating", "trending-up", "Chauffe", rate(data.speed),
      rates(true, data.heating, min, span), comfort(data.preheat));
    const coolingSection = section("cooling", "trending-down", "Refroidissement",
      rate(data.cooling_now ?? data.cooling), rates(false, data.cooling_by_gap, min, span));
    const inertiaSection = section("inertia", "timer-outline", "Inertie après arrêt",
      data.gain == null ? null : increase(data.gain),
      el("div", "thermal-detail thermal-metrics", data.peaks ? stat("Délai du pic", data.lag, minutes)
        : note("En attente d’un premier arrêt."), stat("Dépassement", data.overshoot, increase)));
    const clear = button("Réinitialiser", reset, "mdi:restore");
    const hasData = data.count || data.peaks || data.rests || data.live_heat || data.preheat?.recent.length;
    recalculate.disabled = panel.dirty || panel.conflict || data.loading || data.recalculating;
    clear.disabled = recalculate.disabled || !hasData;
    card.replaceChildren(header, el("div", "thermal-room", message,
      observation ? el("div", "thermal-pause",
        icon(data.pause_reason ? "mdi:pause-circle-outline" : "mdi:weather-sunny"), observation) : null,
      heatingSection, coolingSection, inertiaSection,
      panel.admin ? el("footer", "", el("div", "thermal-actions", recalculate, clear),
        data.recalculating ? note("Recalcul en cours…") : feedback) : null));
  }
  const receive = (results) => {
    if (signal.aborted) return;
    const data = results[room.id];
    if (data) render(data);
    else card.replaceChildren(title, note(panel.admin ? "En attente de données" : "Apprentissage indisponible."));
  };
  panel.watchLearning(signal, room.id, receive,
    () => card.replaceChildren(title, note("Apprentissage indisponible.")));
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
    el("div", "legend", ...legend.map((name, i) => el("small", "", el("span", classes[i]), name)),
      el("small", "", "Chauffe en % du temps connu")),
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
    let learned = 0, loading = false, missing = false;
    for (const item of buffers.values()) {
      const data = results?.[item.room.id];
      if (!data) missing = true;
      else if (data.loading) loading = true;
      else if (data.learned) learned++;
      const { text, glyph, state, hint } = learningStatus(data);
      const { status, tip, room } = item;
      const warning = !!data?.slow_heating;
      item.learning = warning ? "Chauffe insuffisante" : text;
      updateLabel(item);
      status.className = "learning-status " + (warning ? "warning" : state);
      const label = data?.learned ? text : "Apprentissage · " + text;
      status.label = room.name + " · " + (warning ? item.learning : label);
      status.querySelector("ha-icon").icon = warning ? "mdi:alert" : glyph;
      status.hidden = false;
      const info = warning ? label : observationNote(data) || hint;
      tip.replaceChildren(el("strong", "", item.learning), ...(info ? [el("span", "", info)] : []));
    }
    total.classList.toggle("ready", !missing && !loading && learned > 0);
    total.textContent = missing ? "Indisponible" : loading ? "Chargement…"
      : learned + "/" + buffers.size + (buffers.size === 1 ? " pièce" : " pièces");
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

const pointsFor = (history, id, map) =>
  Array.from(history.get(id) || [], ([t, s]) => [t, known(s) ? map(s) : null]).sort(
    (a, b) => a[0] - b[0],
  );
const sequence = (points, until) => {
  if (!points.length) return points;
  return [...points, [until, points.at(-1)[1]]];
};

function projectDecisions(history, decision, roomId) {
  const decisions = pointsFor(history, decision, (s) =>
    s.a?.room_id === roomId ? { ...s.a, source: s.s } : null,
  );
  const snapshots = decisions.filter(([, s]) => s);
  const target = [];
  for (const [t, s] of decisions) {
    const degrees = s ? numeric(setpoint(s)) : null;
    const last = target.at(-1)?.[1];
    if (degrees === last) continue;
    // ECharts ends a step at the preceding sample when it encounters null.
    // Hold the last setpoint up to the gap, never across it.
    if (degrees === null && last != null) target.push([t, last]);
    target.push([t, degrees]);
  }
  return { target, snapshots, events: journalEvents(snapshots) };
}

function projectSeries(history, { room, sensors, humidity, inputs, target, start, until, ui }) {
  const readings = new Map([...inputs].map((id) => [id, pointsFor(history, id, (s) => numeric(s.s))]));
  const air = sensors.temperature
    ? pointsFor(history, sensors.temperature, (s) => ui.sensorTemperature(s.s, s.a))
    : pointsFor(history, room.climate, (s) => numeric(s.a?.current_temperature));
  const wet = humidity
    ? pointsFor(history, humidity, (s) => numeric(s.s))
    : pointsFor(history, room.climate, (s) => numeric(s.a?.current_humidity));
  const activity = pointsFor(history, room.climate, ui.heatingAction);
  const heating = heatWindow(activity, start, until);
  const series = [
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
              : ui.temp(Math.round(v * 10) / 10),
    }));
  return { readings, series, heating };
}

function renderChart(chart, visible, { stamp, heating, start, end, time }) {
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

function describe(c, slot, { states, profile, readings, t }) {
  if (c.alias) return c.alias;
  const entity = c.entity_id;
  const id = Array.isArray(entity) ? entity[0] : entity;
  const label = states[id]?.attributes.friendly_name || id;
  const state = (v) => ({ on: "actif", off: "inactif" })[v] || String(v);
  if (id === "schedule.internal") {
    const expected = c.attribute === "target" ? profile(c.state) : state(c.state);
    if (c.attribute === "target" && c.state === slot)
      return "Créneau " + profile(slot) + " actif sur le planning interne";
    return (
      "Planning interne · " +
      expected +
      " demandé · " +
      (slot == null ? "plage libre" : c.attribute === "target" ? profile(slot) : "actif")
    );
  }
  if (c.condition === "numeric_state" && label) {
    const at = (entity) => {
      const values = readings.get(entity);
      return values?.[indexAt(values, t)]?.[1];
    };
    const reading = c.attribute || c.value_template ? null : at(id);
    const bound = (v) => at(v) ?? states[v]?.attributes.friendly_name ?? v;
    const unit = states[id]?.attributes.unit_of_measurement || "";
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
function renderChecks(context, title, items, codes, slot, variant) {
  const { room, commonRules, s, el, note, icon, profile, temp, button, priority } = context;
  const group = el("div", "checks", el("h3", "", title));
  items.forEach((item, j) => {
    const code = codes[j],
      held = code === outcome.held || code === outcome.heldUnavailable,
      match = code === outcome.match || held;
    const shared = !!item.targets;
    const applied = match && (variant || (shared
      ? s.source !== "gap" && s.analysis.base[0] !== "schedule"
      : s.source === "rule"));
    const label = held ? "Maintenue"
      : applied
      ? variant
        ? "Retenue"
        : shared && s.source === "rule" ? "Avant règle locale" : "Appliquée"
      : match
        ? item.minimum ? "Minimum atteint" : "Sans anticipation"
        : code == null
          ? "Non évaluée"
          : code === outcome.noSlot
            ? "Plage libre"
            : code === outcome.unavailable
              ? "Indisponible"
              : "Non retenue";
    const data = el("div", "rule-info");
    if (held) {
      const reason = code === outcome.heldUnavailable ? "Donnée indisponible." : "Conditions non remplies.";
      data.append(note(reason + " Durée minimale de " + item.min_duration + " min en cours."));
    } else if (code === outcome.noSlot)
      data.append(
        note("Aucun créneau actif pour ce profil."),
      );
    else if (code === outcome.unavailable) data.append(note("Entrée indisponible ou condition en erreur."));
    else if (code == null) data.append(note(codes.at(-1) === outcome.unavailable
      ? "Une règle précédente a suspendu l’envoi des consignes."
      : "Évaluation arrêtée à la première correspondance."));
    else {
      const conditions = [item.conditions].flat().filter((c) => c.enabled !== false);
      conditions.forEach((c, k) => {
        const pass = match || k < code,
          skipped = !match && k > code;
        const sign = icon(pass ? "mdi:check" : skipped ? "mdi:minus" : "mdi:close");
        sign.classList.add(pass ? "pass" : skipped ? "skipped" : "issue");
        const text = el("span", "", describe(c, slot, context));
        const result = pass ? "Validée" : skipped ? "Non évaluée" : "Échouée";
        text.setAttribute("aria-label", result + " · " + text.textContent);
        data.append(el("div", "outcome", sign, text, skipped ? note(result) : null));
      });
      if (match && !variant && item.minimum && s.source === "gap") {
        data.append(note("La consigne du thermostat est déjà supérieure au minimum."));
      } else if (match && !variant) {
        const target = shared ? item.targets[room.id] : item.profil || item.temperature;
        const action = item.minimum ? "Minimum" : target === null ? "Planning"
          : typeof target === "string" ? profile(target) : "Température fixe";
        const [before, after] = shared ? [s.analysis.planned, s.analysis.base[1]] : [s.analysis.base[1], s.target];
        data.append(
          el(
            "div",
            "outcome",
            el("span", "spacer", action),
            el("span", "amount", temp(before) + " → " + temp(after)),
          ),
        );
      }
    }
    data.hidden = !match;
    const trigger = button(variant ? item.name : item.nom, () => {
      data.hidden = !data.hidden;
      update();
    }, priority(variant ? j : (shared ? commonRules : room.rules).indexOf(item)));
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
  if (live) {
    layout.classList.add("live");
    showLearning(panel, layout, signal, ui, room);
  }
  // Household sessions receive no editable plans, rules or condition inputs.
  const info = panel.analysisInfo?.[room.id];
  const common = (panel.saved.common_rules || []).filter(
    (rule) => rule.enabled !== false && Object.hasOwn(rule.targets, room.id),
  );
  const local = (room.rules || []).filter((rule) => rule.enabled !== false);
  const decision = panel.decisionSensor(room);
  if (decision || panel.admin) layout.append(body);
  const watched = (info?.entities || []).filter((id) => panel.ha.states[id]?.attributes.device_class === "humidity");
  const sensors = panel.measurementSensors(room);
  const humidity = sensors.humidity || (watched.length === 1 ? watched[0] : null);
  const inputs = new Set();
  for (const item of [...common, ...local, ...(room.plans || []).slice(1)]) {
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
  function update() {
    if (signal.aborted) return;
    const until = Math.min(end, Date.now());
    // Keep decision references stable across ambient sensor updates.
    if (!target) ({ target, snapshots, events } = projectDecisions(history, decision, room.id));
    ({ readings, series, heating } = projectSeries(history, {
      room, sensors, humidity, inputs, target, start, until, ui,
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
      renderChart(chart, series.filter((s) => !hidden.has(s.id)), { stamp, heating, start, end, time });
    }
    if (!decision && !panel.admin) return;
    // Ambient samples should not rebuild the journal or collapse an open rule.
    const current = selected === null ? snapshots.at(-1) : snapshots[indexAt(snapshots, stamp)];
    if (lastDecision === current && lastCount === events.length) return;
    lastDecision = current;
    lastCount = events.length;
    journal.hidden = !events.length;
    renderJournal(i);
    renderDecision(i, current);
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
    const title = passive(s)
      ? s.manual ? "Pilotage manuel" : sources[s.source]
      : s.target == null ? "Décision en attente" : "Pourquoi " + temp(s.target) + " ?";
    const planned = a?.planned_name || (a?.slot == null ? "Plage libre"
      : typeof a.slot === "number" ? "Fixe" : profile(a.slot));
    const context = [
      a?.common_name || (a?.base?.[0] !== "schedule" ? sources[a?.base?.[0]] : a?.present ? "Présent" : null),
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
        a ? " · " + planned + (a.slot == null && a.planned != null ? " par défaut" : "") : "",
        context.length ? note(context.join(" · ")) : null,
      ),
      a?.planned != null ? el("span", "amount", temp(a.planned)) : null,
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
      body.push(note("Chauffe anticipée" +
        " · " + temp(p.target) + " pour " + time(p.due * 1000) +
        " · Durée estimée " + Math.round(p.minutes) + " min"));
    } else if (s.source === "forced") {
      body.push(note("Le profil forcé est prioritaire sur le planning et les règles."));
    } else if (!panel.admin) {
      body.push(note(name(s)));
    } else if (a && (a.definition === info.definition || (!a.common && a.definition === info.local_definition))) {
      const proof = { ...ui, states: panel.ha.states, readings, room, commonRules: panel.saved.common_rules, t, s };
      if (room.plans.length > 1)
        body.push(renderChecks(proof, "Variantes", room.plans.slice(1), a.variants, a.standard, true));
      if (a.base && a.common?.length && common.length)
        body.push(renderChecks(proof, "Règles communes", common, a.common, a.slot, false));
      if (a.base && local.length && a.rules?.length)
        body.push(renderChecks(proof, "Règles par ordre de priorité", local, a.rules, a.slot, false));
      if (a.base && (!a.common || !common.length) && !local.length)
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
    const verdict = paused || s.source === "gap"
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
          passive(s)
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
