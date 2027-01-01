// The plot uses elapsed milliseconds, including on 23- and 25-hour days.
const MINUTE = 60000;
const MAX_AGE = 45 * MINUTE;

// Each actual change resets the clock. Take the last report known at the
// origin, never an interpolation towards a measurement still in the future.
export function periods({ air, target, outdoor, heating, until }, hours) {
  const result = [];
  let probe = -1, weather = -1, action = -1;
  for (let i = 0; i < target.length; i++) {
    let [at, goal] = target[i];
    if (goal == null) continue;
    const stop = Math.min(until, target[i + 1]?.[0] ?? until);
    while (at < stop) {
      while (air[probe + 1]?.[0] <= at) probe++;
      const current = air[probe];
      if (current?.[1] == null || at - current[0] > MAX_AGE) {
        at = air[probe + 1]?.[0] ?? stop;
        continue;
      }
      while (outdoor[weather + 1]?.[0] <= at) weather++;
      while (heating[action + 1]?.from <= at) action++;
      const origin = { at, air: current[1], target: goal };
      if (outdoor[weather]?.[1] != null) origin.outdoor = outdoor[weather][1];
      const span = heating[action];
      if (span?.value === 1) {
        if (goal > origin.air) origin.elapsed = (at - span.from) / MINUTE;
        else if (at === target[i][0]) origin.stopped = 0;
      } else if (span?.value === 0 && heating[action - 1]?.value === 1) {
        origin.stopped = (at - span.from) / MINUTE;
      }
      let end = Math.min(stop, at + hours * 60 * MINUTE);
      // Stop at a lost probe and wait for a new valid starting temperature.
      for (let j = probe + 1; j < air.length && air[j][0] < end; j++) {
        if (air[j][1] == null) {
          end = air[j][0];
          break;
        }
      }
      result.push({ origin, end });
      at = end;
    }
  }
  return result;
}

function valueAt({ origin, values }, stamp) {
  const age = (stamp - origin.at) / MINUTE;
  const m = Math.floor(age);
  return values[m] + (age - m) * (values[Math.ceil(age)] - values[m]);
}

// Score each real report exactly once. A boundary belongs to the forecast
// that just ended, before the next forecast adopts the measured temperature.
export function compare(periods, curves, air) {
  const data = [], spans = [];
  let sum = 0, count = 0, probe = 0;
  periods.forEach(({ origin, end }, i) => {
    const values = curves[i];
    if (!values) return;
    const span = { origin, end, values };
    spans.push(span);
    const start = origin.at;
    data.push({ value: [start, origin.air], symbolSize: 8, symbol: "emptyCircle" });
    for (let t = start + MINUTE; t < end; t += MINUTE) {
      data.push([t, values[(t - start) / MINUTE]]);
    }
    const finish = [end, valueAt(span, end)];
    const next = periods[i + 1]?.origin;
    // Keep an interrupted prediction visible alongside its new starting point.
    const split = next?.at === end && Math.abs(next.air - finish[1]) > 0.15;
    data.push(split ? { value: finish, symbol: "circle", symbolSize: 5 } : finish, [end, null]);
    while (probe < air.length && air[probe][0] <= end) {
      const [stamp, actual] = air[probe++];
      if (stamp <= start || actual == null) continue;
      sum += Math.abs(valueAt(span, stamp) - actual);
      count++;
    }
  });
  return { data, spans, error: count ? sum / count : null };
}

export function forecastView(panel, room, signal, { el, icon, temp }, time, refresh, repaint) {
  const view = panel.analysisView;
  let active = !!view.forecast, hours = view.hours ?? 2, request, result, message;
  const eye = icon(active ? "mdi:eye-outline" : "mdi:eye-off-outline");
  const toggle = el("button", "forecast-toggle", el("span", "forecast-dash"), "Prévision", eye);
  const options = el("div", "forecast-options");
  options.setAttribute("role", "group");
  options.ariaLabel = "Intervalle maximal entre deux calculs";
  const controls = el("div", "forecast-controls",
    el("span", "", "Recalcul", el("span", "", " toutes les")), options);
  const details = el("div", "forecast-details");
  toggle.type = "button";
  toggle.ariaPressed = active;
  controls.hidden = details.hidden = !active;
  function invalidate() {
    request = result = null;
    refresh();
  }
  toggle.onclick = () => {
    view.forecast = active = !active;
    toggle.ariaPressed = active;
    eye.icon = active ? "mdi:eye-outline" : "mdi:eye-off-outline";
    controls.hidden = details.hidden = !active;
    invalidate();
  };
  for (const duration of [1, 2, 4]) {
    const choice = el("button", "", duration + " h");
    choice.type = "button";
    choice.ariaPressed = hours === duration;
    choice.onclick = () => {
      if (hours === duration) return;
      view.hours = hours = duration;
      for (const btn of options.children) btn.ariaPressed = btn === choice;
      refresh();
    };
    options.append(choice);
  }

  function update(inputs) {
    const slots = periods(inputs, hours);
    const origins = slots.map(s => s.origin);
    // A new reading updates the score, not the forecast. Reuse the reply until
    // the set of starting conditions changes, even during a live stream.
    const key = JSON.stringify([hours, origins]);
    if (request?.key === key) {
      if (request.curves) result = compare(slots, request.curves, inputs.air);
      return;
    }
    result = null;
    const pending = request = { key };
    if (!origins.length || origins.length > 128) {
      message = !origins.length ? "Aucune mesure avec une consigne exploitable."
        : "Trop de changements de consigne pour cette journée.";
      return;
    }
    message = "Calcul des prévisions…";
    panel.call("forecast", { room_id: room.id, origins, hours }).then(curves => {
      if (signal.aborted || pending !== request) return;
      pending.curves = curves;
      message = "Historique d’apprentissage insuffisant pour cette période.";
      refresh();
    }).catch(() => {
      if (signal.aborted || pending !== request) return;
      request = null;
      message = "Prévision indisponible.";
      repaint();
    });
  }

  const temperature = n => temp(Math.round(n * 10) / 10);
  function select(stamp, air) {
    if (!active) return;
    if (!result?.spans.length) {
      details.textContent = message;
      return;
    }
    const span = result.spans.find(s => s.origin.at <= stamp && stamp <= s.end);
    const predicted = span ? valueAt(span, stamp) : null;
    const delta = predicted == null || air == null ? null
      : (Math.round(air * 10) - Math.round(predicted * 10)) / 10;
    const age = span ? Math.round((stamp - span.origin.at) / MINUTE) : 0;
    const duration = age < 60 ? age + " min" : Math.floor(age / 60) + " h" +
      (age % 60 ? " " + String(age % 60).padStart(2, "0") : "");
    const error = result.error?.toLocaleString("fr-FR", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    details.replaceChildren(
      el("div", "", el("span", "forecast-air", "Mesuré " + (air == null ? "—" : temperature(air))),
        el("span", "forecast-value", el("span", "forecast-dash"), "Prévu " + (span ? temperature(predicted) : "—")),
        el("span", "forecast-gap", "Écart " + (delta == null ? "—" : (delta > 0 ? "+" : "") + temp(delta)))),
      el("div", "", el("span", "", "Écart absolu moyen ", el("strong", "", error ? error + " °C" : "—")),
        el("span", "", span ? "Calcul de " + time(span.origin.at) + " · +" + duration : "Hors prévision")),
    );
    return predicted;
  }
  return {
    toggle, controls, details, update, select, invalidate,
    get active() { return active; },
    get data() { return result?.data; },
  };
}
