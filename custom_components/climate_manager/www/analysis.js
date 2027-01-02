// Loaded on demand by Analysis and the open thermostat's timeline.
import { mountDrawer } from "./drawer.js";
import { forecastView } from "./forecast.js";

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

// The list of rooms and the chart share the same Home Assistant side panel.
function inspector(panel, ui, signal, title, content, { onClose, secondaryAction } = {}) {
  let opener, drawer;
  function dismiss() {
    if (!drawer) return;
    onClose?.();
    drawer.remove();
    drawer = panel.inspectionDrawer = null;
    if (!signal.aborted && opener?.isConnected) opener.focus({ preventScroll: true });
  }
  signal.addEventListener("abort", dismiss, { once: true });
  return () => {
    if (!drawer) {
      opener = panel.shadowRoot.activeElement;
      panel.inspectionDrawer?.dismiss();
      drawer = mountDrawer(panel, ui, { title, onClose: dismiss, expanded: true, secondaryAction });
      drawer.dismiss = dismiss;
      panel.inspectionDrawer = drawer;
      drawer.body.classList.add("inspection");
      drawer.body.append(content);
    }
    drawer.close.focus({ preventScroll: true });
  };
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
.heat-view{--rest:color-mix(in srgb,var(--primary-text-color) 9%,var(--card-background-color));--warm:color-mix(in srgb,var(--climate-heat) 14%,var(--card-background-color));--amber:color-mix(in srgb,var(--climate-heat) 59%,var(--primary-text-color));font-variant-numeric:tabular-nums}
.heat-view .tools,.heat-head,.heat-caption,.heat-title,.heat-view .totals,.heat-view .room-name,.learning-total{display:flex;align-items:center}
.heat-view .tools,.heat-head,.heat-caption,.heat-view .totals{justify-content:space-between}
.heat-view .tools{gap:4px;padding:0 2px 9px}
.heat-view .tools ha-dropdown{display:block;max-width:100%}
.heat-view .tools ha-dropdown ha-button{display:block}
.heat-view .tools ha-dropdown ha-button::part(base){font-size:var(--ha-font-size-xl,20px);font-weight:600;letter-spacing:-.4px;padding-inline:0;color:var(--primary-text-color);gap:4px}
.heat-view .tools .weekdays{flex:none;grid-template-columns:repeat(3,60px);background:var(--rest);border-radius:14px;padding:3px}
.heat-view .weekdays ha-button::part(base){font-size:14px;color:var(--secondary-text-color);border-radius:11px}
.heat-view .weekdays ha-button.selected::part(base){color:var(--primary-color);background:var(--card-background-color);box-shadow:0 1px 5px #0001}
.heat-view .tools ha-button::part(start){display:none}
.heat-view .heat-summary{gap:0;padding:19px 24px 12px;background:radial-gradient(ellipse at 86% 30%,color-mix(in srgb,var(--climate-heat) 7%,transparent),transparent 63%),var(--card-background-color)}
.heat-head{gap:4px}
.heat-title{gap:13px}
.heat-title .room-symbol{width:50px;height:50px;border-radius:var(--signature-icon-border-radius,16px);background:var(--warm);color:var(--amber)}
.heat-title h2{font-size:23px;font-weight:600;letter-spacing:-.5px}
.heat-title small{display:block;margin-top:3px;font-size:14px}
.heat-view .peak,.heat-view .live-time{position:relative;display:flex;align-items:center;gap:6px;cursor:pointer;font:inherit;color:var(--primary-color);border:0;background:none;padding:0;white-space:nowrap;--mdc-icon-size:16px}
.heat-view .peak{padding:10px 15px;border-radius:24px;color:var(--amber);background:var(--warm);font-size:14px;font-weight:500;flex:none}
.heat-view .peak:after,.heat-view .live-time:after{content:"";position:absolute;inset:50% 0 auto;transform:translateY(-50%);height:44px}
.heat-view .peak small{font-size:inherit;color:inherit;font-weight:400}
.heat-signal{--height:130px;position:relative;height:calc(var(--height) + 32px);margin:10px 3px 4px;direction:ltr}
.heat-signal input{appearance:none;position:absolute;inset:0;width:100%;height:100%;opacity:0;margin:0;cursor:crosshair;touch-action:pan-y}
.heat-signal input::-webkit-slider-thumb{appearance:none;width:1px;height:100%}
.heat-signal input::-moz-range-thumb{width:1px}
.heat-signal:has(input:focus-visible){outline:2px solid var(--primary-color);outline-offset:3px;border-radius:6px}
.heat-bars{position:absolute;inset:32px 0 0;display:flex;justify-content:space-around;align-items:center}
.heat-bars i{position:relative;width:min(5px,calc(57% / var(--bars)));border-radius:6px;background:linear-gradient(color-mix(in srgb,var(--climate-heat) 72%,white),var(--climate-heat));box-shadow:0 0 12px color-mix(in srgb,var(--climate-heat) 40%,transparent)}
.heat-view .heat-bars .resting{height:5px;background:var(--secondary-text-color);opacity:.35;box-shadow:none}
.heat-bars .unknown{height:18%;box-shadow:none}
.heat-signal .needle{position:absolute;inset:23px auto 0 var(--at);width:1.5px;background:var(--primary-text-color);opacity:.78;transform:translateX(-50%)}
.heat-signal .dot{position:absolute;top:calc(32px + var(--height) * var(--phase));left:var(--at);transform:translate(-50%,-50%);width:15px;height:15px;border-radius:50%;background:var(--climate-heat);border:3px solid var(--card-background-color);box-shadow:0 0 0 5px color-mix(in srgb,var(--climate-heat) 27%,transparent),0 2px 9px #8f4e1660}
.heat-signal time{position:absolute;top:0;left:clamp(var(--half),var(--at),100% - var(--half));transform:translateX(-50%);background:var(--primary-text-color);color:var(--card-background-color);white-space:nowrap;padding:5px 9px;font-size:13px;line-height:16px;border-radius:9px;font-weight:600}
.heat-scale{position:relative;display:flex;align-items:center;justify-content:space-between;height:22px;font-size:13px;color:var(--secondary-text-color)}
.heat-scale>span:not(:first-child){position:absolute;transform:translateX(-50%)}
.heat-view .live-time{gap:3px;--mdc-icon-size:14px}
.heat-view .live-time:disabled{color:inherit;cursor:default}
.heat-caption{gap:4px;margin:20px 4px 11px;flex-wrap:wrap}
.heat-caption h3{font-size:18px;font-weight:600;letter-spacing:-.3px}
.learning-total{gap:5px;font:inherit;font-size:13px;color:var(--secondary-text-color);--mdc-icon-size:16px;background:none;border:0;padding:0;min-height:44px;margin-block:-8px;cursor:pointer}
.heat-view .learning-status[hidden]{display:none}
.confidence-bars{display:inline-flex;align-items:end;justify-content:center;gap:2px;min-width:18px;color:var(--secondary-text-color);vertical-align:middle}
.confidence-bars.low{color:light-dark(#b85900,#ffb260)}
.confidence-bars.medium{color:light-dark(#967000,#efcf78)}
.confidence-bars.high{color:light-dark(#23854b,#79ce98)}
.confidence-bars i{width:4px;height:7px;background:currentColor;border-radius:2px}
.confidence-bars i:nth-child(2){height:11px}
.confidence-bars i:last-child{height:15px}
.confidence-bars.low i:not(:first-child),.confidence-bars.medium i:last-child{background:var(--divider-color)}
.learning-list{--mdc-icon-size:18px}
.learning-replay{display:flex;align-items:center;flex-wrap:wrap;gap:6px;width:100%}
.learning-replay [role=status]{flex:1;min-width:110px;max-height:20dvh;overflow:auto;overflow-wrap:anywhere;font-size:13px;color:var(--secondary-text-color)}
.learning-replay .room-feedback{flex-basis:100%;text-align:center}
.learning-replay [role=status]:empty{display:none}
.learning-replay ha-button:last-child{margin-inline-start:auto}
@media(max-width:375px){.learning-replay ha-button::part(base){padding-inline:6px;gap:4px}}
.confidence-columns,.confidence-scores{display:flex;align-items:center}
.confidence-columns,.learning-list .muted{color:var(--secondary-text-color);font-size:12px;line-height:1.45}
.confidence-columns{padding-inline-end:44px}
.confidence-columns span:first-child{margin-inline-end:auto}
.confidence-columns span:not(:first-child),.confidence-scores .confidence-bars{width:clamp(55px,15cqi,80px);text-align:center}
.confidence-columns span:last-child,.confidence-scores .confidence-bars:last-child{width:96px}
.learning-list button{display:flex;flex:1;min-width:0;align-items:center;text-align:start;padding:13px 0;width:100%;border:0;background:none;color:inherit;font:inherit;font-weight:500;cursor:pointer;overflow-wrap:anywhere;min-height:71px}
.learning-list .spacer{font-size:var(--signature-name-font-size,1em)}
.learning-list .room-symbol{width:34px;height:34px;margin-inline-end:9px;border-radius:var(--climate-icon-radius);--mdc-icon-size:19px}
.learning-list .muted{padding-top:12px;border-top:1px solid var(--divider-color)}
@container(max-width:330px){
 .learning-list .room-symbol{display:none}
}
.learning-entry,.diagnostic-heading,.diagnostic-title,.diagnostic-level{display:flex;align-items:center;gap:7px}
.learning-entry{gap:0}
.learning-entry+.learning-entry{border-top:1px solid var(--divider-color)}
.thermal-info,.diagnostic-heading ha-icon-button{--ha-icon-button-size:44px;--mdc-icon-size:21px;color:var(--primary-color);flex:none}
.thermal-info{width:44px}
.diagnostic-heading{min-height:44px;gap:12px;overflow-wrap:anywhere}
.diagnostic-heading strong{font-size:18px;font-weight:600;letter-spacing:-.25px}
.diagnostic-heading .room-symbol{width:42px;height:42px;border-radius:var(--climate-icon-radius);--mdc-icon-size:24px}
.diagnostic-heading ha-icon-button{margin-inline:-8px}
.thermal-diagnostics{font-variant-numeric:tabular-nums;font-size:14px;line-height:1.42}
.thermal-diagnostics .muted{font-size:13px;color:var(--secondary-text-color);line-height:1.45;margin:4px 0 0}
.thermal-diagnostics .muted:empty{display:none}
.thermal-diagnostics>.muted{margin-block:10px}
.diagnostic-cards{display:grid;gap:12px;margin-top:16px}
.diagnostic-cards section{border:1px solid var(--divider-color);border-radius:16px;padding:10px 15px 0}
.diagnostic-cards h3{margin:0;font:inherit}
.diagnostic-cards :is(button,summary){display:flex;align-items:center;gap:9px;min-height:44px;width:100%;padding:0;cursor:pointer;text-align:start;
  font:inherit;font-weight:500;list-style:none;border:none;background:none;color:inherit;--mdc-icon-size:18px}
.diagnostic-cards summary::-webkit-details-marker{display:none}
.diagnostic-cards ha-icon{flex:none;color:var(--secondary-text-color)}
.diagnostic-cards .diagnostic-chevron{margin-inline-start:auto}
.diagnostic-cards :is([open]>summary,[aria-expanded=true])>.diagnostic-chevron{transform:rotate(180deg)}
.diagnostic-cards .diagnostic-title{font-size:17px;font-weight:600;letter-spacing:-.2px;margin-bottom:8px}
.diagnostic-title ha-icon:first-child{width:32px;height:32px;display:grid;place-items:center;--mdc-icon-size:20px;
  color:var(--accent);border-radius:11px;background:color-mix(in srgb,var(--accent) 11%,transparent)}
.diagnostic-level{margin-inline-start:auto;font-size:13px;font-weight:500;gap:5px;letter-spacing:0;white-space:nowrap}
.diagnostic-title .diagnostic-chevron{display:none;margin:0}
.diagnostic-cards .compact{padding-block:6px}
.diagnostic-cards .compact .diagnostic-title{margin:0}
.diagnostic-cards .compact .diagnostic-chevron{display:block}
.diagnostic-level .confidence-short,.compact .confidence-full{display:none}
.compact .confidence-short{display:block}
.diagnostic-message{font-size:15px;font-weight:500}
.diagnostic-cards .diagnostic-message+.muted{font-size:14px}
.diagnostic-stats{display:grid;grid-template-columns:1fr 1fr;margin:14px 0}
.diagnostic-stats>div+div{padding-inline-start:16px;border-inline-start:1px solid var(--divider-color)}
.diagnostic-stats small{font-size:13px;font-weight:400;color:var(--secondary-text-color)}
.diagnostic-stats strong{display:block;margin-top:3px;font-size:20px;line-height:1.2;font-weight:600}
.diagnostic-stats strong small{font-size:14px}
.diagnostic-cards .diagnostic-more{color:var(--primary-color);border-top:1px solid var(--divider-color)}
.diagnostic-more .diagnostic-chevron{color:inherit}
.diagnostic-extra{padding-bottom:3px}
.diagnostic-extra>details:first-of-type{background:color-mix(in srgb,var(--primary-text-color) 4%,transparent);border-radius:11px;padding-inline:10px;margin:10px 0 2px}
.diagnostic-points{display:flex;align-items:center;justify-content:space-between;flex:1;gap:4px}
.diagnostic-extra>details:last-child>summary,.diagnostic-cards>details>summary{color:var(--secondary-text-color)}
.diagnostic-cards>details>summary{font-weight:400;padding-inline:4px}
.diagnostic-group{border-top:1px solid var(--divider-color)}
.diagnostic-group h4{display:flex;align-items:center;gap:8px;margin:12px 0 6px;font-size:13px;font-weight:600;--mdc-icon-size:16px}
.diagnostic-cards details>div{padding-bottom:12px}
.diagnostic-cards .diagnostic-explanation .muted+.muted{margin-top:8px}
.thermal-diagnostics .thermal-stat{font-size:13px}
.thermal-diagnostics .thermal-stat strong{font-weight:500;flex:0 1 auto;max-width:62%}
.thermal-diagnostics .thermal-bias{color:inherit}
.thermal-diagnostics .diagnostic-replay{border-top:1px solid var(--divider-color);padding-top:9px}
.diagnostic-extra table{width:100%;border-collapse:collapse;font-size:14px;line-height:1.35}
.diagnostic-extra :is(th,td){text-align:end;padding:7px 0 7px 5px;vertical-align:middle}
.diagnostic-extra th{font-weight:400}
.diagnostic-extra thead th{padding-top:0;font-size:13px;color:var(--secondary-text-color);border-bottom:1px solid var(--divider-color)}
.diagnostic-extra tr>:first-child{text-align:start;padding-left:0}
.diagnostic-errors td:nth-child(2){font-weight:500;white-space:nowrap}
.diagnostic-errors tr>:last-child{text-align:center;width:27%;color:var(--secondary-text-color)}
.diagnostic-extra .thermal-phases{table-layout:fixed;margin-top:10px;font-size:13px}
.thermal-phases :is(th,td){overflow-wrap:anywhere}
.thermal-phases tr+tr{border-top:1px solid var(--divider-color)}
@container(max-width:370px){
 .diagnostic-cards section{padding-inline:12px}
 .diagnostic-cards .diagnostic-title{font-size:16px;gap:6px}
 .diagnostic-cards .diagnostic-message+.muted,.diagnostic-extra table,.diagnostic-points{font-size:13px}
 .diagnostic-extra thead th,.diagnostic-level{font-size:12px}
 .diagnostic-stats>div+div{padding-inline-start:10px}
 .diagnostic-heading{gap:9px}
 .diagnostic-heading .muted{font-size:12px}
}
@container(max-width:352px){
 .diagnostic-title .confidence-full{display:none}
 .diagnostic-title .confidence-short{display:block}
 .diagnostic-title ha-icon:first-child{width:26px;height:26px}
 .diagnostic-stats small{font-size:12px}
 .diagnostic-extra .diagnostic-errors :is(th,td){font-size:12px}
}
.learning-list .learning-state{display:flex;align-items:center;gap:5px;font-size:13px;margin-top:3px;--mdc-icon-size:16px;color:var(--secondary-text-color)}
.learning-list .learning-state strong{font-weight:500}
.learning-list .learning-state.ready{color:var(--success-color)}
.learning-list .learning-state:is(.collecting,.warning){color:color-mix(in srgb,var(--orange-color,#ff9800) 61%,var(--primary-text-color))}
.learning-list small:not(:empty){display:block;font-size:12px;font-weight:400;color:var(--secondary-text-color);margin-top:5px}
.learning-total strong{font-weight:500;white-space:nowrap}
.heat-rooms{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
.heat-view .heat-row{--pad:16px;--size:38px;position:relative;display:grid;gap:0;padding:0}
.heat-view .heat-row[data-activity=heating]{background:radial-gradient(ellipse 75% 100% at top left,color-mix(in srgb,var(--climate-heat) 8%,transparent),transparent),var(--card-background-color)}
.heat-view .comparison-row{--ha-button-border-radius:var(--climate-card-radius);display:block;align-self:stretch;width:100%}
.heat-view .comparison-row::part(base){border:0;height:100%;border-radius:var(--climate-card-radius)}
.heat-view .comparison-row::part(label){padding:0;text-align:left;white-space:normal;height:100%}
.heat-content{display:flex;flex-direction:column;justify-content:space-between;gap:16px;height:100%;padding:var(--pad)}
.heat-view .room-name{display:grid;grid-template-columns:var(--size) 1fr 18px;gap:8px;overflow-wrap:anywhere;line-height:1.2;font-size:var(--signature-name-font-size,16px);font-weight:600;letter-spacing:-.25px}
.heat-view .room-name .room-symbol{align-self:start;width:var(--size);height:var(--size);background:color-mix(in srgb,#81909b 16%,transparent);color:color-mix(in srgb,#81909b 75%,var(--primary-text-color))}
.heat-view [data-activity=heating] .room-symbol{background:var(--warm);color:var(--amber)}
.heat-pulse{display:flex;align-items:center;gap:2px;flex:none;margin-left:auto}
.heat-pulse i{height:5px;width:3px;background:var(--climate-heat);border-radius:3px;opacity:.7}
.heat-pulse i:nth-child(2){height:13px;margin-top:-3px;opacity:1}
.heat-pulse i:nth-child(3){height:10px;margin-top:3px;opacity:1}
.heat-view .room-name>ha-icon{justify-self:end;--mdc-icon-size:15px}
.heat-row:not([data-activity=heating]) .heat-pulse,.heat-row:not([data-activity=unknown]) .room-name>ha-icon{display:none}
.heat-row[data-activity=unknown] .room-name{color:var(--secondary-text-color)}
.heat-view .learning-status{position:absolute;left:calc(var(--pad) - 7px);top:calc(var(--pad) + var(--size) - 36px);--ha-icon-button-size:44px;width:44px;height:44px;--mdc-icon-size:13px;color:var(--secondary-text-color)}
.heat-view .learning-status ha-icon{display:grid;place-items:center;transform:translate(-7px,10px);height:20px;width:20px;border-radius:50%;background:var(--card-background-color);border:2px solid var(--card-background-color);box-shadow:inset 0 0 0 9px color-mix(in srgb,currentColor 16%,transparent)}
.heat-view .learning-status.warning{color:var(--orange-color,#ff9800)}
.heat-view .totals{margin-top:auto;align-items:baseline;gap:3px;white-space:nowrap}
.heat-view .totals strong{font-size:31px;line-height:1;letter-spacing:-.8px;font-weight:600}
.heat-view .totals .unit{font-size:.58em;letter-spacing:normal;color:var(--secondary-text-color);font-weight:400}
.heat-view .totals small{font-size:14px;font-weight:400}
.heat-strip{position:relative;display:block}
.heat-view.pinned .heat-strip:before{content:"";position:absolute;bottom:calc(100% + 1px);left:var(--at);transform:translateX(-50%);border:4px solid transparent;border-top-color:var(--primary-text-color);border-bottom:0}
.heat-view .heat-track{display:block;position:relative;overflow:hidden;border-radius:6px;height:9px}
.heat-view .heat-track>span{position:absolute;inset-block:0;min-width:1px}
.heat-view .heating{background:var(--climate-heat);z-index:1}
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
 .heat-view .room-name{gap:7px;grid-template-columns:var(--size) 1fr 15px;font-size:var(--signature-name-font-size,14px)}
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
 .heat-view .weekdays ha-button::part(base){font-size:12px}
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
 .heat-view .room-name{font-size:var(--signature-name-font-size,13px);column-gap:5px}
 .heat-view .learning-status{left:0}
}
.thermal-pause{display:flex;align-items:center;gap:8px;color:var(--secondary-text-color);font-size:14px;line-height:1.4;overflow-wrap:anywhere;text-wrap:balance}
.thermal-pause ha-icon{flex:none;--mdc-icon-size:18px}
.inspection{container-type:inline-size}
.room-analysis{display:grid;align-items:start;gap:12px;container:analysis / inline-size;--forecast:light-dark(#784bc0,#bd9cfe)}
.room-analysis .analysis-body{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(345px,100%),1fr));gap:12px}
.room-analysis .analysis-body>ha-card{container-type:inline-size;padding:16px 18px 5px;gap:10px;font-size:14px}
.analysis-body .thermal-room{display:flex;flex-direction:column;flex:1}
.analysis-body h2{font-size:17px;font-weight:600}
.analysis-body footer{margin-top:auto;border-top:1px solid var(--divider-color)}
.analysis-body:empty{display:none}
.analysis-body footer ha-button,.analysis-body footer ha-button::part(base){width:100%;text-align:start}
.analysis-body footer ha-button::part(base){font-size:13px;padding:5px 0;--mdc-icon-size:16px}
.analysis-body footer ha-button::part(label){flex:1}
.analysis-body .muted,.thermal-pause{font-size:13px}
.thermal-header,.thermal-eta{display:flex;align-items:center;gap:10px}
.thermal-header{gap:4px}
.analysis-body .thermal-header h2{font-size:clamp(14px,5cqi,17px);letter-spacing:-.3px}
.thermal-header .live-reading{display:flex;white-space:nowrap;margin-inline-start:auto;align-items:center;gap:5px;color:var(--secondary-text-color);font-size:12px}
.live-reading:before{content:"";width:7px;height:7px;background:var(--success-color);border-radius:50%}
.thermal-room{font-size:14px;line-height:1.4;--surface:color-mix(in srgb,var(--primary-text-color) 4%,transparent)}
.thermal-room strong{font-weight:500}
.thermal-room small{display:block;font-weight:400}
.thermal-room>.muted{position:relative;padding-left:22px;margin-bottom:12px}
.thermal-room>.muted:before{content:"ⓘ";position:absolute;left:0;color:var(--secondary-text-color)}
.thermal-room>.muted:has(small){color:inherit}
.thermal-room>.muted small{font-size:inherit;color:var(--secondary-text-color);margin-top:2px}
.thermal-stat span,.thermal-comfort summary{display:flex;align-items:center;gap:6px;--mdc-icon-size:16px}
.thermal-warning{color:var(--error-color);margin-bottom:6px}
.thermal-eta{border-radius:12px;padding:6px 10px;margin-bottom:8px;background:color-mix(in srgb,var(--primary-color) 9%,transparent)}
.thermal-eta ha-icon{color:var(--primary-color);flex:none;--mdc-icon-size:21px}
.thermal-eta.excess{background:var(--surface)}
.thermal-eta.excess ha-icon{color:var(--secondary-text-color)}
.thermal-eta strong{font-size:23px;font-weight:600;margin-inline-start:auto;white-space:nowrap;letter-spacing:-.6px}
.thermal-eta small{font-size:12px;line-height:1.3}
.thermal-eta strong small{letter-spacing:normal;text-align:end}
.thermal-eta>span{font-weight:600;text-wrap:balance}
.eta-confidence{display:grid;place-items:center;cursor:pointer;background:none;border:0;border-radius:8px;padding:0;width:44px;height:44px;flex:none;margin-block:-10px}
.thermal-header ha-tooltip{--max-width:min(32ch,80vw);--ha-tooltip-font-size:13px}
.control-alerts summary{display:flex;align-items:center;gap:8px;list-style:none;cursor:pointer;min-height:44px;font-weight:500}
.control-alerts summary::-webkit-details-marker{display:none}
.forecast-headline[aria-expanded=true] ha-icon:last-child{transform:rotate(180deg)}
.thermal-speeds{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin-bottom:9px}
.thermal-section{display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:4px;text-align:start;padding:8px;border:1px solid transparent;
 border-radius:12px;color:inherit;font:inherit;cursor:pointer;background:var(--surface);font-variant-numeric:tabular-nums}
.thermal-section[aria-expanded=true]{border-color:var(--accent);background:color-mix(in srgb,var(--accent) 10%,transparent)}
.thermal-section>span{grid-area:1/2;font-size:13px;letter-spacing:-.2px;color:var(--secondary-text-color)}
.thermal-section[aria-expanded=true]>span{color:inherit}
.thermal-section>strong{grid-column:1/-1;font-size:20px;font-weight:600;line-height:1.2;letter-spacing:-.5px}
.thermal-section strong small{display:inline;font-size:11px;white-space:nowrap;letter-spacing:0}
.thermal-section ha-icon{--mdc-icon-size:17px;color:var(--accent)}
.thermal-section ha-icon+ha-icon{justify-self:end;grid-area:1/3;--mdc-icon-size:16px;align-self:center;color:var(--secondary-text-color)}
.thermal-section ha-icon:first-child{grid-area:1/1}
.thermal-section[aria-expanded=true] ha-icon+ha-icon,.thermal-comfort[open] summary ha-icon:last-child{transform:rotate(180deg);color:var(--accent)}
@container(max-width:410px){
 .thermal-section{padding:7px;gap:3px}
 .thermal-section>span{grid-column:2/-1;font-size:12px}
 .thermal-section>strong{grid-column:1/3;font-size:18px}
 .thermal-section ha-icon+ha-icon{grid-row:2;--mdc-icon-size:14px}
}
@container(max-width:350px){
 .analysis-body h2{font-size:15px}
 .analysis-body footer ha-button::part(base){font-size:12px;gap:4px}
 .thermal-eta{font-size:13px;gap:6px}
 .thermal-section{padding-inline:5px}
 .thermal-section ha-icon{--mdc-icon-size:15px}
}
@container(max-width:320px){
 .thermal-section ha-icon:first-child{display:none}
 .thermal-section>span{grid-column:1/-1}
 .thermal-section ha-icon+ha-icon{color:var(--accent)}
 .thermal-section>strong{font-size:16px}
 .thermal-section strong small{font-size:10px}
}
@container(max-width:290px){
 .thermal-speeds{gap:4px}
 .thermal-section{padding-inline:4px}
 .thermal-section>span{font-size:11px}
 .thermal-section ha-icon+ha-icon{--mdc-icon-size:12px}
 .analysis-body footer ha-button::part(base){font-size:11px}
}
.thermal-heating{--accent:var(--climate-heat)}
.thermal-cooling{--accent:var(--blue-color,#2196f3)}
.thermal-inertia{--accent:var(--forecast)}
.thermal-panels{font-size:13px;font-variant-numeric:tabular-nums}
.thermal-panels section,.thermal-comfort{padding-bottom:15px}
.thermal-panels section+section,.thermal-comfort{padding-top:13px;border-top:1px solid var(--divider-color)}
.thermal-panels h3,.thermal-columns,.thermal-stat{display:flex;align-items:baseline;justify-content:space-between;gap:6px}
.thermal-panels h3{font-size:14px;font-weight:600}
.thermal-panels h3 small,.thermal-columns{color:var(--secondary-text-color);font-size:12px}
.thermal-columns{margin-top:9px}
.thermal-columns span:last-child{text-align:end}
.thermal-bands{display:grid;grid-template-columns:auto 1fr auto;align-items:center;gap:9px 10px;margin-top:8px}
.thermal-band{display:contents}
.thermal-band>span,.thermal-stat span{color:var(--secondary-text-color)}
.thermal-band strong{text-align:end}
.thermal-bar{background:color-mix(in srgb,var(--primary-text-color) 9%,transparent);border-radius:4px}
.thermal-bar>span{display:block;border-radius:inherit;height:7px;background:var(--accent)}
.thermal-stat,.thermal-panels .muted{margin-top:9px}
.thermal-stat ha-icon{flex:none;color:var(--accent)}
.thermal-stat strong{flex:none;text-align:end}
.thermal-comfort summary{cursor:pointer;list-style:none;font-size:14px;min-height:32px}
.thermal-comfort summary::-webkit-details-marker{display:none}
.thermal-comfort summary ha-icon{color:var(--secondary-text-color)}
.thermal-comfort summary ha-icon:last-child{margin-left:auto}
.thermal-response{position:relative;height:106px;margin:17px 8px 25px 42px;font-size:11px;color:var(--secondary-text-color)}
.thermal-response svg{width:100%;height:100%;display:block;color:var(--accent)}
.thermal-grid{position:absolute;width:100%;border-top:1px solid var(--divider-color)}
.thermal-grid span{position:absolute;right:calc(100% + 7px);transform:translateY(-50%);white-space:nowrap}
.thermal-ticks{display:grid;grid-template-columns:1fr 2fr 2fr 1fr;margin-top:7px;white-space:nowrap;text-align:center}
.thermal-ticks span:first-child{text-align:start}
.thermal-ticks span:last-child{text-align:end}
.thermal-marker{position:absolute;width:0;left:calc(100% / 3);bottom:0;border-left:1px dashed var(--accent)}
.thermal-marker:before{content:"";position:absolute;width:8px;height:8px;left:-5px;top:-5px;background:var(--accent);border:1px solid var(--card-background-color);border-radius:50%}
.thermal-marker strong{position:absolute;bottom:calc(100% + 8px);transform:translateX(-50%);font-size:12px;color:var(--primary-text-color);white-space:nowrap}
.thermal-pause{padding:6px 0 12px}
.thermal-stat+.comfort-row{margin-top:8px}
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
.room-analysis .forecast-toggle,.forecast-options button{position:relative;display:flex;align-items:center;justify-content:center;gap:7px;cursor:pointer;background:none;font:inherit;font-weight:500;font-size:13px;border:0;color:inherit}
.room-analysis .forecast-toggle{flex:none;padding:0 12px;border:1px solid var(--divider-color);border-radius:20px;min-height:37px;--mdc-icon-size:16px}
.forecast-toggle:after,.forecast-options button:after{content:"";position:absolute;inset:50% 0 auto;height:44px;transform:translateY(-50%)}
.room-analysis .forecast-toggle[aria-pressed=true]{color:var(--forecast);border-color:color-mix(in srgb,var(--forecast) 38%,transparent);background:color-mix(in srgb,var(--forecast) 10%,transparent)}
.forecast-controls,.forecast-details,.control-alerts{font-size:13px;--mdc-icon-size:17px}
.forecast-controls{margin:-3px 0 4px;padding-top:10px;border-top:1px solid var(--divider-color)}
.forecast-row,.forecast-values{display:flex;align-items:center;flex-wrap:wrap;gap:6px}
.forecast-row{justify-content:space-between}
.forecast-row>button,.forecast-headline,.control-alerts button{display:flex;align-items:center;gap:7px;padding:0;border:0;background:none;color:inherit;cursor:pointer;font:inherit;font-weight:500;text-align:start;min-height:44px}
.forecast-row>button ha-icon,.forecast-help{color:var(--secondary-text-color)}
.forecast-help{line-height:1.5;margin:6px 0}
.forecast-options{display:flex;padding:3px;border-radius:12px;background:var(--secondary-background-color)}
.forecast-options button{min-width:52px;min-height:31px;border-radius:9px}
.forecast-options button[aria-pressed=true]{color:light-dark(#6337a9,#e0cdff);background:color-mix(in srgb,var(--forecast) 24%,var(--card-background-color));box-shadow:0 1px 5px #0002}
.forecast-details{padding:10px 12px;margin-top:14px;border-radius:13px;background:color-mix(in srgb,var(--forecast) 9%,transparent);font-variant-numeric:tabular-nums}
.forecast-headline{width:100%;gap:9px;font-size:15px;margin:-6px 0;--mdc-icon-size:18px}
.forecast-headline ha-icon,.control-alerts ha-icon{flex:none}
.forecast-headline ha-icon,.forecast-headline b,.forecast-value{color:var(--forecast)}
.forecast-headline ha-icon:last-child,.control-alerts ha-icon:last-child{margin-inline-start:auto}
.forecast-values{gap:5px 16px;color:var(--secondary-text-color);min-height:21px}
.forecast-values:empty{display:none}
.forecast-values strong{font-weight:500}
.forecast-air{color:light-dark(#0575bc,#4fb8ff)}
.control-alerts{margin:4px 0 -9px}
.control-alerts summary,.control-alerts time{color:light-dark(#a55200,#ffbe58)}
.control-alerts[open] summary ha-icon:last-child{transform:rotate(90deg)}
.control-alerts button{padding:7px 0;gap:10px;width:100%;border-top:1px solid var(--divider-color);overflow-wrap:anywhere}
.inspection .keys{display:flex;margin-bottom:16px}
.inspection .keys ha-button{flex:1}
.inspection .keys ha-button+ha-button{border-left:1px solid var(--divider-color)}
.inspection .keys ha-button::part(base){width:100%;padding:4px 10px;justify-content:start;color:var(--primary-text-color);gap:10px}
.inspection .keys .room-symbol{width:36px;height:36px;border-radius:var(--climate-icon-radius);color:var(--series);--mdc-icon-size:19px;background:color-mix(in srgb,var(--series) 11%,transparent)}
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
.overlays:has(.cursor[hidden]):before,.curves:has(ha-chart-base[hidden]) .overlays:before{display:none}
.change{left:clamp(41px,var(--delta),100% - 41px);background:color-mix(in srgb,#ff8900 14%,var(--card-background-color));color:color-mix(in srgb,#ff8200 66%,var(--primary-text-color))}
.overlays:before,.overlays:after{content:"";position:absolute;top:22px;bottom:0;left:var(--marker);border-left:1px solid var(--secondary-text-color);opacity:.6}
.overlays:after{display:none}
.overlays:has(.change:not([hidden])):after{display:block;left:var(--delta);height:calc(var(--step-y,52px) - 22px);border-left:1px dashed #ff8900}
.step-point{position:absolute;left:var(--delta);top:var(--step-y);width:9px;height:9px;border-radius:50%;transform:translate(-50%,-50%);background:#f28512;border:1.5px solid var(--card-background-color)}
.change[hidden]+.step-point{display:none}
.reading-pin{position:absolute;transform:translate(-50%,-50%);border-radius:50%;left:var(--marker);width:7px;height:7px;background:currentColor;border:2px solid var(--card-background-color);box-shadow:0 0 0 4px color-mix(in srgb,currentColor 18%,transparent)}
.wave{display:flex;align-items:center;height:32px;position:relative}
.wave ha-icon{position:absolute;right:calc(100% + 13px);--mdc-icon-size:16px;color:var(--climate-heat)}
.wave .heating{height:100%}
.wave i{position:absolute;top:50%;transform:translate(-50%,-50%);pointer-events:none;width:3px;border-radius:4px;background:var(--climate-heat)}
.wave .idle{height:5px;background:radial-gradient(ellipse 1.6px 2.5px at center,color-mix(in srgb,var(--secondary-text-color) 29%,transparent) 85%,transparent) repeat-x 0 50% / 5.3px 5px}
.tracks .unknown{height:10px;background:repeating-linear-gradient(120deg,var(--divider-color) 0 2px,transparent 2px 5px)}
.ticks{position:relative;height:28px;font-size:12px;color:var(--secondary-text-color)}
.ticks span{position:absolute;top:3px;transform:translateX(-50%);white-space:nowrap}
.profiles{position:relative;height:35px}
.profiles>*{position:absolute;top:0;bottom:0}
.profiles .unknown{height:100%}
.period{container-type:inline-size;display:flex;align-items:center;justify-content:center;gap:5px;padding:0;overflow:hidden;cursor:pointer;border:0;border-radius:8px;border-inline:1px solid var(--card-background-color);font:inherit;font-size:13px;font-weight:600;background:color-mix(in srgb,var(--accent) 15%,transparent);color:color-mix(in srgb,var(--accent) 70%,var(--primary-text-color))}
.period[aria-pressed=true]{box-shadow:inset 0 0 0 1px currentColor}
.period ha-icon{--mdc-icon-size:16px;flex:none}
.period span{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:65%}
.period small{font-size:12px;font-weight:400;white-space:nowrap;margin-left:4px}
@container(max-width:170px){.period small{display:none}}
@container(max-width:80px){.period span{display:none}}
@container(max-width:19px){.period ha-icon{display:none}}
.inspection .analysis-body .basis{padding:2px 0}
.inspection .analysis-body .basis strong{color:color-mix(in srgb,var(--accent) 68%,var(--primary-text-color))}
.inspection .analysis-body .basis .room-symbol{width:37px;height:37px;border-radius:var(--climate-icon-radius)}
.inspection .analysis-body .proof{padding:0 0 6px;gap:6px;border:0;color:var(--secondary-text-color);--mdc-icon-size:16px}
.inspection .detail-at{display:flex;align-items:center;gap:4px;--mdc-icon-size:14px;font-size:12px}
.inspection .explanation>.basis{margin-block:auto}
.decision-flow{display:flex;align-items:center;gap:8px;--mdc-icon-size:17px;margin-top:auto;padding-top:6px}
.decision-flow>ha-icon{flex:none;color:var(--secondary-text-color)}
.decision-chip,.decision-result{display:flex;align-items:center;gap:8px;padding:13px 10px;border-radius:13px;background:color-mix(in srgb,var(--accent) 14%,transparent);color:color-mix(in srgb,var(--accent) 66%,var(--primary-text-color))}
.decision-chip{flex:1;min-width:0;font-size:13px;font-weight:500;justify-content:center;flex-wrap:wrap}
.decision-chip>span{overflow-wrap:anywhere}
.decision-chip strong{font-size:16px;font-weight:600;white-space:nowrap}
.decision-flow+.muted{line-height:1.55;font-size:14px;padding-block:4px 8px;overflow-wrap:anywhere}
@container(max-width:390px){
 .decision-chip{gap:4px;padding:9px 5px}
 .decision-chip strong{flex-basis:100%;text-align:center;font-size:14px}
 .decision-flow+.muted{font-size:13px}
}
.drawer .detail.inspection{padding:6px 12px 12px}
.inspection .amount{font-variant-numeric:tabular-nums;font-weight:500;white-space:nowrap}
.decision-nav{display:flex;align-items:center;text-align:center;gap:6px;padding:10px 0 15px}
.decision-nav strong{font-size:22px;font-weight:600;font-variant-numeric:tabular-nums}
.decision-nav .muted,.decision-result .muted{font-size:12px;margin:3px 0 0}
.decision-nav ha-icon-button{--ha-icon-button-border-radius:var(--climate-icon-radius);--ha-icon-button-size:44px;background:var(--secondary-background-color)}
.decision-nav ha-icon-button:not([disabled]){background:var(--climate-soft);color:var(--primary-color)}
.decision-strip{display:none}
:host([narrow]) .decision-strip:not([hidden]){display:flex;justify-content:space-between;position:relative;margin:0 3px 14px;padding-top:12px;color:var(--secondary-text-color);font-size:11px}
.decision-strip i{position:absolute;top:0;height:7px;box-shadow:inset -1px 0 var(--card-background-color);border-radius:3px;background:color-mix(in srgb,var(--accent,var(--divider-color)) 78%,var(--card-background-color))}
.decision-strip:after{content:"";position:absolute;top:-3px;left:var(--marker);height:13px;width:3px;transform:translateX(-50%);background:var(--primary-text-color);border-radius:4px;box-shadow:0 0 0 1px var(--card-background-color)}
.decision-result{gap:10px;margin-bottom:12px;overflow-wrap:anywhere}
.decision-result .amount{font-size:21px;font-weight:600}
.decision-content .muted{overflow-wrap:anywhere}
.decision-content>.muted{padding:10px 12px}
.inspection .other-rules{border-top:1px solid var(--divider-color);font-size:14px}
.inspection .other-rules summary{display:flex;align-items:center;justify-content:space-between;list-style:none;--mdc-icon-size:18px;cursor:pointer;padding:15px 10px;color:var(--secondary-text-color)}
.inspection .other-rules summary::-webkit-details-marker{display:none}
.inspection .other-rules[open] summary ha-icon{transform:rotate(180deg)}
.inspection .adjustment summary{color:var(--primary-color);font-weight:500;gap:6px}
.adjustment-body{padding:10px 12px 12px;margin:0 0 12px;border-radius:14px;background:var(--secondary-background-color);overflow-wrap:anywhere}
.adjustment-row{display:flex;align-items:center;gap:7px;padding:6px 0;font-variant-numeric:tabular-nums}
.adjustment-row ha-icon{--mdc-icon-size:18px;color:var(--primary-color);flex:none}
.adjustment-row:first-child ha-icon{color:var(--blue-color,#2196f3)}
.adjustment-row strong{font-weight:500;white-space:nowrap;margin-inline-start:auto}
.adjustment-total{border-top:1px solid var(--divider-color);margin-top:5px;padding-top:10px;font-weight:600}
.adjustment-body .muted{margin:3px 0 0;font-size:13px;line-height:1.4}
.adjustment-result{padding:10px 12px;margin-top:8px;border-radius:10px;background:var(--climate-soft)}
.adjustment-result strong{color:var(--primary-color)}
@media(hover:hover){
 .heat-view .peak:hover{box-shadow:inset 0 0 0 1px var(--climate-heat)}
 .learning-total:hover{color:var(--primary-color)}
 .learning-list button:hover{background:var(--secondary-background-color)}
 .thermal-section[aria-expanded=false]:hover{background:color-mix(in srgb,var(--accent) 8%,transparent)}
 .period:hover{box-shadow:inset 0 0 0 1px currentColor}
 .inspection .other-rules summary:hover{color:var(--primary-color)}
}
.inspection .detail-heading{justify-content:space-between;flex-wrap:wrap}
.inspection .basis{padding:12px 10px;gap:10px;overflow-wrap:anywhere}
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
.inspection .proof{flex-wrap:wrap;overflow-wrap:anywhere;border-top:1px solid var(--divider-color);padding:12px 15px;font-size:13px;gap:9px;--mdc-icon-size:19px}
.inspection .proof .amount{font-size:13px}
.inspection .issue{color:var(--warning-color)}
@container analysis (max-width:710px){
 .inspection .analysis-body>ha-card{padding:13px 14px 3px;gap:8px}
 .inspection .history{padding:12px 10px}
 .inspection .sheet-picker ha-button::part(base){font-size:16px;min-height:44px;gap:5px}
 .inspection .sheet-top .room-symbol{height:30px;width:30px;--mdc-icon-size:17px}
 .inspection .today,.inspection .keys .room-symbol{display:none}
 .inspection .keys{gap:4px;margin-bottom:8px}
 .inspection .keys ha-button+ha-button{border:0}
 .inspection .keys ha-button:first-child{flex:1.15}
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
 .inspection .sheet-top{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:0 5px}
 .inspection .dates{margin:0;grid-column:1/-1}
 .room-analysis .forecast-toggle{grid-area:1/2;font-size:12px;padding:0 8px;gap:5px}
 .forecast-options button{min-width:44px;font-size:12px}
 .forecast-controls,.forecast-details{font-size:12px}
 .forecast-headline{font-size:14px}
 .inspection .dates>ha-icon-button{display:none}
 .inspection .date-button>span{height:34px;padding-inline:7px;font-size:12px}
 .inspection .sheet-picker ha-button::part(base){padding:0;gap:5px}
 .room-analysis{gap:10px}
}
@container(max-width:347px){
 .forecast-details{padding-inline:8px}
 .forecast-headline{font-size:13px;gap:5px}
 .forecast-values{gap:5px 10px}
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
  const match = /^(.*?)( (?:°C(?:\/h)?|%|h|min))(.*)$/.exec(value);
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

function confidenceBars(el, level, label) {
  const bars = el("span", "confidence-bars " + (level || "empty"),
    ...(level ? [el("i"), el("i"), el("i")] : ["—"]));
  if (label) {
    bars.setAttribute("role", "img");
    bars.ariaLabel = bars.title = label;
  } else bars.ariaHidden = "true";
  return bars;
}

function confidenceReason(reason, cooling) {
  return {
    few_samples: cooling ? "Trop peu de mesures de refroidissement avec la température extérieure."
      : "Trop peu de montées mesurées dans ces conditions.",
    no_change: cooling ? "Aucune baisse régulière mesurée." : "Aucune hausse régulière mesurée.",
    variable: cooling ? "Le refroidissement est irrégulier. Il manque des vérifications pour atteindre 50 points."
      : "La chauffe est irrégulière. Il manque des vérifications pour atteindre 50 points.",
    accuracy: "Les écarts de prévision font passer le score sous 50 points.",
    forecast_error: "L’écart médian en fin de période dépasse 0,25 °C.",
    no_outdoor: "Température extérieure indisponible.",
  }[reason];
}

function detailsFooter(ui, label, glyph, open) {
  const button = ui.button(label, open, glyph);
  button.append(ui.icon("mdi:arrow-right", "end"));
  return ui.el("footer", "", button);
}

// Keep the precision used by the model near the forecast error thresholds.
const forecastError = (error) => error.toLocaleString("fr-FR", { maximumFractionDigits: 4 }) + " °C";

function diagnosticMessage(data, q, cool, room, admin) {
  const enabled = cool ? room.prestop : room.preheat;
  const confident = cool ? ["medium", "high"].includes(q.level) : data.ready;
  if (!q.total) return cool ? "En attente d’une première mesure sans chauffage." : "En attente d’un premier cycle de chauffe.";
  if (!confident) return cool ? "La baisse de consigne suit le planning." : "La chauffe suit le planning.";
  if (!admin) return cool ? "La confiance permet d’anticiper la baisse." : "La confiance permet d’anticiper la chauffe.";
  if (!enabled) return cool ? "La baisse anticipée est désactivée." : "La chauffe anticipée est désactivée.";
  if (cool && data.peaks < 5) return "Il faut 5 arrêts mesurés pour anticiper la baisse.";
  return cool ? "La baisse de consigne peut être anticipée." : "La chauffe peut démarrer en avance.";
}

function diagnosticSummary(q, cool) {
  if (!q.total) return "Les prévisions seront vérifiées au fil des mesures.";
  if (q.reason === "few_samples") return cool
    ? "Il faut 5 mesures sans chauffage, avec au moins 2 °C d’écart entre l’intérieur et l’extérieur."
    : "Il faut 5 montées en température exploitables.";
  // Only highlight errors once they count towards confidence. A single
  // measurement can be useful in the table without indicating a trend.
  const reason = confidenceReason(q.reason, cool);
  if (reason && q.reason !== "accuracy") return reason;
  const arrival = q.arrival_error;
  if (arrival?.count >= 5 && (cool || arrival.median >= 40)) {
    const seconds = Math.round(arrival.median * 60);
    const duration = [seconds >= 60 ? Math.floor(seconds / 60) + " min" : "",
      seconds % 60 || !seconds ? seconds % 60 + " s" : ""].filter(Boolean).join(" ");
    return "Sur " + arrival.count + " prévisions, l’écart médian pour l’heure d’arrivée à la consigne est de " + duration + ".";
  }
  for (const [label, metric] of [["30 min", q.error_30], ["1 h", q.error_60]]) {
    if (metric?.count >= 5)
      return "À " + label + ", l’écart médian est de " + forecastError(metric.median) + " sur " + metric.count + " prévisions vérifiées.";
  }
  return reason || "La confiance tient compte du nombre de mesures et de la régularité des vitesses.";
}

function thermalDiagnostics(panel, ui, room, back) {
  const { el, icon, note, symbol, roomIcon } = ui;
  const when = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.zone, day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
  });
  const date = (seconds) => when.format(seconds * 1000);
  const number = (value) => value.toLocaleString("fr-FR", { maximumFractionDigits: 2 });
  const stat = (name, value, cls = "") => el("div", "thermal-stat " + cls,
    el("span", "", name), el("strong", "", value));
  const skips = {
    boundary: "Période incomplète ou en cours",
    live: "Observation en direct conservée",
    overlap: "Périodes qui se chevauchent",
    richer: "Historique plus complet conservé",
    capacity: "Limite de 120 observations",
  };
  const chevron = () => Object.assign(icon("mdi:chevron-down"), { className: "diagnostic-chevron" });
  const fold = (label, glyph, ...contents) => el("details", "",
    el("summary", "", glyph ? icon("mdi:" + glyph) : null, label, chevron()), ...contents);
  const group = (label, glyph, content) => el("div", "diagnostic-group",
    el("h4", "", icon("mdi:" + glyph), label), content);
  const levels = () => el("div", "diagnostic-explanation",
    note("Une barre indique une confiance faible, deux une confiance moyenne et trois une confiance élevée."),
    note("Dès deux barres en chauffage, la chauffe peut être anticipée si l’option est activée et si le planning prévoit une hausse. La confiance en refroidissement est indépendante."),
    note("La baisse anticipée dépend du refroidissement. Elle demande au moins deux barres dans ce mode, cinq arrêts mesurés, une chauffe en cours et la température extérieure."));
  const scoring = () => el("div", "diagnostic-explanation",
    note("La confiance passe au niveau moyen dès 50 points et 5 mesures exploitables. Le niveau élevé demande 90 points et 10 mesures."),
    note("La précision compte progressivement de 5 à 10 vérifications par indicateur. Elle vaut jusqu’à 15 points à 30 min, 25 à 1 h et 30 à l’arrivée. Le nombre de mesures et leur régularité complètent le score."),
    note("Les écarts en fin de période complètent les vérifications manquantes. Au-delà de 0,25 °C d’écart médian sur au moins 5 vérifications, la confiance reste faible."));
  function table(cls, headings, rows) {
    return el("table", cls,
      el("thead", "", el("tr", "", ...headings.map((title) => el("th", "", title)))),
      el("tbody", "", ...rows.map(([label, ...cells]) =>
        el("tr", "", el("th", "", label), ...cells.map((cell) => el("td", "", cell))))));
  }
  function bias(metric, unit) {
    const delta = Number(metric.bias.toFixed(2));
    if (!delta) return "Pas de tendance nette";
    const direction = unit === "min"
      ? delta > 0 ? "Heure prévue trop tard" : "Heure prévue trop tôt"
      : delta > 0 ? "Prévision trop haute" : "Prévision trop basse";
    return direction + " (" + (delta > 0 ? "+" : "−") + number(Math.abs(delta)) + "\u00a0" + unit + ")";
  }
  function measurements(q, cool, last) {
    const found = cool ? last?.cooling_found : last?.heating_found;
    const applied = cool ? last?.cooling_recalculated : last?.recalculated;
    const skipped = cool ? last?.cooling_skipped : last?.heating_skipped;
    return [
      !cool && q.total ? stat("Température extérieure", q.with_outdoor ? "Prise en compte" : "Non utilisée") : null,
      q.spread == null ? null : stat("Variabilité de la vitesse", number(100 * q.spread) + " %"),
      q.last == null ? null : stat("Dernière mesure", date(q.last)),
      last ? stat(cool ? "Mesures recalculées" : "Cycles recalculés",
        found ? applied + " sur " + found + (cool ? " retrouvée" : " retrouvé") + (found > 1 ? "s" : "")
          : cool ? "Aucune mesure retrouvée" : "Aucun cycle retrouvé", "diagnostic-replay") : null,
      !cool && last?.maintenance ? stat("Cycles de maintien exclus", last.maintenance) : null,
      ...Object.entries(skips).map(([key, label]) => skipped?.[key] ? stat(label, skipped[key]) : null),
    ].filter(Boolean);
  }
  // Keep the controls mounted during live updates so focus, scroll and open
  // disclosures stay with the reader, including during a history replay.
  function section(cool) {
    const title = cool ? "Refroidissement" : "Chauffage";
    const level = el("span", "diagnostic-level");
    const toggle = el("button", "diagnostic-title", icon(cool ? "mdi:trending-down" : "mdi:fire"),
      el("span", "", title), level, chevron());
    const more = el("button", "diagnostic-more", "Détail des prévisions", chevron());
    more.ariaLabel = "Détail des prévisions · " + title;
    const message = el("strong", "diagnostic-message"), summary = note("");
    const speed = el("strong"), samples = el("strong");
    const stats = el("div", "diagnostic-stats",
      el("div", "", el("small", "", cool ? "Baisse de température" : "Vitesse de chauffe"), speed),
      el("div", "", el("small", "", cool ? "Mesures retenues" : "Cycles retenus"), samples));
    const forecasts = el("div"), score = el("strong");
    const phases = el("div"), biases = el("div"), measures = el("div");
    const technical = fold("Données techniques", "chart-box-outline",
      group("Après l’arrêt du chauffage", "clock-outline", phases),
      group("Sens des écarts", "chart-line", biases),
      group("Mesures et recalcul", "history", measures));
    const points = fold(el("span", "diagnostic-points", "Score de confiance", score), null, scoring());
    const extra = el("div", "diagnostic-extra", forecasts, points, technical);
    const body = el("div", "", message, summary, stats, more, extra);
    const card = el("section", cool ? "thermal-cooling" : "thermal-heating", el("h3", "", toggle), body);
    extra.id = cool ? "cooling-forecasts" : "heating-forecasts";
    for (const button of [toggle, more]) {
      button.type = "button";
      button.setAttribute("aria-controls", extra.id);
      button.onclick = () => {
        select(extra.hidden ? card : null);
        const drawer = card.closest(".inspection");
        drawer.scrollTop = 0;
      };
    }
    function expand(active) {
      body.hidden = !!active && active !== card;
      extra.hidden = active !== card;
      if (extra.hidden) {
        for (const detail of extra.querySelectorAll("details[open]")) detail.open = false;
      }
      card.classList.toggle("compact", body.hidden);
      toggle.ariaExpanded = more.ariaExpanded = String(!extra.hidden);
    }
    function update(data, q, last) {
      const label = ui.confidence[q.level];
      level.replaceChildren(confidenceBars(el, q.level),
        label ? el("span", "confidence-full", "Confiance " + label) : "Sans mesure");
      if (label) level.append(el("span", "confidence-short", label[0].toUpperCase() + label.slice(1)));
      message.textContent = diagnosticMessage(data, q, cool, room, panel.admin);
      summary.textContent = diagnosticSummary(q, cool);
      const rate = cool ? data.cooling : data.speed;
      const sign = cool ? "−" : "+";
      speed.textContent = rate == null ? "—" : (rate ? sign : "") + number(rate);
      if (rate != null) speed.append(el("small", "", " °C/h"));
      samples.replaceChildren(String(q.usable), q.total ? el("small", "", " sur " + q.total) : "");
      score.textContent = q.score == null || q.reason === "no_outdoor" ? "—" : number(100 * q.score) + " / 100";
      const metrics = [
        ["À 30 min", q.error_30, "°C", "error_30"],
        ["À 1 h", q.error_60, "°C", "error_60"],
        ["Arrivée à la consigne", q.arrival_error, "min", "arrival_error"],
        [cool ? "Fin de mesure" : "Fin de chauffe", q.checked && {
          median: q.error, count: q.checked, bias: q.bias, bias_count: q.bias_count,
        }, "°C"],
      ];
      const rows = metrics.filter(([, metric]) => metric);
      const errors = rows.map(([label, m, unit, key]) => [label,
        m.median == null ? "Dès 5 mesures" : key ? number(m.median) + " " + unit : forecastError(m.median), m.count]);
      forecasts.replaceChildren(errors.length
        ? table("diagnostic-errors", ["Prévision", "Écart médian", "Vérifications"], errors)
        : note("Aucune prévision vérifiée pour le moment."));
      if (rows.some(([, m]) => m.count === 1))
        forecasts.append(note("Les écarts fondés sur une seule vérification restent à confirmer."));
      const signed = rows.filter(([, m]) => m.bias != null && m.median != null);
      biases.parentElement.hidden = !signed.length;
      biases.replaceChildren(...signed.map(([label, m, unit]) =>
        stat(label + " · " + m.bias_count + "\u00a0cas", el("span", "thermal-bias", bias(m, unit)))));
      const phaseRows = [];
      if (q.phases) {
        for (const [label, , unit, key] of metrics) {
          const values = [q.phases.after_heat?.[key], q.phases.steady?.[key]];
          if (values.some(Boolean)) phaseRows.push([label, ...values.map((m) =>
            m ? number(m.median) + " " + unit + " (" + m.count + ")" : "—")]);
        }
      }
      phases.parentElement.hidden = !phaseRows.length;
      if (phaseRows.length) phases.replaceChildren(
        note("Durée d’arrêt au début de la prévision. Le nombre de vérifications figure entre parenthèses."),
        table("thermal-phases", ["Écart", "Moins de 30 min", "30 min ou plus"], phaseRows));
      measures.replaceChildren(...measurements(q, cool, last));
      measures.parentElement.hidden = !measures.childElementCount;
      technical.hidden = !phaseRows.length && !signed.length && !measures.childElementCount;
    }
    return { card, expand, update };
  }
  const status = note("Chargement…"), observation = note("");
  const heading = el("div", "diagnostic-heading", back, symbol(roomIcon(panel.ha, room)),
    el("div", "", el("strong", "", room.name), status));
  const heat = section(false), cool = section(true);
  const help = fold("Comprendre les niveaux de confiance", "information-outline",
    levels(), group("Calcul du score", "calculator-variant-outline", scoring()));
  const cards = el("div", "diagnostic-cards", heat.card, cool.card, help);
  const element = el("div", "thermal-diagnostics", heading, observation, cards);
  // Reveal the expanded rows without scrolling the page behind the drawer.
  cards.addEventListener("toggle", ({ target }) => {
    if (!target.open || !target.offsetHeight) return;
    const drawer = cards.closest(".inspection");
    const box = drawer.getBoundingClientRect(), item = target.getBoundingClientRect();
    if (item.bottom > box.bottom)
      drawer.scrollTop += Math.max(0, Math.min(item.top - box.top - 10, item.bottom - box.bottom + 12));
  }, true);
  function select(active) {
    heat.expand(active);
    cool.expand(active);
    help.hidden = !!active;
  }
  select(null);
  cards.hidden = true;
  function update(data) {
    cards.hidden = !data?.diagnostics;
    const last = data?.diagnostics?.last_recalculation;
    status.textContent = data?.loading || data?.recalculating ? "Lecture de l’historique en cours…"
      : cards.hidden ? "Diagnostic indisponible."
      : last ? "Dernier recalcul sur 14 jours · " + date(last.time) : "";
    observation.textContent = observationNote(data) || "";
    if (cards.hidden) return;
    heat.update(data, data.diagnostics.heating, last);
    cool.update(data, data.diagnostics.cooling, last);
  }
  return { element, update };
}

function learningStatus(data) {
  const status = (text, glyph, hint, state = "") => ({
    text, glyph: "mdi:" + glyph, hint: data?.cooling_down ? null : hint, state,
  });
  if (!data) return status("Indisponible", "alert-circle-outline");
  if (data.loading) return status("Chargement…", "history");
  if (data.learned) return status("Apprentissage terminé", "check-circle-outline",
    data.ready ? null : "Confiance faible sur la durée de chauffe.", "ready");
  if (!data.count)
    return status("En attente", "clock-outline", "Première mesure dès +0,5 °C ou 15 min de chauffe.");
  const hint = data.heating?.every((band) => !band.rises) ? "Aucune montée en température mesurée." : null;
  return status("En apprentissage", "progress-clock", hint, "collecting");
}

function observationNote(data) {
  if (data?.pause_reason) return "Observation suspendue · " + data.pause_reason;
  if (data?.loading) return null;
  if (data?.external_gain && !data.balance?.solar) return "La pièce se réchauffe sans chauffage. Cette mesure est exclue du calcul des pertes.";
  return null;
}

// A cold radiator reaches 1 − exp(−t/τ) of full output. Only the time axis
// changes between rooms. Keep the labels outside the scalable drawing.
function startupCurve(el, tau, minutes) {
  const chart = el("div", "thermal-response");
  chart.setAttribute("role", "img");
  const output = (t) => 100 * (1 - Math.exp(-t));
  chart.ariaLabel = [1, 2, 3].map((t) => Math.round(output(t)) + " % après " + minutes(tau * t)).join(", ");
  for (const level of [0, 50, 100]) {
    const line = el("div", "thermal-grid", el("span", "", level + " %"));
    line.style.bottom = level + "%";
    chart.append(line);
  }
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 300 100");
  svg.setAttribute("preserveAspectRatio", "none");
  const points = Array.from({ length: 61 }, (_, i) => i * 5 + "," + (100 - output(i / 20))).join(" ");
  const area = document.createElementNS(svg.namespaceURI, "polygon");
  area.setAttribute("points", points + " 300,100");
  area.setAttribute("fill", "currentColor");
  area.setAttribute("opacity", ".1");
  const line = document.createElementNS(svg.namespaceURI, "polyline");
  line.setAttribute("points", points);
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", "currentColor");
  line.setAttribute("stroke-width", "2.5");
  line.setAttribute("vector-effect", "non-scaling-stroke");
  svg.append(area, line);
  const marker = el("div", "thermal-marker", el("strong", "", Math.round(output(1)) + " %"));
  marker.style.height = output(1) + "%";
  chart.append(svg, marker, el("div", "thermal-ticks",
    ...[0, 1, 2, 3].map((t) => el("span", "", minutes(tau * t)))));
  return chart;
}

const count = (n, unit) => n + " " + unit + (n > 1 ? "s" : "");

function learningActions(panel, ui, room, onReset) {
  if (!panel.admin) return { footer: null, update() {} };
  const { el, button } = ui;
  const feedback = el("small", room ? "room-feedback" : "", room ? "" : "14 derniers jours");
  feedback.setAttribute("role", "status");
  const clear = room ? button("Réinitialiser", confirmReset, "mdi:restore") : null;
  const recalculate = button(room ? "Recalculer" : "Tout recalculer", () => run(false), "mdi:calculator-variant-outline");
  recalculate.title = "Recalculer le chauffage et le refroidissement des 14 derniers jours pour " +
    (room ? room.name : "toutes les pièces");
  const footer = el("div", "learning-replay", feedback, clear, recalculate);
  let running = false, busy = true, hasData = false;
  function syncButtons() {
    recalculate.disabled = running || busy || panel.dirty || panel.conflict;
    if (clear) clear.disabled = recalculate.disabled || !hasData;
  }
  function update(data) {
    busy = !data || data.loading || data.recalculating;
    hasData = data && (data.count || data.peaks || data.rests || data.live_heat || data.preheat?.recent.length);
    syncButtons();
  }
  function confirmReset() {
    panel.dialog(
      "Réinitialiser l’apprentissage de « " + room.name + " » ?",
      "Les observations de cette pièce seront supprimées. Les réglages et l’historique Home Assistant seront conservés.",
      ["Réinitialiser", "mdi:delete-outline"],
      () => run(true),
    );
  }
  async function run(reset) {
    if (!footer.isConnected || (reset ? clear : recalculate).disabled) return;
    // Keep Escape working in the drawer when the focused button becomes disabled.
    panel.inspectionDrawer.close.focus({ preventScroll: true });
    running = true;
    syncButtons();
    feedback.textContent = reset ? "Réinitialisation en cours…" : "Recalcul en cours…";
    try {
      const revision = panel.revision;
      if (reset) {
        await panel.call("reset_learning", { room_id: room.id, revision });
        onReset?.();
        feedback.textContent = "Apprentissage réinitialisé";
      } else if (room) {
        const { recalculated, cooling_recalculated: cooling } =
          await panel.call("recalculate_learning", { room_id: room.id, revision });
        feedback.textContent = "Recalcul terminé · " + count(recalculated, "cycle") + " et " + count(cooling, "mesure");
      } else {
        const rooms = panel.saved.rooms;
        const result = await panel.call("recalculate_all_learning", { revision });
        const skipped = rooms.filter((r) => !Object.hasOwn(result, r.id));
        const done = rooms.length - skipped.length;
        feedback.textContent = count(done, "pièce") + (done === 1 ? " traitée" : " traitées") +
          (skipped.length ? " · Échec pour " + skipped.map((r) => r.name).join(", ") : " · 14 jours");
      }
    } catch (e) {
      feedback.textContent = e.message || (reset ? "Réinitialisation impossible." : "Recalcul impossible.");
    } finally {
      running = false;
      syncButtons();
    }
  }
  syncButtons();
  return { footer, update };
}

function showLearning(panel, host, signal, ui, room, onHistoryChange) {
  const { el, note, icon, temp } = ui;
  const view = panel.analysisView;
  const title = el("h2", "", "Apprentissage thermique");
  const card = el("ha-card", "thermal", title);
  const detail = el("div");
  const action = learningActions(panel, ui, room, onHistoryChange);
  let latest, diagnostic;
  const inspect = inspector(panel, ui, signal, "Diagnostic thermique", detail, {
    secondaryAction: action.footer, onClose: () => { diagnostic = null; },
  });
  const footer = detailsFooter(ui, "Détails", "mdi:information-outline", () => {
    diagnostic = thermalDiagnostics(panel, ui, room);
    diagnostic.update(latest);
    detail.replaceChildren(diagnostic.element);
    inspect();
  });
  host.append(card);
  // On iOS a tap on ordinary text can skip the click used by ha-tooltip to close.
  document.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "touch") return;
    const tip = card.querySelector("ha-tooltip[open]");
    if (tip && !event.composedPath().includes(card.querySelector(".eta-confidence"))) tip.open = false;
  }, { capture: true, signal });
  const number = (n, unit, decimals = 1) => n == null ? "—"
    : n.toLocaleString("fr-FR", { maximumFractionDigits: decimals }) + " " + unit;
  const minutes = (n) => number(n, "min", 0);
  const rate = (n, signed = false) => n == null ? "—" : n.toLocaleString("fr-FR", {
    minimumFractionDigits: 2, maximumFractionDigits: 2, signDisplay: signed ? "exceptZero" : "negative",
  }).replace("-", "−") + " °C/h";
  const signedRate = (n) => rate(n, true);
  const gain = (n) => number(n, "°C", 2);
  const when = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone, day: "2-digit", month: "2-digit",
    hour: "2-digit", minute: "2-digit",
  });
  function stat(label, value, format = String, glyph) {
    if (value == null) return null;
    const color = glyph === "weather-windy" ? "thermal-cooling" : "";
    return el("div", "thermal-stat", el("span", color, glyph ? icon("mdi:" + glyph) : null, label),
      el("strong", "", format(value)));
  }
  const group = (title, detail, ...items) => el("section", "thermal-metrics",
    el("h3", "", title, detail ? el("small", "", detail) : null), ...items);
  const increase = (value) => (value > 0 ? "+" : "") + gain(value);
  function rates(heating, bands, total, min, span) {
    if (!bands.length) return null;
    const step = heating ? 0.5 : 5;
    const unit = heating ? "cycle" : "mesure";
    const title = heating ? "Montées observées" : "Baisses observées";
    const columns = el("div", "thermal-columns", el("span", "", heating ? "Écart à la consigne" : "Écart intérieur / extérieur"),
      el("span", "", heating ? "Vitesse médiane" : "Baisse médiane"));
    const rows = bands.map((band) => {
      const bar = el("span");
      bar.style.marginInlineStart = (Math.min(0, band.rate) - min) / span * 100 + "%";
      bar.style.width = Math.abs(band.rate) / span * 100 + "%";
      const label = el("span", "", (band.gap - step).toLocaleString("fr-FR") + " à " + temp(band.gap));
      label.title = count(band.count, unit);
      return el("div", "thermal-band", label, el("div", "thermal-bar", bar), el("strong", "", rate(band.rate)));
    });
    const section = group(title, count(total, unit), columns, el("div", "thermal-bands", ...rows));
    section.classList.add("thermal-rates");
    return section;
  }
  function comfort(info) {
    if (!info || (!info.plan && !info.recent.length)) return null;
    const at = (seconds) => when.format(seconds * 1000);
    const plan = info.plan;
    const goal = (p) => at(p.due) + " · " + temp(p.target);
    const outcomes = { running: "En cours", interrupted: "Interrompue", missed: "Cible non atteinte" };
    let next;
    if (plan && plan.state !== "active") {
      const message = {
        warm: "Température déjà atteinte",
        unavailable: "Données insuffisantes · Horaire du planning",
        ready: "Départ prévu",
        planned: "Départ prévu",
      }[plan.state];
      next = group("Prochaine anticipation", null, el("strong", "", goal(plan)), note(message +
        (plan.start == null ? "" : " le " + at(plan.start) + " · Durée estimée " + minutes(plan.minutes))));
    }
    if (!info.recent.length) return next;
    const history = el("details", "thermal-comfort",
      el("summary", "", icon("mdi:history"), "Dernières anticipations", icon("mdi:chevron-down")),
      stat("Écart absolu médian", info.error, minutes),
      stat("Cibles atteintes à ± 10 min", info.on_time, (v) => number(v, "%", 0)),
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
    history.open = !!view.comfortOpen;
    history.ontoggle = () => { if (history.isConnected) view.comfortOpen = history.open; };
    const fragment = document.createDocumentFragment();
    if (next) fragment.append(next);
    fragment.append(history);
    return fragment;
  }
  const clock = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone, hour: "2-digit", minute: "2-digit",
  });
  const date = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.ha.config.time_zone, day: "2-digit", month: "2-digit",
  });
  function render(data) {
    const tabs = el("div", "thermal-speeds");
    const panels = el("div", "thermal-panels");
    function select(key) {
      view.expanded = key;
      for (const tab of tabs.children) tab.ariaExpanded = String(tab.dataset.key === key);
      for (const panel of panels.children) panel.hidden = panel.dataset.key !== key;
    }
    function section(key, glyph, label, value, ...content) {
      const tab = el("button", "thermal-section thermal-" + key,
        icon("mdi:" + glyph), icon("mdi:chevron-down"), el("span", "", label), metricValue(el, value));
      const details = el("div", "thermal-" + key, ...content);
      details.id = "thermal-detail-" + key;
      tab.type = "button";
      tab.dataset.key = details.dataset.key = key;
      tab.setAttribute("aria-controls", details.id);
      tab.onclick = () => select(view.expanded === key ? null : key);
      tabs.append(tab);
      panels.append(details);
    }
    const { text, hint } = learningStatus(data);
    const header = el("div", "thermal-header", title,
      el("small", "live-reading", data.loading ? text : "En direct"));
    const { current: forecast, reading, balance, model } = data;
    const outside = reading?.outdoor;
    const observation = observationNote(data);
    const reason = confidenceReason(data.confidence_reason, data.cooling_down);
    let message;
    if (hint && !observation && (data.count || !data.live_heat)) {
      message = note(hint);
      if (data.learned && reason) message.append(el("small", "", reason));
    }
    let eta;
    if (data.slow_heating) {
      message = el("p", "thermal-warning", "Chauffe insuffisante · Vérifiez le circuit de chauffage et la vanne.");
    } else if (forecast) {
      const arrival = forecast.arrival * 1000;
      const day = date.format(arrival);
      const level = forecast.confidence;
      const quality = data.diagnostics?.[data.cooling_down ? "cooling" : "heating"];
      const accuracy = data.confidence_error == null ? "" :
        "Écart médian de " + forecastError(data.confidence_error) + " en fin de période (" + data.confidence_checks + " vérifications).";
      const score = quality?.score == null || reason ? "" :
        "Score de " + number(100 * quality.score, "sur 100", 2) + ".";
      const explanation = data.confidence_reason === "forecast_error"
        ? accuracy + " Le seuil est de 0,25 °C."
        : [reason, score, accuracy].filter(Boolean).join(" ");
      const confidence = el("button", "eta-confidence", confidenceBars(el, level));
      confidence.type = "button";
      confidence.id = "eta-confidence";
      const tooltip = el("ha-tooltip", "", ["Confiance " + ui.confidence[level], explanation].filter(Boolean).join(" · "));
      // ha-tooltip labels the button even when its slotted text is hidden.
      tooltip.ariaLabel = tooltip.textContent;
      tooltip.setAttribute("for", confidence.id);
      tooltip.trigger = "hover click";
      confidence.onfocus = () => { if (confidence.matches(":focus-visible")) tooltip.open = true; };
      confidence.onblur = () => { tooltip.open = false; };
      header.append(confidence, tooltip);
      eta = el("div", "thermal-eta", icon("mdi:clock-outline"),
        el("span", "", reading ? temp(reading.target) + " prévus vers" : "Consigne prévue vers",
          reading ? el("small", "", reading.heating ? "En chauffe" : "Refroidissement") : null),
        el("strong", "", clock.format(arrival), day === date.format() ? null : el("small", "", day)));
      message = null;
    } else if (reading?.heating && reading.air > reading.target) {
      const excess = Math.round((reading.air - reading.target) * 1000) / 1000;
      eta = el("div", "thermal-eta excess", icon("mdi:thermometer-chevron-up"),
        el("span", "", "Consigne dépassée de " + temp(excess),
          el("small", "", "Consigne " + temp(reading.target) + " · Chauffe en cours")));
      message = note("Retour à " + temp(reading.target) + " non estimé pendant la chauffe.");
    } else if (data.holding) {
      message = note("Maintien en température");
    } else if (data.cooling_down) {
      message = note("Retour à la consigne non estimé pour le moment.");
    }

    if (!data.learned && !data.loading && !message && !observation && !data.live_heat) message = note(text);

    // Both series use the same zero and scale, even when only one section is open.
    const speeds = [...data.heating, ...data.cooling_by_gap].map((band) => band.rate);
    const min = Math.min(0, ...speeds);
    const span = Math.max(0, ...speeds) - min || 1;
    const loss = balance.loss == null ? null : -balance.loss;
    const sunlight = balance.solar ? stat("Apport solaire estimé", balance.solar, signedRate, "weather-sunny") : null;
    const input = balance.power != null ? group("Bilan à pleine puissance", null,
      stat("Apport du radiateur", balance.power, signedRate, "fire"),
      sunlight,
      stat("Pertes vers l’extérieur", loss, signedRate, "weather-windy"))
      : group("Chauffe nette", null, sunlight, note(balance.net == null ? "En attente d’une première mesure de chauffe."
        : "Vitesse estimée à partir des cycles, sans séparer l’apport et les pertes."));
    section("heating", "trending-up", "Chauffe", signedRate(balance.net),
      input, rates(true, data.heating, data.count, min, span), comfort(data.preheat));

    const measures = data.cooling_by_gap.reduce((sum, band) => sum + band.count, 0);
    section("cooling", "trending-down", "Déperditions", signedRate(loss),
      group("Sans chauffage", null,
        stat("Écart intérieur / extérieur", outside == null ? null : reading.air - outside, gain, "thermometer"),
        stat("Perte pour 10 °C d’écart", balance.loss_per_10, rate, "weather-windy"),
        loss != null ? null : note(!reading ? "En attente d’un relevé de la pièce."
          : outside == null ? "Température extérieure indisponible."
            : "Il faut cinq mesures sans chauffage avec au moins 2 °C d’écart."),
        !measures ? stat("Baisse médiane observée", data.cooling, rate) : null),
      rates(false, data.cooling_by_gap, measures, min, span));

    const tau = model.inertia_samples >= 3 ? model.inertia : null;
    section("inertia", "timer-outline", "Inertie", minutes(tau),
      group("Montée en puissance", "Radiateur froid",
        tau > 0 ? startupCurve(el, tau, minutes)
          : note(tau == null ? "Il faut trois cycles de chauffe exploitables." : "Aucun délai mesurable au démarrage.")),
      group("Après l’arrêt", data.peaks ? count(data.peaks, "arrêt") : null,
        data.peaks ? stat("Hausse résiduelle médiane", data.gain, increase) : note("En attente d’un premier arrêt."),
        stat("Plus forte hausse", data.max_gain, increase),
        data.gain > 0 ? stat("Délai médian du pic", data.lag, minutes) : null,
        stat("Dépassement médian de la consigne", data.overshoot, increase)));
    select(view.expanded);
    const focus = card.querySelector(".thermal-section:focus")?.dataset.key;
    const historyFocus = card.querySelector(".thermal-comfort summary:focus");
    const confidenceFocus = card.querySelector(".eta-confidence:focus");
    const detailsFocus = footer.matches(":focus-within");
    card.replaceChildren(header, el("div", "thermal-room", eta, tabs, panels, message,
      observation ? el("div", "thermal-pause",
        icon(data.pause_reason ? "mdi:pause-circle-outline" : "mdi:weather-sunny"), observation) : null,
      footer));
    if (detailsFocus) footer.firstElementChild.focus({ preventScroll: true });
    if (focus) tabs.querySelector('[data-key="' + focus + '"]').focus({ preventScroll: true });
    if (historyFocus) panels.querySelector(".thermal-comfort summary")?.focus({ preventScroll: true });
    if (confidenceFocus) card.querySelector(".eta-confidence")?.focus({ preventScroll: true });
  }
  const ready = Promise.withResolvers();
  signal.addEventListener("abort", () => ready.resolve(), { once: true });
  let readingHistory = false;
  const receive = (results) => {
    if (signal.aborted) return;
    const data = results[room.id];
    latest = data;
    diagnostic?.update(data);
    const busy = data?.loading || data?.recalculating;
    action.update(data);
    if (readingHistory && !busy) onHistoryChange();
    readingHistory = busy;
    if (data) ui.refresh(() => render(data));
    else card.replaceChildren(title, note(panel.admin ? "En attente de données" : "Apprentissage indisponible."));
    ready.resolve();
  };
  panel.watchLearning(signal, room.id, receive, () => {
    action.update(null);
    diagnostic?.update(null);
    card.replaceChildren(title, note("Apprentissage indisponible."));
    ready.resolve();
  });
  return ready.promise;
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
  const list = el("div", "learning-list",
    el("div", "confidence-columns", el("span", "", "Apprentissage"),
      el("span", "", "Chauffe"), el("span", "", "Refroidissement")));
  const batch = learningActions(panel, ui);
  const content = el("div", "", list);
  let subscription;
  function restoreList() {
    subscription?.abort();
    subscription = null;
    content.replaceChildren(list);
  }
  const inspect = inspector(panel, ui, signal, "Apprentissage thermique", content,
    { onClose: restoreList, secondaryAction: batch.footer });
  function showDiagnostic(room, opener) {
    const drawer = panel.inspectionDrawer;
    const scroll = drawer.body.scrollTop;
    const action = learningActions(panel, ui, room);
    const back = iconButton("Retour à la liste", "arrow-left", () => {
      restoreList();
      if (batch.footer) drawer.actions.replaceChildren(batch.footer);
      drawer.setTitle("Apprentissage thermique");
      drawer.body.scrollTop = scroll;
      opener.focus({ preventScroll: true });
    });
    const diagnostic = thermalDiagnostics(panel, ui, room, back);
    if (action.footer) drawer.actions.replaceChildren(action.footer);
    content.replaceChildren(diagnostic.element);
    drawer.setTitle("Diagnostic thermique");
    drawer.body.scrollTop = 0;
    back.focus({ preventScroll: true });
    subscription = new AbortController();
    function render(data) {
      action.update(data);
      diagnostic.update(data);
    }
    panel.watchLearning(subscription.signal, room.id, (results) => render(results[room.id]), () => render(null));
  }
  const summary = el("button", "learning-total", "Apprentissage ", total, icon("mdi:chevron-right"));
  summary.type = "button";
  summary.onclick = inspect;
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
    const status = iconButton(room.name + " · Chauffe insuffisante", "alert", inspect);
    status.className = "learning-status warning";
    status.hidden = true;
    const label = el("strong", "", "Chargement…"), hint = el("small"), glyph = icon("mdi:history");
    const scores = el("span", "confidence-scores");
    const entry = el("button", "", symbol(roomIcon(panel.ha, room)),
      el("span", "spacer", room.name, el("span", "learning-state", glyph, label), hint),
      scores);
    entry.type = "button";
    entry.onclick = () => open(i);
    const info = iconButton("Diagnostic thermique · " + room.name, "information-outline", () => showDiagnostic(room, info));
    info.className = "thermal-info";
    list.append(el("div", "learning-entry", entry, info));
    buffers.set(room.climate, { samples: new Map(), track, duration, percent, line, tile, room,
      status, label, hint, glyph, scores });
    tile.append(status);
    return tile;
  });
  list.append(note("Les barres indiquent la confiance dans les prévisions. L’icône d’information donne le détail par pièce."));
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
      const warning = !!data?.slow_heating;
      item.learning = warning ? "Chauffe insuffisante" : text;
      item.status.hidden = !warning;
      item.label.textContent = warning ? item.learning :
        state === "ready" ? "Terminé" : state === "collecting" ? "En cours" : text;
      item.label.parentElement.className = "learning-state " + (warning ? "warning" : state);
      item.glyph.icon = warning ? "mdi:alert" : glyph;
      item.hint.textContent = data?.recalculating ? "Recalcul en cours…" : observationNote(data) || (warning ? text : "");
      item.label.title = hint || "";
      const score = (name, level) => confidenceBars(el, level, name + " · " +
        (level ? "Confiance " + ui.confidence[level] : "Sans mesure"));
      item.scores.replaceChildren(score("Chauffe", data?.heating_confidence), score("Refroidissement", data?.cooling_confidence));
      updateLabel(item);
    }
    batch.update({
      loading: missing || loading,
      recalculating: Object.values(results || {}).some((item) => item.recalculating),
    });
    total.textContent = missing ? "Indisponible" : loading ? "Chargement…" : learned + "/" + buffers.size;
  }
  panel.watchLearning(signal, null, updateLearning, () => updateLearning(null));
  // The heating wave only occupies its final height after the first history paint.
  const ready = Promise.withResolvers();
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
    ready.resolve();
  }
  function queue() {
    if (!frame && !signal.aborted && !document.hidden) frame = requestAnimationFrame(paint);
  }
  document.addEventListener("visibilitychange", queue, { signal });
  timer = setInterval(queue, 60000);
  signal.addEventListener("abort", () => {
    ready.resolve();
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
  return ready.promise;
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
  return { target, decisions, snapshots };
}

function projectSeries(history, { room, sensors, humidity, inputs, target, start, until, ui }) {
  const readings = new Map([...inputs].map((id) => [id, pointsFor(history, id, (s) => numeric(s.s))]));
  const air = sensors.temperature
    ? pointsFor(history, sensors.temperature, (s) => ui.sensorTemperature(s.s, s.a))
    : sensors.external ? [] : pointsFor(history, room.climate, (s) => numeric(s.a?.current_temperature));
  const wet = humidity
    ? pointsFor(history, humidity, (s) => numeric(s.s))
    : pointsFor(history, room.climate, (s) => numeric(s.a?.current_humidity));
  const activity = pointsFor(history, room.climate, ui.heatingAction);
  const heating = heatWindow(activity, start, until);
  const series = [
    ["temp", "Température", "#098ce0", air, "mdi:thermometer"],
    ["target", "Consigne", "#f28512", target, "mdi:target"],
    ["humidity", "Humidité", "#11988d", wet, "mdi:water-outline"],
    ["heat", "Chauffe", "var(--climate-heat)", activity, "mdi:fire"],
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
    if (s.id === "forecast") {
      return {
        id: s.id, name: "Prévision", type: "line", data: s.data, color: s.color,
        xAxisIndex: 0, yAxisIndex: 0, connectNulls: false, showSymbol: false,
        lineStyle: { width: 2.4, type: [4, 4] },
        tooltip: { valueFormatter: s.format },
      };
    }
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
  const other = el("div", "checks", el("h3", "", title));
  if (variant) other.dataset.variant = "true";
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
    (match || code === outcome.unavailable ? group : other).append(trigger, data);
  });
  if (group.childElementCount > 1) context.checks.push(group);
  if (other.childElementCount > 1) context.other.push(other);
}

// Read the decision as it was recorded. Today's weather and profile can differ.
function adjustmentDetail({ el, icon, note, temp }, s) {
  const trace = s.analysis?.adjustment;
  const body = el("div", "adjustment-body");
  const fold = el("details", "other-rules adjustment",
    el("summary", "", "Ajustement de la consigne", icon("mdi:chevron-down")), body);
  if (!trace) {
    body.append(note("Le détail du calcul n’a pas été enregistré pour cette décision."));
    return fold;
  }
  const { reason, cold, solar, net, step, threshold, previous, gap, wait_minutes: wait, delay_minutes: delay } = trace;
  const skipped = {
    lead: "L’anticipation du planning est prioritaire sur l’ajustement météo.",
    minimum: "Ce profil fixe un minimum hors créneau. La météo ne le modifie pas.",
    limits: "Le pas ou les limites de la vanne ne permettent pas d’ajuster cette consigne.",
    reset: "La correction précédente ne respecte plus les limites autorisées.",
    waiting: "En attente du prochain calcul météo.",
  };
  if (skipped[reason] || !Number.isFinite(net)) {
    body.append(note(skipped[reason] || "Détail du calcul indisponible."));
    return fold;
  }
  const signed = n => (n > 0 ? "+" : n < 0 ? "−" : "") +
    Math.abs(n).toLocaleString("fr-FR", { maximumFractionDigits: 6 }) + " °C";
  const unavailable = { missing: "Mesure indisponible", learning: "Apprentissage insuffisant",
    loading: "Historique en cours de chargement" };
  const line = (label, value, glyph, status, hint) => el("div", "adjustment-row",
    glyph ? icon(glyph) : null, el("div", "spacer", label, hint ? note(unavailable[status] || hint) : null),
    el("strong", "", status ? "—" : signed(value)));
  const approx = Math.abs(cold - solar - net) > 0.000001 ? "≈ " : "";
  body.append(
    line("Froid extérieur", cold, "mdi:snowflake", trace.cold_status, "Pertes en plus par rapport à 10 °C dehors"),
    line("Apport solaire", -solar, "mdi:weather-sunny", trace.solar_status, "Chaleur apportée sans chauffage"),
    el("div", "adjustment-row adjustment-total", "Bilan sur 1 h", el("strong", "", approx + signed(net))),
  );
  if (previous) body.append(line("Correction précédente", previous), line("Écart à compenser", gap));
  body.append(el("div", "adjustment-row", "Seuil pour un pas de " + temp(step), el("strong", "", temp(threshold))));
  const explanation = {
    below: trace.cold_status && trace.solar_status ? "Aucune estimation météo exploitable."
      : "L’écart reste inférieur au seuil de changement.",
    confirm: "La tendance doit durer " + delay + " min. Encore " + wait + " min de confirmation.",
    hold: "Les changements sont espacés de " + delay + " min. Encore " + wait + " min d’attente.",
    range: "Un cran de plus sortirait de la plage du profil.",
    floor: "Une règle impose une température minimale.",
    valve: "La vanne ne peut pas aller plus loin.",
    applied: "Tendance confirmée. La consigne " + (gap > 0 ? "monte" : "baisse") + " de " + temp(step).replace(" ", " ") + ".",
  };
  body.append(el("div", "adjustment-result",
    el("strong", "", (reason === "applied" ? "Nouvelle consigne" : "Consigne maintenue") + " à " + temp(s.target)),
    note(explanation[reason])));
  return fold;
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
    panel.analysisView = {};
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
  const forecast = forecastView(panel, room, signal, ui, time, update, renderPlot, clearSelection);
  const top = el("div", "sheet-top", panel.roomHeading(room, rooms, "var(--primary-color)"),
    el("div", "dates",
      iconButton("Jour précédent", "chevron-left", () => selectDate(dayOffset(date, -1))),
      dateButton, next), forecast.toggle);
  const graph = el("div", "plot"),
    rules = el("div", "decision-rules"),
    details = el("ha-card", "explanation");
  const body = el("div", "analysis-body");
  const notice = el("div");
  const layout = el("div", "room-analysis", top, el("ha-card", "history", notice, graph), body);
  host.replaceChildren(el("style", "", css), layout);
  if (live) layout.classList.add("live");
  const learning = live && showLearning(panel, body, signal, ui, room, forecast.invalidate);
  // Household sessions receive no editable plans, rules or condition inputs.
  const info = panel.analysisInfo?.[room.id];
  const common = (panel.saved.common_rules || []).filter(
    (rule) => rule.enabled !== false && Object.hasOwn(rule.targets, room.id),
  );
  const local = (room.rules || []).filter((rule) => rule.enabled !== false);
  const decision = panel.decisionSensor(room);
  if (decision || panel.admin) body.prepend(details);
  const inspect = inspector(panel, ui, signal, "Détail de la décision", rules);
  const watched = (info?.entities || []).filter((id) => panel.ha.states[id]?.attributes.device_class === "humidity");
  const sensors = panel.measurementSensors(room);
  const outside = panel.saved.outdoor_temperature_sensor || room.outdoor_temperature_sensor;
  const solar = panel.saved.solar_irradiance_sensor || room.solar_irradiance_sensor;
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
  const chartInputs = new Set([decision, room.climate, sensors.temperature, humidity, ...inputs].filter(Boolean));
  const ids = [...new Set([...chartInputs, outside, solar].filter(Boolean))];
  const history = new Map(ids.map((id) => [id, new Map()]));
  let readings, target, heating, decisions, step;
  let decisionsDirty = true;
  const hidden = new Set(["humidity"]);
  const chart = el("ha-chart-base");
  chart.selectMode = "point";
  chart.zoomSlider = "never";
  const keys = el("div", "keys");
  const cursor = el("button", "cursor"), change = el("div", "change");
  cursor.type = "button";
  function clearSelection() {
    selected = null;
    ui.refresh(renderSelection);
  }
  cursor.onclick = clearSelection;
  const alerts = el("details", "control-alerts");
  const overlays = el("div", "overlays", cursor, change, el("span", "step-point"));
  const plot = el("div", "curves", chart, overlays);
  const pins = el("div", "data-pins");
  overlays.append(pins);
  const positionStep = () => {
    if (!chart.chart || chart.hidden) return;
    const pixel = (v) => chart.chart.convertToPixel({ yAxisIndex: 0 }, Number(v));
    if (!change.hidden) {
      const y = pixel(change.dataset.target);
      if (Number.isFinite(y)) overlays.style.setProperty("--step-y", y + "px");
    }
    for (const pin of pins.children) {
      const y = pixel(pin.dataset.value);
      if (Number.isFinite(y)) pin.style.top = y + "px";
    }
  };
  chart.addEventListener("chart-setup", () => {
    sharpenChart(chart);
    chart.chart?.on("rendered", positionStep);
    positionStep();
  }, { signal });
  const wave = el("div", "wave"), ticks = el("div", "ticks"), profiles = el("div", "profiles");
  const tracks = el("div", "tracks", wave, ticks, profiles);
  let snapshots = [], series = [], selected = null, redraw, timer;
  let lastDecision, lastCount, until, slim;
  let air = [];
  const bands = [];
  let chosenBand;
  const percent = (ms) => 100 * ms / (until - start) + "%";
  const onSelect = (stamp) => {
    selected = Math.max(start, Math.min(stamp, until));
    ui.refresh(renderSelection);
  };
  chart.addEventListener("chart-select", (e) => {
    const stamp = e.detail?.start;
    if (!Number.isFinite(stamp)) return;
    // Compare actual reports, not a temperature interpolated between them.
    const i = forecast.active ? indexAt(air, stamp) : -1;
    if (air[i]?.[1] != null) {
      const next = air[i + 1];
      onSelect(next?.[1] != null && next[0] - stamp < stamp - air[i][0] ? next[0] : air[i][0]);
    } else onSelect(stamp);
  });
  // HA defers canvas resizing. Resize in the same frame as the tracks so
  // rotating a tablet cannot leave a narrow chart above full-width periods.
  const observer = new ResizeObserver(() => {
    if (signal.aborted || !series.length || !graph.clientWidth) return;
    if (slim !== (graph.clientWidth < 560)) renderPlot();
    else {
      paintStrokes(wave);
      renderCursor(selected ?? until);
    }
    if (!chart.hidden && chart.clientWidth && chart.chart) {
      sharpenChart(chart);
      if (chart.chart.getWidth() !== chart.clientWidth || chart.chart.getHeight() !== chart.clientHeight)
        chart.chart.resize();
    }
  });
  observer.observe(graph);
  const ready = Promise.withResolvers();
  function update() {
    if (signal.aborted) return;
    until = Math.max(start + 1, Math.min(end, Date.now()));
    // Keep the previous frame usable by the cursor and resize observer until
    // the whole decision series has been rebuilt.
    if (decisionsDirty) {
      ({ target, decisions, snapshots } = projectDecisions(history, decision, room.id));
      renderIncidents();
      decisionsDirty = false;
    }
    step = target.findLastIndex(([t, v], i) => t <= until && v != null &&
      target[i - 1]?.[1] != null && target[i - 1][1] !== v);
    ({ readings, series, heating } = projectSeries(history, {
      room, sensors, humidity, inputs, target, start, until, ui,
    }));
    if (series.length && series.every((s) => hidden.has(s.id))) hidden.clear();
    if (!series.length)
      graph.replaceChildren(note("Aucune mesure enregistrée pour cette journée."), alerts);
    else if (!chart.isConnected) graph.replaceChildren(keys, forecast.controls, plot, tracks, forecast.details, alerts);
    air = series.find(s => s.id === "temp")?.points || [];
    if (forecast.active) forecast.update({
      air, target, heating: heating.spans, until,
      outdoor: pointsFor(history, outside, s => ui.sensorTemperature(s.s, s.a)),
      sunlight: pointsFor(history, solar, s => {
        const watts = numeric(s.s);
        return s.a?.unit_of_measurement === "W/m²" && watts >= 0 && watts <= 1600 ? watts : null;
      }),
    });
    renderPlot();
    ready.resolve();
  }

  function identity(s) {
    if (s.manual) return ["Manuel", manualTheme];
    if (s.source === "window") return [sources.window, ["mdi:window-open-variant", "#657983"]];
    const label = passive(s) ? name(s) : s.profile_name || (s.profile && profile(s.profile)) || name(s);
    return [label, profileTheme(label, s.profile_style || room.profiles?.[s.profile])];
  }

  // This band explains the requested setpoint, including manual changes.
  // Never extrapolate the plan into missing Recorder intervals.
  function renderProfiles() {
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
      // Changes to the rule or the decoration alone do not start a new period.
      const key = s && JSON.stringify([passive(s) || s.source === "window" ? s.source : s.profile, label, value]);
      if (last?.key === key) {
        last.theme = theme;
        continue;
      }
      if (last) last.end = t;
      last = { t, key, label, theme, value, end: until };
      periods.push(last);
    }
    profiles.replaceChildren();
    bands.length = 0;
    chosenBand = null;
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
        band.ariaPressed = false;
        band.onclick = () => onSelect(t);
      }
      bands.push([t, key ? band : null]);
      profiles.append(band);
    }
    if (rules.isConnected) showStrip();
  }

  // The mobile sheet covers the chart. Mirror its scale without duplicating buttons.
  function showStrip() {
    strip.hidden = profiles.hidden;
    strip.replaceChildren(el("span", "", "0 h"), el("span", "", time(until)));
    for (const band of profiles.children) {
      const segment = el("i");
      segment.style.cssText = band.style.cssText;
      strip.append(segment);
    }
  }

  function renderIncidents() {
    const faults = [];
    for (let i = 0; i < decisions.length; i++) {
      const [t, s] = decisions[i];
      if (!s?.fault || decisions[i - 1]?.[1]?.fault || t > until) continue;
      const row = el("button", "", el("time", "", time(t)), s.error || "Défaut de pilotage", icon("mdi:chevron-right"));
      row.type = "button";
      row.onclick = () => {
        alerts.open = false;
        onSelect(t);
      };
      faults.push(row);
    }
    alerts.hidden = !faults.length;
    alerts.replaceChildren(el("summary", "", icon("mdi:alert-outline"),
      faults.length + (faults.length > 1 ? " alertes de pilotage" : " alerte de pilotage"),
      icon("mdi:chevron-right")), ...faults);
  }

  // Moving the cursor must not recreate the canvas data, wave or focused buttons.
  function renderCursor(stamp) {
    const predicted = forecast.select(selected, air[indexAt(air, stamp)]?.[1]);
    const chosen = selected !== null && stamp < until ? bands[indexAt(bands, stamp)]?.[1] : null;
    if (chosenBand !== chosen) {
      if (chosenBand) chosenBand.ariaPressed = false;
      if (chosen) chosen.ariaPressed = true;
      chosenBand = chosen;
    }
    pins.replaceChildren();
    if (!chart.hidden && selected !== null) {
      if (predicted != null) {
        const dot = el("span", "reading-pin");
        dot.dataset.value = predicted;
        dot.style.color = "var(--forecast)";
        pins.append(dot);
      }
      for (const s of series) {
        if (hidden.has(s.id) || (s.id !== "target" && s.id !== "temp")) continue;
        if (forecast.active && s.id === "target") continue;
        const i = indexAt(s.points, stamp);
        let value = s.points[i]?.[1];
        if (value == null) continue;
        // The temperature line is linear, whereas the setpoint is a step.
        const next = s.points[i + 1];
        if (s.id === "temp" && next && stamp > s.points[i][0]) {
          if (next[1] == null) continue;
          value += (next[1] - value) * (stamp - s.points[i][0]) / (next[0] - s.points[i][0]);
        }
        const dot = el("span", "reading-pin");
        dot.dataset.value = value;
        dot.style.color = s.color;
        pins.append(dot);
      }
    }
    overlays.style.setProperty("--marker", percent(stamp - start));
    cursor.textContent = time(stamp);
    cursor.disabled = selected === null;
    cursor.hidden = forecast.active && selected === null;
    cursor.title = cursor.disabled ? "" : "Revenir à la dernière mesure";
    cursor.ariaLabel = cursor.disabled ? time(stamp) : time(stamp) + " · " + cursor.title;
    change.hidden = forecast.active || step < 0 || hidden.has("target") ||
      Math.abs(target[step][0] - stamp) * tracks.clientWidth / (until - start) < (cursor.disabled ? 82 : 94);
    if (!change.hidden) {
      const [t, v] = target[step];
      const delta = v - target[step - 1][1];
      overlays.style.setProperty("--delta", percent(t - start));
      change.dataset.target = v;
      change.textContent = time(t) + " · " + (delta > 0 ? "+" : "") + temp(Math.round(delta * 100) / 100);
    }
    positionStep();
  }

  function renderPlot() {
    ui.refresh(drawPlot);
  }

  function drawPlot() {
    if (!series.length) return renderSelection();
    if (graph.clientWidth) slim = graph.clientWidth < 560;
    const visible = series.filter((s) => !hidden.has(s.id));
    if (forecast.data?.length) visible.push({
      id: "forecast", data: forecast.data,
      color: getComputedStyle(forecast.toggle).color,
      format: value => value == null ? "—" : temp(Math.round(value * 10) / 10),
    });
    renderChart(chart, visible, { start, until, time, slim });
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
    renderProfiles();
    renderSelection();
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
            renderPlot();
          }, symbol(s.glyph, s.color));
        b.style.setProperty("--series", muted ? "var(--secondary-text-color)" : s.color);
        b.ariaLabel = s.name + " · " + value;
        b.ariaPressed = !muted;
        b.classList.toggle("muted-series", muted);
        return b;
      }));
      renderCursor(stamp);
    }
    if (!decision && !panel.admin) return;
    const point = decisions[indexAt(decisions, stamp)];
    strip.style.setProperty("--marker", percent((point?.[1] ? point[0] : stamp) - start));
    const current = point?.[1] ? point : undefined;
    if (current && lastDecision === current && lastCount === decisions.length) return;
    lastDecision = current;
    lastCount = decisions.length;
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
  const withSeconds = new Intl.DateTimeFormat("fr-FR", {
    timeZone: panel.zone, hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
  });
  const previous = iconButton("Décision précédente", "chevron-left", () => move(-1));
  const following = iconButton("Décision suivante", "chevron-right", () => move(1));
  const at = el("strong");
  at.setAttribute("aria-live", "polite");
  const navigation = el("div", "decision-nav", previous,
    el("div", "spacer", at, note(room.name + " · " + dayLabel)), following);
  const content = el("div", "decision-content");
  const strip = el("div", "decision-strip");
  strip.hidden = true;
  strip.setAttribute("aria-hidden", "true");
  rules.append(navigation, strip, content);
  const actions = detailsFooter(ui, "Détail de la décision", "mdi:format-list-checks", () => {
    if (selected === null && lastDecision) onSelect(lastDecision[0]);
    inspect();
    panel.inspectionDrawer.card.addEventListener("keydown", navigateDecision);
    showStrip();
    ui.refresh(() => renderDecision(lastDecision));
  });
  function navigateDecision(event) {
    if (event.defaultPrevented || event.altKey || event.metaKey || event.ctrlKey) return;
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    move(event.key === "ArrowLeft" ? -1 : 1);
  }
  function move(direction) {
    const row = snapshots[indexAt(snapshots, selected ?? until) + (direction < 0 && !lastDecision ? 0 : direction)];
    if (!row) return;
    onSelect(row[0]);
  }
  function chip(label, theme, value) {
    const node = el("span", "decision-chip", icon(theme[0]), el("span", "", label),
      el("strong", "", temp(value)));
    node.style.setProperty("--accent", theme[1]);
    return node;
  }
  function statusNotes(s) {
    const messages = [];
    if (s.source === "disabled" || s.manual) {
      messages.push(note("Le thermostat conserve sa propre consigne."));
    } else if (s.source === "prestop" && s.next) {
      messages.push(note("L’inertie permet d’avancer la baisse prévue à " + time(Date.parse(s.next)) + "."));
    } else if (s.source === "preheat" && s.preheat) {
      const p = s.preheat;
      messages.push(note("Chauffe anticipée" +
        " · " + temp(p.target) + " pour " + time(p.due * 1000) +
        " · Durée estimée " + Math.round(p.minutes) + " min"));
    } else if (s.source === "forced") {
      messages.push(note("Le profil forcé est prioritaire sur le planning et les règles."));
    }
    const waiting = (s.source !== "window" && s.contact) ||
      (s.fault === false && s.error) || (s.pending && "Confirmation en attente");
    if (s.error && s.fault !== false) messages.push(alertBox(s.error, "warning"));
    else if (waiting || s.source === "gap" || (!passive(s) && s.target != null && s.actual !== s.target)) {
      const text = waiting || (s.source === "gap" ? "Aucun ordre transmis"
        : s.actual == null ? "Consigne du thermostat indisponible" : "Écart de consigne");
      messages.push(el("div", "proof", icon(waiting ? "mdi:clock-outline" : "mdi:information-outline"),
        el("span", "spacer", text), s.actual != null && s.actual !== s.target
          ? el("span", "amount", "Thermostat · " + temp(s.actual)) : null));
    }
    return messages;
  }
  function renderDecision(snapshot) {
    const i = indexAt(snapshots, selected ?? until);
    previous.disabled = i < (snapshot ? 1 : 0);
    following.disabled = i + 1 >= snapshots.length;
    if (!snapshot) {
      const message = snapshots.length ? "Aucune décision à cette heure."
        : "Aucune décision enregistrée pour cette journée.";
      details.replaceChildren(note(message));
      if (snapshots.length) details.append(actions);
      at.textContent = time(selected ?? until);
      content.replaceChildren(note(message));
      return;
    }
    const [t, s] = snapshot;
    const a = s.analysis;
    // Do not infer a handover or a confirmation across a Recorder outage.
    const prior = decisions[indexAt(decisions, t) - 1]?.[1];
    const handover = s.source === "schedule" && !s.rule && prior?.rule &&
      (prior.source === "rule" || prior.source === "common");
    const confirmed = prior?.pending && !s.pending && !s.error && !passive(s) &&
      s.target != null && prior.target === s.target && s.target === s.actual;
    const paused = s.source === "disabled";
    const title = passive(s)
      ? s.manual ? "Pilotage manuel" : sources[s.source]
      : s.target == null ? "Décision en attente" : "Pourquoi " + temp(s.target) + " ?";
    const planned = a?.planned_name || (a?.slot == null ? "Plage libre"
      : typeof a.slot === "number" ? "Fixe" : profile(a.slot));
    const heading = el("div", "detail-heading", el("h2", "", title),
      el("span", "muted detail-at", icon("mdi:clock-outline"),
        t === start ? "Début de journée" : "Décision de " + time(t)));
    const [label, theme] = identity(s);
    const plan = s.plan ? "Planning " + s.plan : "Planning";
    const rule = ["rule", "common"].includes(s.source) && s.rule;
    const before = profileTheme(planned, room.profiles?.[a?.slot]);
    const transition = rule && a?.planned != null && s.target != null &&
      (a.planned !== s.target || planned !== label);
    const origin = rule ? "Règle « " + rule + " »"
      : s.source === "schedule" ? s.rule || plan
      : s.source === "window" ? s.contact
      : s.source === "gap" ? planned : sources[s.source];
    const summary = el("div", "basis", symbol(...theme), el("div", "spacer",
      el("strong", "", label), origin && origin !== label ? note(origin) : null),
      passive(s) && s.actual != null ? el("span", "amount", temp(s.actual)) : null);
    summary.style.setProperty("--accent", theme[1]);
    const body = [heading, transition
      ? el("div", "decision-flow", chip(planned, before, a.planned),
        icon("mdi:arrow-right"), chip(label, theme, s.target))
      : summary];

    // Only explain conditions against the definition that was recorded then.
    const matches = panel.admin && a && (a.definition === info?.definition ||
      (!a.common && a.definition === info?.local_definition));
    const explanation = { ...ui, states: panel.ha.states, readings, room,
      commonRules: panel.saved.common_rules, t, s, checks: [], other: [] };
    if (transition) {
      const localRule = s.source === "rule";
      const codes = localRule ? a.rules : a.common;
      const j = codes?.findIndex((code) => [outcome.match, outcome.held, outcome.heldUnavailable].includes(code));
      const item = matches && (localRule ? local : common)[j];
      const conditions = item ? [item.conditions].flat().filter((c) => c.enabled !== false) : [];
      const held = codes?.[j] === outcome.held || codes?.[j] === outcome.heldUnavailable;
      const cause = conditions.length === 1 ? conditions[0] : null;
      const state = cause?.condition === "state" && !cause.attribute && !cause.alias &&
        typeof cause.entity_id === "string" && cause.entity_id.startsWith("switch.");
      const reason = state && cause.state === "on" ? " car l’interrupteur est allumé"
        : state && cause.state === "off" ? " car l’interrupteur est éteint"
        : cause ? " (" + describe(cause, a.slot, explanation) + ")" : "";
      body.push(note("La règle « " + rule + " » " + (held
        ? "reste active jusqu’à la fin de sa durée minimale."
        : "remplace la consigne du planning" + (s.plan ? " " + s.plan : "") + reason + ".")));
    }
    if (handover) {
      body.push(note("Le planning prend le relais de la règle « " + prior.rule + " »." +
        (s.target != null && s.target === prior.target ? " La consigne reste à " + temp(s.target) + "." : "")));
    }
    const adjustment = () => note(s.correction_reason + " · " +
      (s.correction > 0 ? "+" : "−") + temp(Math.abs(s.correction)) +
      " sur " + temp(s.base_target));
    if (s.correction && s.correction_reason) body.push(adjustment());
    details.replaceChildren(...body, ...statusNotes(s), actions);
    if (!rules.isConnected) return;

    const sameSecond = (point) => point && Math.floor(point[0] / 1000) === Math.floor(t / 1000);
    at.textContent = withSeconds.format(t) + (sameSecond(snapshots[i-1]) || sameSecond(snapshots[i+1])
      ? "," + String(t % 1000).padStart(3, "0") : "");
    const eventLabel = confirmed ? "Confirmation du thermostat" : handover ? "Reprise du planning" : origin;
    const result = el("div", "decision-result", symbol(...theme),
      el("div", "spacer", el("strong", "", label), eventLabel && eventLabel !== label ? note(eventLabel) : null),
      el("strong", "amount", temp(setpoint(s))));
    result.style.setProperty("--accent", theme[1]);
    const { checks, other } = explanation;
    if (a) checks.push(el("div", "basis", symbol("mdi:calendar-clock", before[1]),
      el("div", "spacer", plan, note(planned + (a.slot == null && a.planned != null ? " par défaut" : ""))),
      a.planned != null ? el("span", "amount", temp(a.planned)) : null));
    if (matches && !paused && !s.manual && s.source !== "forced") {
      if (room.plans.length > 1 && a.variants)
        renderChecks(explanation, "Variantes", room.plans.slice(1), a.variants, a.standard, true);
      if (a.base && a.common?.length && common.length)
        renderChecks(explanation, "Règles communes", common, a.common, a.slot, false);
      if (a.base && local.length && a.rules?.length)
        renderChecks(explanation, "Règles de la pièce", local, a.rules, a.slot, false);
    } else if (panel.admin && !matches) {
      checks.push(el("div", "checks", note(a
        ? "Configuration modifiée depuis cette décision." : "Détail des conditions non enregistré.")));
    }
    if (a?.closed || s.source === "window") checks.push(el("div", "basis",
      symbol(a?.closed ? "mdi:window-closed-variant" : "mdi:window-open-variant"),
      el("div", "spacer", "Ouvrants", note(a?.closed ? "Fenêtre fermée" : s.contact || "Fenêtre ouverte"))));
    if (s.tolerance && s.base_target != null) {
      checks.push(el("div", "basis", symbol("mdi:thermometer"),
        el("div", "spacer", "Consigne du profil · " + temp(s.base_target),
          note("Plage de " + temp(s.base_target - s.tolerance) + " à " + temp(s.base_target + s.tolerance)),
          s.correction && s.correction_reason ? adjustment() : null)));
      const fold = adjustmentDetail(ui, s);
      fold.open = !!content.querySelector(".adjustment[open]");
      checks.push(fold);
    }
    content.replaceChildren(result, ...checks, ...statusNotes(s));
    const count = other.reduce((n, group) => n + group.querySelectorAll(".rule-button").length, 0);
    if (!count) return;
    const othersLabel = other.some((group) => group.dataset.variant)
      ? "Autres conditions (" + count + ")"
      : count + (count > 1 ? " règles non retenues" : " règle non retenue");
    content.append(el("details", "other-rules",
      el("summary", "", othersLabel, icon("mdi:chevron-down")),
      ...other));
  }

  function receive({ states }) {
    if (signal.aborted) return;
    // Keep weather for a later toggle without redrawing the entire chart on
    // every irradiance report when forecasts are hidden.
    let repaint = forecast.active || decisionsDirty;
    for (const [id, rows] of Object.entries(states || {})) {
      const buffer = history.get(id);
      if (!buffer) continue;
      if (chartInputs.has(id)) repaint = true;
      if (id === decision) decisionsDirty = true;
      for (const row of rows) {
        const t = Math.max(start, Math.floor(row.lu * 1000));
        if (t < end) buffer.set(t, row);
      }
    }
    if (repaint && !redraw)
      redraw = requestAnimationFrame(() => {
        redraw = null;
        update();
      });
  }
  signal.addEventListener(
    "abort",
    () => {
      observer.disconnect();
      ready.resolve();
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
  return Promise.all([ready.promise, learning]);
}
