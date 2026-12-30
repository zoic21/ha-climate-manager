// Loaded on demand by Analysis and the open thermostat's timeline.
import { mountDrawer } from "./drawer.js";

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
@media(max-width:550px){main:has(.heat-view){padding-block:4px 8px}}
.heat-view{--heat:#f48817;--rest:color-mix(in srgb,var(--primary-text-color) 9%,var(--card-background-color));--warm:color-mix(in srgb,var(--heat) 14%,var(--card-background-color));--amber:color-mix(in srgb,var(--heat) 59%,var(--primary-text-color));font-variant-numeric:tabular-nums}
.heat-view .tools,.heat-head,.heat-caption,.heat-title,.heat-view .totals,.heat-view .room-name,.learning-total{display:flex;align-items:center}
.heat-view .tools,.heat-head,.heat-caption,.heat-view .totals{justify-content:space-between}
.heat-view .tools{gap:4px;padding:0 2px 9px}
.heat-view .tools ha-dropdown{display:block;max-width:100%}
.heat-view .tools ha-dropdown ha-button{display:block}
.heat-view .tools ha-dropdown ha-button::part(base){font-size:20px;font-weight:600;letter-spacing:-.4px;padding-inline:0;color:var(--primary-text-color);gap:4px}
.heat-view .tools .weekdays{flex:none;grid-template-columns:repeat(3,60px);background:var(--rest);border-radius:14px;padding:3px}
.heat-view .weekdays ha-button::part(base){font-size:14px;min-height:36px;color:var(--secondary-text-color);border-radius:11px}
.heat-view .weekdays ha-button.selected::part(base){color:var(--primary-color);background:var(--card-background-color);box-shadow:0 1px 5px #0001}
.heat-view .tools ha-button::part(start){display:none}
.heat-view ha-card{border-radius:var(--signature-card-border-radius,21px);border:1px solid var(--signature-card-border-color,color-mix(in srgb,var(--primary-text-color) 5%,transparent));box-shadow:var(--signature-card-box-shadow,var(--ha-card-box-shadow,0 2px 10px #00000009))}
.heat-view .heat-summary{gap:0;padding:19px 24px 12px;background:radial-gradient(ellipse at 86% 30%,color-mix(in srgb,var(--heat) 7%,transparent),transparent 63%),var(--card-background-color)}
.heat-head{gap:4px}
.heat-title{gap:13px}
.heat-title .room-symbol{width:50px;height:50px;border-radius:16px;background:var(--warm);color:var(--amber)}
.heat-title h2{font-size:23px;font-weight:600;letter-spacing:-.5px}
.heat-title small{display:block;margin-top:3px;font-size:14px}
.heat-view .peak,.heat-view .live-time{position:relative;display:flex;align-items:center;gap:6px;cursor:pointer;font:inherit;color:var(--primary-color);border:0;background:none;padding:0;white-space:nowrap;--mdc-icon-size:16px}
.heat-view .peak{padding:10px 15px;border-radius:24px;color:var(--amber);background:var(--warm);font-size:14px;font-weight:500;flex:none}
.heat-view .peak:after,.heat-view .live-time:after{content:"";position:absolute;inset:50% 0 auto;transform:translateY(-50%);height:44px}
.heat-view .peak:hover{box-shadow:inset 0 0 0 1px var(--heat)}
.heat-view .peak small{font-size:inherit;color:inherit;font-weight:400}
.heat-signal{--height:130px;position:relative;height:calc(var(--height) + 32px);margin:10px 3px 4px;direction:ltr}
.heat-signal input{appearance:none;position:absolute;inset:0;width:100%;height:100%;opacity:0;margin:0;cursor:crosshair;touch-action:pan-y}
.heat-signal input::-webkit-slider-thumb{appearance:none;width:1px;height:100%}
.heat-signal input::-moz-range-thumb{width:1px}
.heat-signal:has(input:focus-visible){outline:2px solid var(--primary-color);outline-offset:3px;border-radius:6px}
.heat-bars{position:absolute;inset:32px 0 0;display:flex;justify-content:space-around;align-items:center}
.heat-bars i{position:relative;width:min(5px,calc(57% / var(--bars)));border-radius:6px;background:linear-gradient(#ffb648,#ff8207);box-shadow:0 0 12px #ffae3566}
.heat-view .heat-bars .resting{height:5px;background:var(--secondary-text-color);opacity:.35;box-shadow:none}
.heat-bars .unknown{height:18%;box-shadow:none}
.heat-signal .needle{position:absolute;inset:23px auto 0 var(--at);width:1.5px;background:var(--primary-text-color);opacity:.78;transform:translateX(-50%)}
.heat-signal .dot{position:absolute;top:calc(32px + var(--height) * var(--phase));left:var(--at);transform:translate(-50%,-50%);width:15px;height:15px;border-radius:50%;background:var(--heat);border:3px solid var(--card-background-color);box-shadow:0 0 0 5px #ffb03145,0 2px 9px #8f4e1660}
.heat-signal time{position:absolute;top:0;left:clamp(var(--half),var(--at),100% - var(--half));transform:translateX(-50%);background:var(--primary-text-color);color:var(--card-background-color);white-space:nowrap;padding:5px 9px;font-size:13px;line-height:16px;border-radius:9px;font-weight:600}
.heat-scale{position:relative;display:flex;align-items:center;justify-content:space-between;height:22px;font-size:13px;color:var(--secondary-text-color)}
.heat-scale>span:not(:first-child){position:absolute;transform:translateX(-50%)}
.heat-view .live-time{gap:3px;--mdc-icon-size:14px}
.heat-view .live-time:disabled{color:inherit;cursor:default}
.heat-caption{gap:4px;margin:20px 4px 11px;flex-wrap:wrap}
.heat-caption h3{font-size:18px;font-weight:600;letter-spacing:-.3px}
.learning-total{gap:4px;font-size:14px;color:var(--secondary-text-color);--mdc-icon-size:16px}
.learning-total strong{font-weight:500;white-space:nowrap}
.heat-rooms{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
.heat-view .heat-row{--pad:16px;--size:38px;position:relative;display:grid;gap:0;padding:0}
.heat-view .heat-row[data-activity=heating]{background:radial-gradient(ellipse 75% 100% at top left,color-mix(in srgb,var(--heat) 8%,transparent),transparent),var(--card-background-color)}
.heat-view .comparison-row{display:block;align-self:stretch;width:100%}
.heat-view .comparison-row::part(base){border:0;height:100%;border-radius:var(--signature-card-border-radius,21px)}
.heat-view .comparison-row::part(label){padding:0;text-align:left;white-space:normal;height:100%}
.heat-content{display:flex;flex-direction:column;justify-content:space-between;gap:16px;height:100%;padding:var(--pad)}
.heat-view .room-name{display:grid;grid-template-columns:var(--size) 1fr 18px;gap:8px;overflow-wrap:anywhere;line-height:1.2;font-size:16px;font-weight:600;letter-spacing:-.25px}
.heat-view .room-name .room-symbol{align-self:start;width:var(--size);height:var(--size);background:color-mix(in srgb,#81909b 16%,transparent);color:color-mix(in srgb,#81909b 75%,var(--primary-text-color));border-radius:var(--signature-icon-border-radius,12px)}
.heat-view [data-activity=heating] .room-symbol{background:var(--warm);color:var(--amber)}
.heat-pulse{display:flex;align-items:center;gap:2px;flex:none;margin-left:auto}
.heat-pulse i{height:5px;width:3px;background:var(--heat);border-radius:3px;opacity:.7}
.heat-pulse i:nth-child(2){height:13px;margin-top:-3px;opacity:1}
.heat-pulse i:nth-child(3){height:10px;margin-top:3px;opacity:1}
.heat-view .room-name>ha-icon{justify-self:end;--mdc-icon-size:15px}
.heat-row:not([data-activity=heating]) .heat-pulse,.heat-row:not([data-activity=unknown]) .room-name>ha-icon{display:none}
.heat-row[data-activity=unknown] .room-name{color:var(--secondary-text-color)}
.heat-view .learning-status{position:absolute;left:calc(var(--pad) - 7px);top:calc(var(--pad) + var(--size) - 36px);--ha-icon-button-size:44px;width:44px;height:44px;--mdc-icon-size:13px;color:var(--secondary-text-color)}
.heat-view .learning-status ha-icon{display:grid;place-items:center;transform:translate(-7px,10px);height:20px;width:20px;border-radius:50%;background:var(--card-background-color);border:2px solid var(--card-background-color);box-shadow:inset 0 0 0 9px color-mix(in srgb,currentColor 16%,transparent)}
.heat-view ha-tooltip{--max-width:min(280px,100vw - 24px)}
.heat-view ha-tooltip strong{display:block;font-weight:500}
.heat-view ha-tooltip span{display:block;margin-top:4px;font-weight:400}
.heat-view .learning-status.warning{color:var(--orange-color,#ff9800)}
.heat-view .totals{margin-top:auto;align-items:baseline;gap:3px;white-space:nowrap}
.heat-view .totals strong{font-size:31px;line-height:1;letter-spacing:-.8px;font-weight:600}
.heat-view .totals .unit{font-size:.58em;letter-spacing:normal;color:var(--secondary-text-color);font-weight:400}
.heat-view .totals small{font-size:14px;font-weight:400}
.heat-strip{position:relative;display:block}
.heat-view.pinned .heat-strip:before{content:"";position:absolute;bottom:calc(100% + 1px);left:var(--at);transform:translateX(-50%);border:4px solid transparent;border-top-color:var(--primary-text-color);border-bottom:0}
.heat-view .heat-track{display:block;position:relative;overflow:hidden;border-radius:6px;height:9px}
.heat-view .heat-track>span{position:absolute;inset-block:0;min-width:1px}
.heat-view .heating{background:var(--heat);z-index:1}
.heat-view .resting{background:var(--rest)}
.heat-view .unknown{background:repeating-linear-gradient(120deg,transparent 0 3px,color-mix(in srgb,var(--secondary-text-color) 64%,transparent) 3px 4px)}
.heat-view .legend{justify-content:center;gap:6px 16px;margin:14px 0 0}
.heat-view .legend span{width:15px;height:7px}
.heat-view>.muted{margin:8px 0}
@container(max-width:900px){.heat-view .live-time .suffix{display:none}}
@container(max-width:850px){
 .heat-view .heat-summary{padding:14px 16px 10px}
 .heat-title h2{font-size:20px}
 .heat-view .peak small{display:none}
 .heat-signal{--height:105px}
 .heat-rooms{gap:9px}
 .heat-view .heat-row{--pad:11px;--size:32px}
 .heat-content{gap:13px}
 .heat-view .room-name{gap:7px;grid-template-columns:var(--size) 1fr 15px;font-size:14px}
 .heat-view .totals strong{font-size:25px}
 .heat-view .totals small{font-size:12px}
 .heat-pulse{gap:1.5px}
 .heat-pulse i{width:2.5px}
}
@container(max-width:675px){
 .heat-rooms{grid-template-columns:repeat(2,minmax(0,1fr))}
 .heat-view .tools{padding:0 0 5px}
 .heat-view .heat-summary{padding:11px 14px 8px}
 .heat-view .tools ha-dropdown ha-button::part(base){font-size:16px;gap:1px}
 .heat-view .tools .weekdays{grid-template-columns:repeat(3,44px);gap:0}
 .heat-view .weekdays ha-button::part(base){min-height:33px;font-size:12px}
 .heat-title .room-symbol{display:none}
 .heat-title h2{font-size:17px}
 .heat-title small{font-size:12px}
 .heat-view .peak{font-size:12px;gap:4px;padding:9px 10px}
 .heat-signal{--height:76px;margin-block:4px 0}
 .heat-signal time{font-size:12px;padding:4px 8px}
 .heat-signal .dot{width:13px;height:13px}
 .heat-scale,.heat-view .legend small{font-size:11px}
 .heat-caption{margin:11px 2px 8px}
 .heat-caption h3{font-size:15px}
 .learning-total{font-size:12px}
 .learning-total .suffix{display:none}
 .heat-view .heat-row{--pad:9px}
 .heat-content{gap:8px}
 .heat-view .heat-track,.heat-view .legend span{height:7px}
 .heat-view .legend{gap:2px 12px;margin-top:10px}
}
@container(max-width:350px){
 .heat-view .tools ha-dropdown ha-button::part(base){font-size:14px}
 .heat-view .heat-summary{padding:11px 10px 8px}
 .heat-title h2{font-size:15px}
 .heat-title small,.heat-view .peak,.learning-total,.heat-view .totals small{font-size:11px}
 .heat-view .peak{padding-inline:7px}
 .heat-view .peak ha-icon,.learning-total ha-icon{display:none}
 .heat-signal{--height:72px}
 .heat-rooms{gap:7px}
 .heat-view .heat-row{--pad:9px;--size:30px}
 .heat-view .totals strong{font-size:22px}
 .heat-view .room-name{font-size:13px;column-gap:5px}
 .heat-view .learning-status{left:0}
}
.thermal .learning-status{display:flex;gap:5px;align-items:center;line-height:1.4;margin-top:2px}
.learning-status ha-icon{flex:none}
.learning-status.ready,.learning-total .ready{color:color-mix(in srgb,var(--success-color) 65%,var(--primary-text-color))}
.thermal-pause{display:flex;align-items:center;gap:8px;color:var(--secondary-text-color);font-size:14px;line-height:1.4;overflow-wrap:anywhere;text-wrap:balance}
.thermal-pause ha-icon{flex:none;--mdc-icon-size:18px}
.learning-status.collecting{color:color-mix(in srgb,var(--orange-color,#ff9800) 61%,var(--primary-text-color))}

.inspection{container-type:inline-size}
.room-analysis{display:grid;align-items:start;gap:12px;container:analysis / inline-size}
.room-analysis ha-card{--ha-card-border-radius:var(--signature-card-border-radius,20px)}
.room-analysis .analysis-body{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(345px,100%),1fr));gap:12px}
.room-analysis .analysis-body>ha-card{container-type:inline-size;padding:16px 18px 5px;gap:10px;font-size:14px}
.analysis-body .thermal-room{display:flex;flex-direction:column;flex:1}
.analysis-body h2{font-size:17px;font-weight:600}
.analysis-body footer{margin-top:auto;border-top:1px solid var(--divider-color)}
.analysis-body footer:empty,.analysis-body footer .muted:empty,.analysis-body:empty{display:none}
.analysis-body footer ha-button::part(base){font-size:13px;padding:5px 0;--mdc-icon-size:16px}
.analysis-body .muted,.thermal-pause{font-size:13px}
.thermal-header,.thermal-eta{display:flex;align-items:center;gap:10px}
.thermal-header{justify-content:space-between;flex-wrap:wrap;gap:4px}
.thermal-header .learning-status{font-size:12px;--mdc-icon-size:16px}
.thermal-room{font-size:14px;line-height:1.4;--surface:color-mix(in srgb,var(--primary-text-color) 4%,transparent)}
.thermal-room strong{font-weight:500}
.thermal-room small{display:block;font-weight:400}
.thermal-room>.muted{padding-bottom:6px;margin-bottom:6px}
.thermal-room>.muted:before{content:"ⓘ";color:var(--warning-color);margin-right:6px}
.thermal-warning{color:var(--error-color);margin-bottom:6px}
.thermal-eta{border-radius:14px;padding:13px 12px;margin-bottom:12px;background:color-mix(in srgb,var(--primary-color) 9%,transparent)}
.thermal-eta ha-icon{color:var(--primary-color);flex:none;--mdc-icon-size:21px}
.thermal-eta.excess{background:var(--surface)}
.thermal-eta.excess ha-icon{color:var(--secondary-text-color)}
.thermal-eta strong{font-size:27px;font-weight:600;margin-inline-start:auto;white-space:nowrap;letter-spacing:-.6px}
.thermal-eta strong small{letter-spacing:normal;text-align:end}
.thermal-eta span{font-weight:600;text-wrap:balance}
.thermal-speeds{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-bottom:12px}
.thermal-section{position:relative;display:grid;justify-items:center;align-content:center;gap:4px;
 border:0;border-radius:14px;padding:10px 3px;color:inherit;font:inherit;cursor:pointer;background:var(--surface)}
.thermal-section:is(:hover,[aria-expanded=true]){background:color-mix(in srgb,var(--accent) 12%,transparent)}
.thermal-section>span{font-size:12px;color:var(--secondary-text-color)}
.thermal-section[aria-expanded=true]>span{color:color-mix(in srgb,var(--accent) 60%,var(--primary-text-color));font-weight:600}
.thermal-section[aria-expanded=true]::after{content:"";position:absolute;bottom:0;width:30px;height:3px;border-radius:4px;background:var(--accent)}
.thermal-section>strong{font-size:19px;font-weight:600;line-height:1.2}
.thermal-section strong small{display:inline;font-size:12px;white-space:nowrap}
.thermal-section ha-icon{--mdc-icon-size:20px;color:color-mix(in srgb,var(--accent) 87%,var(--primary-text-color))}
.thermal-section .short{display:none}
@container(min-width:420px){
 .thermal-section{grid-template-columns:auto auto;justify-content:center;align-items:center;padding-block:14px}
 .thermal-section>strong{grid-column:1/-1}
}
@container(max-width:379px){
 .thermal-section .long{display:none}
 .thermal-section .short{display:block}
}
.thermal-comfort{border-top:1px solid var(--divider-color)}
@container(max-width:350px){
 .analysis-body h2{font-size:15px}
 .analysis-body footer ha-button::part(base){font-size:12px;gap:4px}
 .thermal-section>strong{font-size:17px}
 .thermal-section>span,.thermal-section strong small{font-size:11px}
 .thermal-eta{font-size:13px;padding:11px 10px;gap:6px}
 .thermal-eta ha-icon{display:none}
 .thermal-eta small{font-size:12px}
 .thermal-eta strong{font-size:23px}
}
@container(max-width:290px){
 .thermal-speeds{gap:4px}
 .analysis-body footer ha-button::part(base){font-size:11px}
}
.thermal-heating{--accent:var(--orange-color,#ff9800)}
.thermal-cooling{--accent:var(--blue-color,#2196f3)}
.thermal-inertia{--accent:var(--deep-purple-color,#673ab7)}
.thermal-detail{padding:6px 2px;margin-bottom:12px;font-size:13px}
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
.thermal-actions,.decision-actions{display:flex;align-items:center;justify-content:space-between;gap:4px;flex-wrap:wrap}
.comfort-row{display:grid;gap:3px;padding:8px 0;border-top:1px solid var(--divider-color)}
.comfort-row>div{display:flex;flex-wrap:wrap;justify-content:space-between;gap:4px 14px}
.comfort-row>div span{color:var(--primary-color);font-weight:500}
.inspection .history{padding:18px 16px 16px;gap:0;overflow:hidden}
.inspection .sheet-top{padding:0;gap:4px;flex-wrap:nowrap}
.inspection .dates,.inspection .detail-heading,.inspection .proof,.inspection .basis,.inspection .outcome{display:flex;align-items:center;gap:6px}
.inspection .dates{margin-left:auto;--ha-icon-button-size:44px;flex:none;gap:0}
.inspection .date-button{position:relative}
.inspection .date-button>span{display:flex;align-items:center;gap:4px;white-space:nowrap;border:1px solid var(--divider-color);background:var(--card-background-color);border-radius:11px;padding:0 12px;font-size:13px;height:38px;--mdc-icon-size:16px}
.inspection .date-button ha-icon{margin-right:4px;color:var(--secondary-text-color)}
.inspection .date-button ha-selector{position:absolute;inset:50% 0 auto;transform:translateY(-50%);height:56px;opacity:0}
.inspection .date-button:focus-within{outline:2px solid var(--primary-color);border-radius:11px}
.inspection .sheet-picker ha-button::part(base){padding:0 5px;font-weight:600}
.inspection .sheet-top .room-symbol{border-radius:12px}
.inspection .keys{display:flex;margin-bottom:16px}
.inspection .keys ha-button{flex:1}
.inspection .keys ha-button+ha-button{border-left:1px solid var(--divider-color)}
.inspection .keys ha-button::part(base){width:100%;padding:4px 10px;justify-content:start;color:var(--primary-text-color);gap:10px}
.inspection .keys .room-symbol{width:36px;height:36px;border-radius:12px;color:var(--series);--mdc-icon-size:19px;background:color-mix(in srgb,var(--series) 11%,transparent)}
.inspection .keys .muted-series .room-symbol{color:var(--secondary-text-color);background:var(--secondary-background-color)}
.metric{display:grid;gap:2px;text-align:left;white-space:nowrap}
.metric-name{display:flex;gap:4px;align-items:center;color:var(--secondary-text-color);font-size:13px;font-weight:400;--mdc-icon-size:15px}
.metric strong{font-size:26px;line-height:1.12;letter-spacing:-.6px;font-weight:600}
.metric small{font-size:.64em;font-weight:400;color:var(--secondary-text-color);letter-spacing:normal}
.inspection .history ha-chart-base{display:block;width:100%}
.inspection .history .muted{margin:8px 0}
.curves{position:relative}
.tracks,.overlays{margin-inline:42px 12px;position:relative}
.overlays{position:absolute;inset:0 0 6px;pointer-events:none}
.cursor,.change{position:absolute;top:0;width:max-content;white-space:nowrap;transform:translateX(-50%);border:0;border-radius:8px;font:inherit;font-size:12px;line-height:22px;padding:0 8px}
.cursor{left:clamp(17px,var(--marker),100% - 17px);background:var(--primary-text-color);color:var(--card-background-color);opacity:1}
.cursor:enabled{pointer-events:auto;cursor:pointer}
.cursor:enabled:after{content:" ×";margin-left:2px}
.curves:has(ha-chart-base[hidden]){height:25px}
.curves:has(ha-chart-base[hidden]) .overlays:before{display:none}
.change{left:clamp(41px,var(--delta),100% - 41px);background:color-mix(in srgb,#ff8900 14%,var(--card-background-color));color:color-mix(in srgb,#ff8200 66%,var(--primary-text-color))}
.overlays:before,.overlays:after{content:"";position:absolute;top:22px;bottom:0;left:var(--marker);border-left:1px solid var(--secondary-text-color);opacity:.6}
.overlays:after{display:none}
.overlays:has(.change:not([hidden])):after{display:block;left:var(--delta);height:calc(var(--step-y,52px) - 22px);border-left:1px dashed #ff8900}
.step-point{position:absolute;left:var(--delta);top:var(--step-y);width:9px;height:9px;border-radius:50%;transform:translate(-50%,-50%);background:#f28512;border:1.5px solid var(--card-background-color)}
.change[hidden]+.step-point{display:none}
.wave{display:flex;align-items:center;height:32px;position:relative}
.wave ha-icon{position:absolute;right:calc(100% + 13px);--mdc-icon-size:16px;color:#ff9000}
.wave .heating{height:100%}
.wave i{position:absolute;top:50%;transform:translate(-50%,-50%);pointer-events:none;width:3px;border-radius:4px;background:#ff9000}
.wave .idle{height:5px;background:radial-gradient(ellipse 1.6px 2.5px at center,color-mix(in srgb,var(--secondary-text-color) 29%,transparent) 85%,transparent) repeat-x 0 50% / 5.3px 5px}
.tracks .unknown{height:10px;background:repeating-linear-gradient(120deg,var(--divider-color) 0 2px,transparent 2px 5px)}
.ticks{position:relative;height:28px;font-size:12px;color:var(--secondary-text-color)}
.ticks span{position:absolute;top:3px;transform:translateX(-50%);white-space:nowrap}
.profiles{position:relative;height:35px}
.profiles>*{position:absolute;top:0;bottom:0}
.profiles .unknown{height:100%}
.period{container-type:inline-size;display:flex;align-items:center;justify-content:center;gap:5px;padding:0;overflow:hidden;cursor:pointer;border:0;border-radius:8px;border-inline:1px solid var(--card-background-color);font:inherit;font-size:13px;font-weight:600;background:color-mix(in srgb,var(--accent) 15%,transparent);color:color-mix(in srgb,var(--accent) 70%,var(--primary-text-color))}
.period:is(.chosen,:hover){box-shadow:inset 0 0 0 1px currentColor}
.period ha-icon{--mdc-icon-size:16px;flex:none}
.period span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:65%}
.period small{font-size:12px;font-weight:400;white-space:nowrap;margin-left:4px}
@container(max-width:170px){.period small{display:none}}
@container(max-width:80px){.period span{display:none}}
@container(max-width:19px){.period ha-icon{display:none}}
.inspection .analysis-body .detail-heading{padding:0;min-height:0}
.inspection .analysis-body .basis{padding:2px 0}
.inspection .analysis-body .basis strong{color:color-mix(in srgb,var(--accent) 68%,var(--primary-text-color))}
.inspection .analysis-body .basis .room-symbol{width:37px;height:37px;border-radius:12px}
.inspection .analysis-body .proof{padding:0 0 6px;gap:6px;border:0;color:var(--secondary-text-color);--mdc-icon-size:16px}
.analysis-body .proof.conform ha-icon{color:var(--success-color)}
.inspection .detail-at{font-size:12px}
.drawer .detail.inspection{padding:6px 10px 12px}
.decision-rules>.muted{padding:0 15px 10px}
.inspection .journal{--ha-row-item-padding-inline:12px;--ha-row-item-padding-block:8px;--ha-row-item-gap:9px}
.inspection .journal .room-symbol{width:29px;height:29px;--mdc-icon-size:17px}
.inspection .journal ha-list-item-button::part(headline){overflow-wrap:anywhere}
.inspection .journal time,.inspection .amount{font-variant-numeric:tabular-nums;font-weight:500;white-space:nowrap;align-self:center}
.inspection .journal time{margin-inline-start:7px;font-size:13px}
.inspection ha-list-item-button.current{background:color-mix(in srgb,var(--primary-color) 13%,transparent)}
.inspection .detail-heading{padding:13px 15px;justify-content:space-between;min-height:53px;flex-wrap:wrap}
.inspection .detail-heading .paging{display:flex;align-items:center;--ha-icon-button-size:40px}
.inspection .detail-heading:has(.paging){padding-block:5px}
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
@container analysis (max-width:710px){
 .inspection .analysis-body>ha-card{padding:13px 14px 3px;gap:8px}
 .inspection .history{padding:12px 10px}
 .inspection .sheet-picker ha-button::part(base){font-size:16px;min-height:44px;gap:5px}
 .inspection .sheet-top .room-symbol{height:30px;width:30px;--mdc-icon-size:17px}
 .inspection .today,.inspection .keys .room-symbol{display:none}
 .inspection .keys{gap:4px;margin-bottom:8px}
 .inspection .keys ha-button+ha-button{border:0}
 .inspection .keys ha-button::part(base){padding:4px 2px;gap:0}
 .inspection .keys ha-button::part(start){display:none}
 .metric-name{font-size:11px;gap:3px}
 .metric-name:before{content:"";width:7px;height:7px;border-radius:50%;background:var(--series)}
 .metric-name ha-icon{display:none}
 .metric strong{font-size:19px}
 .period small{display:none}
 .wave i{width:2.5px}
 .ticks{font-size:11px}
 .inspection .rule-info{margin-left:3px;padding-left:10px}
}
@container(max-width:520px){
 .inspection .sheet-top{gap:0;margin-inline-start:-8px}
 .inspection .dates>ha-icon-button{display:none}
 .inspection .date-button>span{height:34px;padding-inline:7px;font-size:12px}
 .inspection .sheet-picker ha-button::part(base){padding:0;gap:5px}
 .room-analysis{gap:10px}
}
@container(max-width:347px){
 .inspection .sheet-top .room-symbol,.inspection .date-button ha-icon{display:none}
 .inspection .sheet-picker ha-button::part(base){font-size:15px}
 .inspection .history{padding-inline:7px}
 .metric strong{font-size:17px}
 .metric-name{font-size:10px}
 .inspection .keys{gap:0}
 .inspection .keys ha-button:first-child{flex:1.2}
 .inspection .detail-at{font-size:11px}
}
`;

function metricValue(el, value) {
  const match = /^(.*?)( (?:°C(?:\/h)?|%|h))(.*)$/.exec(value);
  return match ? el("strong", "", match[1], el("small", "", match[2]), match[3]) : el("strong", "", value);
}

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

// Each span keeps its exact duration. Only the decorative strokes depend on
// screen width. Unknown valve states must never look like idle time.
function drawHeating(track, spans, { el, icon, time, percent }) {
  track.replaceChildren(icon("mdi:fire"));
  for (const { from, until, value } of spans) {
    const kind = value === 1 ? "heating" : value === 0 ? "idle" : "unknown";
    const band = el("span", kind);
    band.style.width = percent(until - from);
    const label = value === 1 ? "En chauffe" : value === 0 ? "Au repos" : "État inconnu";
    band.title = time(from) + " – " + time(until) + " · " + label;
    track.append(band);
  }
  paintStrokes(track);
}

function paintStrokes(track) {
  const width = track.clientWidth;
  if (!width) return;
  // Snap boundaries to a single grid. Sub-pixel cycles can share a cell,
  // but must never each force an extra stroke into that cell.
  const cells = Math.max(1, Math.floor(width / (width < 480 ? 4.4 : 5.3)));
  let offset = 0;
  for (const band of track.querySelectorAll("span")) {
    const start = Math.round(offset);
    offset += cells * parseFloat(band.style.width) / 100;
    if (!band.classList.contains("heating")) continue;
    const count = Math.round(offset) - start;
    band.replaceChildren(...Array.from({ length: count }, (_, i) => {
      const stroke = document.createElement("i");
      stroke.style.left = (start + i + 0.5) * 100 / cells + "%";
      const phase = Math.sin(Math.PI * (i + 0.5) / count);
      stroke.style.height = 7 + (width < 480 ? 13 : 18) * phase ** 0.83 * Math.min(1, 0.48 + count * 0.105) + "px";
      return stroke;
    }));
  }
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
    const label = heating ? "Écart entre la consigne et la pièce" : "Écart entre intérieur et extérieur";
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
  let expanded = null;
  function render(data) {
    const tabs = el("div", "thermal-speeds");
    const panels = el("div", "thermal-panels");
    function select(key) {
      expanded = key;
      for (const tab of tabs.children) tab.ariaExpanded = String(tab.dataset.key === key);
      for (const panel of panels.children) panel.hidden = panel.dataset.key !== key;
    }
    function section(key, glyph, label, value, ...content) {
      const tab = el("button", "thermal-section thermal-" + key, icon("mdi:" + glyph),
        el("span", key === "cooling" ? "long" : "", label),
        key === "cooling" ? el("span", "short", "Baisse") : null,
        value == null ? null : metricValue(el, value));
      const details = el("div", "thermal-" + key, ...content);
      details.id = "thermal-detail-" + key;
      tab.type = "button";
      tab.dataset.key = details.dataset.key = key;
      tab.setAttribute("aria-controls", details.id);
      tab.onclick = () => select(expanded === key ? null : key);
      tabs.append(tab);
      panels.append(details);
    }
    const { text, glyph, state, hint } = learningStatus(data);
    const header = el("div", "thermal-header", title,
      el("small", "learning-status " + state, icon(glyph), state === "ready" ? "Terminé" : text));
    const { current: forecast, reading } = data;
    const observation = observationNote(data);
    let message = hint && !observation && (data.count || !data.live_heat) ? note(hint) : null;
    let eta;
    if (data.slow_heating) {
      message = el("p", "thermal-warning", "Chauffe insuffisante · Vérifiez le circuit de chauffage et la vanne.");
    } else if (forecast) {
      const arrival = forecast.arrival * 1000;
      const day = date.format(arrival);
      eta = el("div", "thermal-eta", icon("mdi:clock-outline"),
        el("span", "", reading ? temp(reading.target) + " prévus vers" : "Consigne prévue vers",
          reading ? el("small", "", temp(reading.air) + " à " + clock.format(reading.time * 1000)
            + (reading.heating ? " · En chauffe" : " · Au repos")) : null),
        el("strong", "", clock.format(arrival), day === date.format() ? null : el("small", "", day)));
      message = note("Confiance " + ui.confidence[forecast.confidence] +
        (data.cooling_down ? " · Refroidissement" : ""));
    } else if (reading?.heating && reading.air > reading.target) {
      const excess = Math.round((reading.air - reading.target) * 1000) / 1000;
      eta = el("div", "thermal-eta excess", icon("mdi:thermometer-chevron-up"),
        el("span", "", "Consigne dépassée de " + temp(excess),
          el("small", "", temp(reading.air) + " pour " + temp(reading.target) + " · Chauffe en cours")));
      message = note("Retour à " + temp(reading.target) + " non estimé pendant la chauffe.");
    } else if (data.holding) {
      message = note("Maintien en température");
    } else if (data.cooling_down) {
      message = note("Retour à la consigne non estimé pour le moment.");
    }

    // Both series use the same zero and scale, even when only one section is open.
    const speeds = [...data.heating, ...data.cooling_by_gap].map((band) => band.rate);
    const min = Math.min(0, ...speeds);
    const span = Math.max(0, ...speeds) - min || 1;
    section("heating", "trending-up", "Chauffe", rate(data.speed),
      rates(true, data.heating, min, span), comfort(data.preheat));
    section("cooling", "trending-down", "Refroidissement",
      rate(data.cooling_now ?? data.cooling), rates(false, data.cooling_by_gap, min, span));
    section("inertia", "timer-outline", "Inertie",
      data.gain == null ? null : increase(data.gain),
      el("div", "thermal-detail thermal-metrics", data.peaks ? stat("Délai du pic", data.lag, minutes)
        : note("En attente d’un premier arrêt."), stat("Dépassement", data.overshoot, increase)));
    const clear = button("Réinitialiser", reset, "mdi:restore");
    const hasData = data.count || data.peaks || data.rests || data.live_heat || data.preheat?.recent.length;
    recalculate.disabled = panel.dirty || panel.conflict || data.loading || data.recalculating;
    clear.disabled = recalculate.disabled || !hasData;
    select(expanded);
    const focus = card.querySelector(".thermal-section:focus")?.dataset.key;
    card.replaceChildren(header, el("div", "thermal-room", eta, tabs, panels, message,
      observation ? el("div", "thermal-pause",
        icon(data.pause_reason ? "mdi:pause-circle-outline" : "mdi:weather-sunny"), observation) : null,
      panel.admin ? el("footer", "", el("div", "thermal-actions", recalculate, clear),
        data.recalculating ? note("Recalcul en cours…") : feedback) : null));
    if (focus) tabs.querySelector('[data-key="' + focus + '"]').focus({ preventScroll: true });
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

// Count simultaneous calls for heat before grouping them into visual strokes.
// Changes at the same instant are applied together, including at the left edge.
function simultaneousHeat(rooms) {
  const changes = new Map();
  for (const { spans } of rooms) {
    let previous = null;
    for (const { from, value } of spans) {
      if (!changes.has(from)) changes.set(from, { at: from, heating: 0, reporting: 0 });
      const step = changes.get(from);
      step.heating += Number(value) - Number(previous);
      step.reporting += Number(value !== null) - Number(previous !== null);
      previous = value;
    }
  }
  const steps = [...changes.values()].sort((a, b) => a.at - b.at);
  let heating = 0, reporting = 0, peak = null;
  for (const step of steps) {
    heating += step.heating;
    reporting += step.reporting;
    step.heating = heating;
    step.reporting = reporting;
    if (heating > (peak?.heating ?? 0)) peak = step;
  }
  return { steps, peak };
}

// Only the centre line undulates. Stroke length reflects the simultaneous
// demand in this slice. Keep short peaks visible even on a week-long view.
const waveCentre = (x) => 0.5 - 0.08 * Math.sin(2 * Math.PI * (3.1 * x - 0.12))
  + 0.055 * Math.sin(2 * Math.PI * (5.2 * x + 0.22));

function drawDemand(bars, steps, start, period, rooms, el) {
  const width = bars.clientWidth;
  if (!width || !steps.length) return;
  const count = Math.max(1, Math.round(width / (width < 560 ? 6.2 : 7.8)));
  const interval = period / count;
  let index = 0;
  const bins = Array.from({ length: count }, (_, i) => {
    const end = start + (i + 1) * interval;
    let from = start + i * interval, known = 0, sum = 0, high = 0;
    while (from < end) {
      const current = steps[index];
      const until = Math.min(end, steps[index + 1]?.at ?? end);
      if (current.reporting) {
        known += until - from;
        sum += current.heating * (until - from);
        high = Math.max(high, current.heating);
      }
      if (steps[index + 1]?.at === until) index++;
      from = until;
    }
    return known ? (sum / known * 0.65 + high * 0.35) / rooms : null;
  });
  bars.style.setProperty("--bars", count);
  bars.replaceChildren(...bins.map((value, i) => {
    const stroke = el("i", value === null ? "unknown" : value ? "" : "resting");
    stroke.style.top = (waveCentre((i + 0.5) / count) - 0.5) * 100 + "%";
    if (value) {
      const level = 0.6 * value + 0.2 * ((bins[i - 1] ?? value) + (bins[i + 1] ?? value));
      stroke.style.height = Math.max(6, level ** 0.68 * 72) + "%";
      stroke.style.opacity = Math.min(1, 0.45 + 1.25 * level);
    }
    return stroke;
  }));
}

function heatSelector(view, rooms, period, panel, signal, ui, updateLabel) {
  const { el, icon, symbol } = ui;
  const week = period > DAY;
  const timeZone = panel.ha.config.time_zone;
  const clock = new Intl.DateTimeFormat("fr-FR", { timeZone, hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
  const date = new Intl.DateTimeFormat("fr-FR", { timeZone, day: "2-digit", month: "2-digit" });
  const title = el("h2"), subtitle = el("small"), peakText = el("span"), peakTime = el("small");
  const peakButton = el("button", "peak", icon("mdi:chart-timeline-variant"), peakText, peakTime);
  const liveClock = el("span");
  const live = el("button", "live-time", icon("mdi:clock-outline"), el("span", "suffix", "Maintenant ·"), liveClock);
  live.ariaLabel = "Revenir à maintenant";
  const bars = el("div", "heat-bars"), stamp = el("time");
  const input = el("input");
  Object.assign(input, { type: "range", min: 0, max: period, step: 1, ariaLabel: "Heure de comparaison" });
  const scale = el("div", "heat-scale");
  const card = el("ha-card", "heat-summary",
    el("div", "heat-head", el("div", "heat-title", symbol("mdi:fire"), el("div", "", title, subtitle)), peakButton),
    el("div", "heat-signal", bars, el("span", "needle"), el("span", "dot"), stamp, input), scale);
  card.hidden = true;
  let start, end, selected = null, steps = [], peak;
  const redraw = () => drawDemand(bars, steps, start, period, rooms.size, el);
  const observer = new ResizeObserver(redraw);
  observer.observe(bars);
  signal.addEventListener("abort", () => observer.disconnect(), { once: true });
  function when(at) {
    if (week) return date.format(at) + " · " + clock.format(at);
    return (date.format(at) === date.format(end) ? "" : "Hier · ") + clock.format(at);
  }
  function select(at, refresh = false) {
    selected = at == null || at >= end ? null : Math.max(at, start);
    const t = selected ?? end;
    const x = (t - start) / period;
    const label = when(t);
    if (stamp.textContent !== label) {
      stamp.textContent = label;
      stamp.style.setProperty("--half", stamp.offsetWidth / 2 + "px");
    }
    view.style.setProperty("--at", x * 100 + "%");
    view.style.setProperty("--phase", waveCentre(x));
    view.classList.toggle("pinned", selected !== null);
    live.disabled = selected === null;
    let heating = 0, resting = 0;
    for (const item of rooms.values()) {
      const value = item.points[indexAt(item.points, t)]?.[1] ?? null;
      if (value === 1) heating++;
      if (value === 0) resting++;
      const activity = value === null ? "unknown" : value ? "heating" : "resting";
      if (!refresh && item.tile.dataset.activity === activity) continue;
      item.tile.dataset.activity = activity;
      item.activity = value === null ? "Sans données" : value ? "En chauffe" : "Au repos";
      updateLabel(item);
    }
    const missing = rooms.size - heating - resting;
    title.textContent = missing === rooms.size ? "Sans données"
      : heating ? heating + (heating === 1 ? " pièce" : " pièces") + " en chauffe" : "0 pièce en chauffe";
    subtitle.textContent = missing === rooms.size ? "Aucun relevé à cette heure"
      : resting + " au repos" + (missing ? " · " + missing + " sans données" : "");
    input.value = t - start;
    input.ariaValueText = label + " · " + title.textContent + " · " + subtitle.textContent;
  }
  input.oninput = () => select(start + input.valueAsNumber);
  input.onkeydown = (event) => {
    const delta = { ArrowLeft: -1, ArrowDown: -1, ArrowRight: 1, ArrowUp: 1, PageUp: 60, PageDown: -60 }[event.key];
    if (delta) {
      event.preventDefault();
      select((selected ?? end) + delta * 60000);
    }
  };
  peakButton.onclick = () => select(peak.at);
  live.onclick = () => select(null);
  function paint(until) {
    end = until;
    start = end - period;
    ({ steps, peak } = simultaneousHeat(rooms.values()));
    card.hidden = false;
    peakButton.hidden = !peak;
    if (peak) {
      peakText.textContent = "Pic · " + peak.heating + (peak.heating === 1 ? " pièce" : " pièces");
      peakTime.textContent = week ? when(peak.at) : (date.format(peak.at) === date.format(end) ? "à " : "hier à ") + clock.format(peak.at);
    }
    liveClock.textContent = (week ? date : clock).format(end);
    const first = el("span", "", week ? date.format(start) : when(start).replace(" · ", " "));
    const ticks = [first];
    const spacing = week ? DAY * 2 : period === DAY ? 6 * 3600000 : 2 * 3600000;
    const offset = week ? 0 : panel.today().minute * 60000 % spacing;
    for (let t = end - offset - end % 60000; t > start; t -= spacing) {
      const x = (t - start) / period;
      if (x < 0.25 || x > 0.8) continue;
      const tick = el("span", "", week ? date.format(t) : clock.format(t).replace(/^0/, "").replace(":00", " h"));
      tick.style.left = x * 100 + "%";
      ticks.splice(1, 0, tick);
    }
    scale.replaceChildren(...ticks, live);
    select(selected, true);
    redraw();
  }
  return { card, paint };
}

function showHeating(panel, host, signal, ui) {
  const { el, note, button, icon, symbol, roomIcon, iconButton, heatingAction } = ui;
  const hours = panel.historyHours ?? 24;
  const period = hours * 3600000;
  const format = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone,
    ...(hours === 168 ? { day: "2-digit", month: "2-digit" } : {}),
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  });
  const open = (i) => {
    panel.historyDate = null;
    panel.navigate(2, i);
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
  const notice = note("Chargement de l’historique…");
  const legend = ["En chauffe", "Au repos", "Sans données"];
  const classes = ["heating", "resting", "unknown"];
  const buffers = new Map();
  const total = el("strong", "", "Chargement…");
  const summary = el("div", "learning-total", icon("mdi:check-circle-outline"), "Apprentissage ", total);
  const saved = new Map(panel.saved.rooms.map((r) => [r.id, r]));
  const rows = panel.config.rooms.map((r, i) => {
    const room = saved.get(r.id);
    const track = el("span", "heat-track");
    const duration = el("strong", "", "—"), percent = el("small", "", "—");
    percent.title = "Chauffe en % du temps connu";
    const name = el("span", "room-name", symbol(roomIcon(panel.ha, room || r)),
      el("span", "room-label", (room || r).name),
      el("span", "heat-pulse", ...Array.from({ length: 4 }, () => el("i"))), icon("mdi:help-circle-outline"));
    const line = button(el("span", "heat-content", name,
      el("span", "totals", duration, percent), el("span", "heat-strip", track)), () => open(i));
    line.className = "comparison-row";
    line.variant = "neutral";
    const tile = el("ha-card", "heat-row", line);
    if (!room) {
      line.querySelector(".totals").replaceChildren(note("À enregistrer"));
      return tile;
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
    buffers.set(room.climate, { samples: new Map(), track, duration, percent, line, tile, room, status, tip });
    tile.append(status, tip);
    return tile;
  });
  const view = el("div", "heat-view");
  const wave = heatSelector(view, buffers, period, panel, signal, ui, updateLabel);
  view.append(
    el("div", "tools", panel.allRooms(open), el("div", "weekdays", ...periods)),
    notice, wave.card,
    el("div", "heat-caption", el("h3", "", "Temps de chauffe"), buffers.size ? summary : null),
    el("div", "heat-rooms", ...rows),
    el("div", "legend", ...legend.map((name, i) => el("small", "", el("span", classes[i]), name))),
  );
  host.replaceChildren(el("style", "", css), view);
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
  function updateLabel({ line, room, learning = "Chargement…", duration, percent, activity }) {
    const stats = duration.textContent === "—" ? null
      : "Chauffe " + duration.textContent + " · " + percent.textContent + " du temps connu";
    line.accessibleLabel = [room.name, learning, activity, stats].filter(Boolean).join(" · ");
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
    total.replaceChildren(missing ? "Indisponible" : loading ? "Chargement…" : learned + "/" + buffers.size,
      ...(!missing && !loading ? [el("span", "suffix", buffers.size === 1 ? " pièce" : " pièces")] : []));
  }
  panel.watchLearning(signal, null, updateLearning, () => updateLearning(null));
  let frame, timer;
  function paint() {
    frame = null;
    if (signal.aborted) return;
    const end = Date.now(), start = end - period;
    for (const data of buffers.values()) {
      const { samples, track, duration, percent } = data;
      if (!data.points) data.points = [...samples].sort(([a], [b]) => a - b);
      // A rolling window needs only one state from before its left edge.
      const first = indexAt(data.points, start);
      if (first > 0) {
        for (const [t] of data.points.splice(0, first)) samples.delete(t);
      }
      const { spans, knownMs, heatedMs } = heatWindow(data.points, start, end);
      data.spans = spans;
      const minutes = Math.round(heatedMs / 60000);
      duration.replaceChildren("—");
      percent.textContent = "—";
      if (knownMs) {
        if (minutes < 60) {
          duration.replaceChildren(heatedMs && !minutes ? "< 1" : String(minutes), el("span", "unit", " min"));
        } else {
          duration.replaceChildren(Math.floor(minutes / 60), el("span", "unit", " h "),
            String(minutes % 60).padStart(2, "0"));
        }
        const ratio = 100 * heatedMs / knownMs;
        percent.textContent = ratio.toLocaleString("fr-FR", { maximumFractionDigits: ratio > 99 || ratio < 1 ? 1 : 0 }) + " %";
      }
      track.replaceChildren(...spans.map(({ from, until, value }) => {
        const index = value === null ? 2 : 1 - value;
        const segment = el("span", classes[index]);
        segment.style.left = (from - start) / period * 100 + "%";
        segment.style.width = (until - from) / period * 100 + "%";
        segment.title = legend[index] + " · " + format.format(from) + " – " + format.format(until);
        return segment;
      }));
    }
    wave.paint(end);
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
  return { target, decisions, snapshots, events: journalEvents(snapshots) };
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
    ["temp", "Température", "#098ce0", air, "mdi:thermometer"],
    ["target", "Consigne", "#f28512", target, "mdi:target"],
    ["humidity", "Humidité", "#11988d", wet, "mdi:water-outline"],
    ["heat", "Chauffe", "#ff920b", activity, "mdi:fire"],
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

// Use a single elapsed-time scale for both HA plots and the two tracks.
// Keep the grids stable as HA replaces series but merges the axis options.
function renderChart(chart, visible, { start, until, time, slim }) {
  const lines = visible.filter((s) => s.id !== "heat");
  const wet = lines.some((s) => s.id === "humidity");
  const dry = lines.some((s) => s.id !== "humidity");
  const top = 36;
  const height = slim ? 148 : 202;
  const lower = top + (dry ? height + 18 : 0);
  const wetHeight = dry ? 76 : height;
  const bounds = { left: 42, right: 12, containLabel: false };
  chart.hidden = !lines.length;
  if (chart.hidden) return;
  chart.height = ((wet ? lower + wetHeight : top + height) + 6) + "px";
  const style = getComputedStyle(chart);
  const color = style.getPropertyValue("--secondary-text-color").trim();
  const divider = style.getPropertyValue("--divider-color").trim();
  chart.options = {
    animation: false,
    useUTC: true,
    dataZoom: [],
    grid: [
      { ...bounds, top, height: dry ? height : 1 },
      { ...bounds, top: wet ? lower : top, height: wet ? wetHeight : 1 },
    ],
    xAxis: [0, 1].map((gridIndex) => ({
      type: "time", gridIndex, show: false, min: start, max: until,
      axisLabel: { formatter: time },
      axisPointer: { label: { formatter: ({ value }) => time(value) } },
    })),
    yAxis: [dry, wet].map((show, i) => ({
      type: "value", gridIndex: i, show, scale: true, position: "left",
      minInterval: i ? 1 : 0.5, splitNumber: i && dry ? 2 : 4,
      min: ({ min }) => i ? Math.max(0, Math.floor(min - 1)) : Math.floor((min - 0.2) * 2) / 2,
      max: ({ max }) => i ? Math.min(100, Math.ceil(max + 1)) : Math.ceil((max + 0.2) * 2) / 2,
      axisLabel: { hideOverlap: true, fontSize: 11, color,
        formatter: (v) => v.toLocaleString("fr-FR") + (i ? " %" : "°") },
      splitLine: { lineStyle: { color: divider } },
    })),
    tooltip: { trigger: "axis", confine: true, axisPointer: { type: "line" } },
  };
  chart.data = lines.map((s) => {
    const step = s.id === "target";
    const axis = s.id === "humidity" ? 1 : 0;
    return {
      id: s.id, name: s.name, type: "line", data: s.data, color: s.color,
      xAxisIndex: axis, yAxisIndex: axis,
      showSymbol: s.points.length === 1, symbolSize: 6, connectNulls: false,
      step: step ? "end" : false,
      sampling: step ? undefined : "minmax",
      lineStyle: { width: axis ? 1.7 : step ? 2 : 2.5, type: step ? "dashed" : "solid" },
      areaStyle: step ? undefined : { color: {
        type: "linear", x: 0, y: 0, x2: 0, y2: 1,
        colorStops: [{ offset: 0, color: s.color + "3b" }, { offset: 1, color: s.color + "02" }],
      } },
      tooltip: { valueFormatter: s.format },
    };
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
    button,
    note,
    symbol,
    roomIcon,
    temp,
    profile,
    profileTheme,
    manualTheme,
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
  const time = (stamp) => stamp === end ? "24:00" : formatter.format(stamp);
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
    return i < 0 ? [] : [[r.name, () => panel.navigate(2, i), roomIcon(panel.ha, r)]];
  });
  const dayLabel = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.zone, day: "numeric", month: "short", year: "numeric",
  }).format(start);
  const dateButton = el("div", "date-button", dateField,
    el("span", "", icon("mdi:calendar-month-outline"),
      live ? el("span", "today", "Aujourd’hui · ") : null, dayLabel));
  const top = el("div", "sheet-top", panel.roomHeading(room, rooms, "var(--primary-color)"),
    el("div", "dates",
      iconButton("Jour précédent", "chevron-left", () => selectDate(dayOffset(date, -1))),
      dateButton, next));
  const graph = el("div", "plot"),
    journal = el("div", "journal"),
    rules = el("div", "decision-rules"),
    details = el("ha-card", "explanation");
  const body = el("div", "analysis-body");
  const notice = el("div");
  const layout = el("div", "room-analysis", top, el("ha-card", "history", notice, graph), body);
  host.replaceChildren(el("style", "", css), layout);
  if (live) {
    layout.classList.add("live");
    showLearning(panel, body, signal, ui, room);
  }
  // Household sessions receive no editable plans, rules or condition inputs.
  const info = panel.analysisInfo?.[room.id];
  const common = (panel.saved.common_rules || []).filter(
    (rule) => rule.enabled !== false && Object.hasOwn(rule.targets, room.id),
  );
  const local = (room.rules || []).filter((rule) => rule.enabled !== false);
  const decision = panel.decisionSensor(room);
  if (decision || panel.admin) body.prepend(details);
  let opener;
  function dismiss() {
    panel.inspectionDrawer?.remove();
    panel.inspectionDrawer = null;
    if (!signal.aborted && opener?.isConnected) opener.focus({ preventScroll: true });
  }
  function inspect(title, content) {
    if (!panel.inspectionDrawer) {
      opener = panel.shadowRoot.activeElement;
      panel.inspectionDrawer = mountDrawer(panel, ui, { title, onClose: dismiss, expanded: true });
      panel.inspectionDrawer.body.classList.add("inspection");
    }
    const drawer = panel.inspectionDrawer;
    drawer.setTitle(title);
    drawer.body.replaceChildren(content);
    drawer.body.scrollTop = 0;
    drawer.close.focus({ preventScroll: true });
  }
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
  let readings, target, heating, decisions;
  const hidden = new Set(["humidity"]);
  const chart = el("ha-chart-base");
  chart.selectMode = "point";
  chart.zoomSlider = "never";
  const keys = el("div", "keys");
  const cursor = el("button", "cursor"), change = el("div", "change");
  cursor.type = "button";
  cursor.onclick = () => {
    selected = null;
    renderSelection();
  };
  const overlays = el("div", "overlays", cursor, change, el("span", "step-point"));
  const plot = el("div", "curves", chart, overlays);
  const positionStep = () => {
    if (change.hidden || !chart.chart || chart.hidden) return;
    const y = chart.chart.convertToPixel({ yAxisIndex: 0 }, Number(change.dataset.target));
    if (Number.isFinite(y)) overlays.style.setProperty("--step-y", y + "px");
  };
  chart.addEventListener("chart-setup", () => {
    sharpenChart(chart);
    chart.chart?.on("rendered", positionStep);
    positionStep();
  }, { signal });
  const wave = el("div", "wave"), ticks = el("div", "ticks"), profiles = el("div", "profiles");
  const tracks = el("div", "tracks", wave, ticks, profiles);
  let snapshots = [], events = [], series = [], selected = null, page = 0, raw = false, redraw, timer;
  const pageSize = 7;
  let lastDecision, lastCount, until, slim;
  const percent = (ms) => 100 * ms / (until - start) + "%";
  const onSelect = (stamp) => {
    selected = Math.max(start, Math.min(stamp, until));
    renderSelection();
  };
  chart.addEventListener("chart-select", (e) => {
    if (Number.isFinite(e.detail?.start)) onSelect(e.detail.start);
  });
  // HA defers canvas resizing. Resize in the same frame as the tracks so
  // rotating a tablet cannot leave a narrow chart above full-width periods.
  const observer = new ResizeObserver(() => {
    if (signal.aborted || !series.length) return;
    if (slim !== (graph.clientWidth < 560)) renderPlot();
    else paintStrokes(wave);
    if (!chart.hidden && chart.clientWidth && chart.chart) {
      sharpenChart(chart);
      if (chart.chart.getWidth() !== chart.clientWidth || chart.chart.getHeight() !== chart.clientHeight)
        chart.chart.resize();
    }
  });
  observer.observe(graph);
  function update() {
    if (signal.aborted) return;
    until = Math.max(start + 1, Math.min(end, Date.now()));
    // Keep decision references stable across ambient sensor updates.
    if (!target) ({ target, decisions, snapshots, events } = projectDecisions(history, decision, room.id));
    ({ readings, series, heating } = projectSeries(history, {
      room, sensors, humidity, inputs, target, start, until, ui,
    }));
    if (series.length && series.every((s) => hidden.has(s.id))) hidden.clear();
    if (!series.length)
      graph.replaceChildren(note("Aucune mesure enregistrée pour cette journée."));
    else if (!chart.isConnected) graph.replaceChildren(keys, plot, tracks);
    renderSelection();
  }

  function identity(s) {
    if (s.manual) return ["Manuel", manualTheme];
    if (s.source === "window") return [sources.window, ["mdi:window-open-variant", "#657983"]];
    const label = passive(s) ? name(s) : s.profile_name || (s.profile && profile(s.profile)) || name(s);
    return [label, profileTheme(label, s.profile_style || room.profiles?.[s.profile])];
  }

  // This band explains the requested setpoint, including manual changes.
  // Never extrapolate the plan into missing Recorder intervals.
  function renderProfiles(stamp) {
    // Start with an unrecorded interval if the first event follows midnight.
    const periods = [];
    let last;
    if (decisions.length && decisions[0][0] > start) {
      last = { t: start, key: null, end: until };
      periods.push(last);
    }
    for (const [t, s] of decisions) {
      if (t >= until) break;
      const [label, theme] = s ? identity(s) : [];
      const value = s && setpoint(s);
      const key = s && JSON.stringify([label, theme, value]);
      if (last?.key === key) continue;
      if (last) last.end = t;
      last = { t, key, label, theme, value, end: until };
      periods.push(last);
    }
    profiles.replaceChildren();
    profiles.hidden = !periods.length;
    for (const period of periods) {
      const { t, key, label, theme, value, end } = period;
      const band = el(key ? "button" : "span", key ? "period" : "unknown");
      band.style.left = percent(t - start);
      band.style.width = percent(end - t);
      band.title = time(t) + " – " + time(end) + " · " +
        (key ? label + " · " + temp(value) : "Sans historique");
      if (key) {
        band.type = "button";
        band.ariaLabel = band.title;
        band.style.setProperty("--accent", theme[1]);
        band.append(icon(theme[0]), el("span", "", label), el("small", "", temp(value)));
        band.classList.toggle("chosen", selected !== null && stamp >= t && stamp < end);
        band.onclick = () => onSelect(t);
      }
      profiles.append(band);
    }
  }

  function renderPlot() {
    const stamp = selected ?? until;
    slim = graph.clientWidth < 560;
    const visible = series.filter((s) => !hidden.has(s.id));
    renderChart(chart, visible, { start, until, time, slim });
    overlays.style.setProperty("--marker", percent(stamp - start));
    cursor.textContent = time(stamp);
    cursor.disabled = selected === null;
    cursor.title = cursor.disabled ? "" : "Revenir à la dernière mesure";
    cursor.ariaLabel = cursor.disabled ? time(stamp) : time(stamp) + " · " + cursor.title;
    const step = target.findLastIndex(([t, v], i) => t <= until && v != null &&
      target[i - 1]?.[1] != null && target[i - 1][1] !== v);
    change.hidden = step < 0 || hidden.has("target") ||
      Math.abs(target[step][0] - stamp) * tracks.clientWidth / (until - start) < (cursor.disabled ? 82 : 94);
    if (!change.hidden) {
      const [t, v] = target[step];
      const delta = v - target[step - 1][1];
      overlays.style.setProperty("--delta", percent(t - start));
      change.dataset.target = v;
      change.textContent = time(t) + " · " + (delta > 0 ? "+" : "") + temp(Math.round(delta * 100) / 100);
    }
    wave.hidden = !heating.knownMs || hidden.has("heat");
    if (!wave.hidden) drawHeating(wave, heating.spans, { el, icon, time, percent });
    const minutes = (until - start) / 60000;
    const count = slim ? 4 : 8;
    const spacing = [1, 5, 10, 15, 30, 60, 120, 180, 240, 360, 480].find((n) => n * count >= minutes);
    ticks.replaceChildren();
    for (let m = 0; m <= minutes; m += spacing) {
      const label = time(start + m * 60000).replace(/^0(\d):00$/, "$1 h").replace(":00", " h");
      const tick = el("span", "", label);
      tick.style.left = percent(m * 60000);
      ticks.append(tick);
    }
    renderProfiles(stamp);
  }

  function renderSelection() {
    const stamp = selected ?? until;
    if (series.length) {
      keys.replaceChildren(...series.map((s) => {
        const value = s.format(s.points[indexAt(s.points, stamp)]?.[1]);
        const muted = hidden.has(s.id);
        const b = button(el("span", "metric",
          el("span", "metric-name", s.name, muted ? icon("mdi:eye-off-outline") : null),
          metricValue(el, value)), () => {
            if (!hidden.delete(s.id)) {
              if (series.filter((m) => !hidden.has(m.id)).length < 2) return;
              hidden.add(s.id);
            }
            renderSelection();
          }, symbol(s.glyph, s.color));
        b.style.setProperty("--series", muted ? "var(--secondary-text-color)" : s.color);
        b.ariaLabel = s.name + " · " + value;
        b.ariaPressed = !muted;
        b.classList.toggle("muted-series", muted);
        return b;
      }));
      renderPlot();
    }
    if (!decision && !panel.admin) return;
    const point = decisions[indexAt(decisions, stamp)];
    const current = point?.[1] ? point : undefined;
    if (lastDecision === current && lastCount === decisions.length) return;
    lastDecision = current;
    lastCount = decisions.length;
    if (journal.isConnected) renderJournal();
    renderDecision(current);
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
  function renderJournal() {
    const rows = raw ? snapshots : events;
    const i = indexAt(rows, selected ?? until);
    const count = Math.ceil(rows.length / pageSize);
    page = Math.max(0, Math.min(page, count - 1));
    const turn = (n) => {
      page += n;
      renderJournal();
    };
    const pages = count <= 1
      ? note(rows.length + " entrée" + (rows.length === 1 ? "" : "s"))
      : el("div", "paging",
          arrow("Page précédente", true, () => turn(-1), page === 0),
          note(page + 1 + " / " + count),
          arrow("Page suivante", false, () => turn(1), page + 1 >= count));
    const entries = rows.slice(page * pageSize, page * pageSize + pageSize).map(([t, s], n) => {
      const index = page * pageSize + n;
      const clock = el("time", "", time(t));
      clock.slot = "start";
      const mark = symbol(...identity(s)[1]);
      mark.slot = "start";
      const value = el("span", "amount", temp(setpoint(s)));
      value.slot = "end";
      const item = el("ha-list-item-button", i === index ? "current" : "",
        mark, clock, value, icon("mdi:chevron-right", "end"));
      item.headline = s.contact || name(s);
      if (!raw) {
        const before = indexAt(snapshots, t);
        const after = events[index + 1] ? indexAt(snapshots, events[index + 1][0]) : snapshots.length;
        if (after > before + 1) item.supportingText = "× " + (after - before);
      }
      item.wrapHeadline = true;
      item.onclick = () => {
        onSelect(t);
        inspect("Détail de la décision", rules);
      };
      item.setAttribute("aria-label", time(t) + " · " + item.headline + " · " + value.textContent);
      return item;
    });
    const toggle = button(raw ? "Regrouper" : "Détail", () => {
      raw = !raw;
      page = Math.floor(Math.max(indexAt(raw ? snapshots : events, selected ?? until), 0) / pageSize);
      renderJournal();
    }, raw ? "mdi:format-list-group" : "mdi:format-list-bulleted");
    journal.replaceChildren(el("div", "detail-heading", toggle, pages), el("ha-list-nav", "", ...entries));
  }
  const logs = button("Journal des décisions", () => {
    page = Math.floor(Math.max(indexAt(raw ? snapshots : events, selected ?? until), 0) / pageSize);
    renderJournal();
    inspect("Journal des décisions", journal);
  }, "mdi:history");
  function renderDecision(snapshot) {
    if (!snapshot) {
      const message = events.length ? "Aucune décision à cette heure."
        : "Aucune décision enregistrée pour cette journée.";
      details.replaceChildren(note(message));
      rules.replaceChildren(note(message));
      if (events.length) details.append(logs);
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
      symbol("mdi:calendar-clock", profileTheme(planned, room.profiles?.[a?.slot])[1]),
      el(
        "div",
        "spacer",
        s.plan || "Planning",
        a ? " · " + planned + (a.slot == null && a.planned != null ? " par défaut" : "") : "",
        context.length ? note(context.join(" · ")) : null,
      ),
      a?.planned != null ? el("span", "amount", temp(a.planned)) : null,
    );
    const heading = el("div", "detail-heading", el("h2", "", title),
      el("span", "muted detail-at", t === start ? "En début de journée" : "Décision de " + time(t)));
    const [label, theme] = identity(s);
    const subtitle = [
      s.plan ? "Planning " + s.plan : sources[s.source],
      s.source === "gap" ? planned : null,
      s.rule && s.rule !== label ? s.rule : null,
      ...context,
    ].filter((v, i, all) => v && v !== label && all.indexOf(v) === i);
    const summary = el("div", "basis", symbol(...theme), el("div", "spacer",
      el("strong", "", label), subtitle.length ? note(subtitle.join(" · ")) : null));
    summary.style.setProperty("--accent", theme[1]);
    const body = [heading, summary];
    const checks = [basis];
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
    } else if (panel.admin && a && (a.definition === info?.definition || (!a.common && a.definition === info?.local_definition))) {
      const proof = { ...ui, states: panel.ha.states, readings, room, commonRules: panel.saved.common_rules, t, s };
      if (room.plans.length > 1)
        checks.push(renderChecks(proof, "Variantes", room.plans.slice(1), a.variants, a.standard, true));
      if (a.base && a.common?.length && common.length)
        checks.push(renderChecks(proof, "Règles communes", common, a.common, a.slot, false));
      if (a.base && local.length && a.rules?.length)
        checks.push(renderChecks(proof, "Règles par ordre de priorité", local, a.rules, a.slot, false));
      if (a.base && (!a.common || !common.length) && !local.length)
        checks.push(el("div", "checks", note(sources[s.source] || name(s))));
    } else if (panel.admin)
      checks.push(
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
    const proof = el("div", "proof",
      icon(passive(s) ? "mdi:information-outline" : waiting ? "mdi:clock-outline"
        : ok ? "mdi:check" : "mdi:alert-outline"),
      el("div", "spacer", verdict, note("Consigne relevée")),
      el("span", "amount", temp(s.actual)));
    const simple = ok && !waiting && !s.error && s.source === "schedule" && !s.rule;
    const result = simple
      ? el("div", "proof conform", icon("mdi:check"), "Aucune règle prioritaire appliquée")
      : proof.cloneNode(true);
    const actions = el("footer", "decision-actions",
      panel.admin ? button("Voir les règles", () => inspect("Détail de la décision", rules), "mdi:format-list-checks") : null,
      events.length ? logs : null);
    rules.replaceChildren(el("div", "detail-heading", el("h2", "", title), note(time(t))), ...checks,
      ...body.slice(2).map((n) => n.cloneNode(true)), proof,
      button("Journal des décisions", () => logs.click(), "mdi:history"));
    body.push(result, actions);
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
      observer.disconnect();
      dismiss();
      chart.chart?.off("rendered", positionStep);
      cancelAnimationFrame(redraw);
      clearTimeout(timer);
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
  streamHistory(panel, signal, ids, start - 1, end, receive, () => {
    notice.replaceChildren(note("Historique Home Assistant indisponible."));
    update();
  });
}
