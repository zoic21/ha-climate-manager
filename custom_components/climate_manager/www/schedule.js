// Pure scheduling operations. A preview never changes the saved plan or panel draft.
export const clock = (n) => [Math.floor(n / 60), n % 60].map((v) => String(v).padStart(2, "0")).join(":");
export const intervalLabel = (s) => clock(s.start) + " – " + clock(s.end);
export const profileKey = (name) => name.toLocaleLowerCase("fr");

// Equal temperatures can still refer to different profiles or fixed targets.
export function dayGroups(week, grouped) {
  const groups = [];
  week.forEach((slots, day) => {
    const previous = week[day - 1];
    if (grouped && previous?.length === slots.length && slots.every((s, i) =>
      s.start === previous[i].start && s.end === previous[i].end && s.target === previous[i].target))
      groups.at(-1).push(day);
    else groups.push([day]);
  });
  return groups;
}

// Visual gaps must never become explicit slots for schedule.internal.
export function dayIntervals(slots) {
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

export class SlotEdit {
  constructor(slots, original, defaultTarget) {
    this.slots = slots;
    this.original = original;
    this.slot = { target: defaultTarget, ...original };
    this.split = null;
    this.moveStart = false;
    this.moveEnd = false;
    // Only the original neighbours can share a boundary. Never link across a gap.
    const index = slots.indexOf(original);
    if (index < 0) return;
    if (slots[index - 1]?.end === original.start) this.previous = slots[index - 1];
    if (slots[index + 1]?.start === original.end) this.next = slots[index + 1];
  }

  divide() {
    const { start, end, target } = this.slot;
    this.split = { at: Math.floor((start + end) / 2), target };
  }

  project() {
    const { slot, split, previous, next, moveStart, moveEnd } = this;
    if (slot.start === null || slot.end === null || split?.at === null)
      return { error: "Saisissez les heures au format HH:MM." };
    if (slot.start >= slot.end)
      return { error: "La fin doit être après le début du créneau." };
    if (split && (split.at <= slot.start || split.at >= slot.end))
      return { error: "Choisissez une heure à l’intérieur du créneau." };
    if (moveStart && slot.start <= previous.start)
      return { error: "Le créneau précédent doit finir après " + clock(previous.start) + "." };
    if (moveEnd && slot.end >= next.end)
      return { error: "Le créneau suivant doit commencer avant " + clock(next.end) + "." };

    const untouched = this.slots.filter((s) => s !== this.original &&
      !(moveStart && s === previous) && !(moveEnd && s === next));
    // A linked neighbour can extend over a third slot even when the edited
    // slot itself lands entirely in a gap.
    const start = moveStart ? previous.start : slot.start;
    const end = moveEnd ? next.end : slot.end;
    const conflict = untouched.find((s) => s.start < end && start < s.end);
    if (conflict) return { error: "Chevauchement avec le créneau " + intervalLabel(conflict) + "." };

    const changes = split
      ? [{ ...slot, end: split.at }, { start: split.at, end: slot.end, target: split.target }]
      : [{ ...slot }];
    if (moveStart) changes.unshift({ ...previous, end: slot.start });
    if (moveEnd) changes.push({ ...next, start: slot.end });
    return { day: [...untouched, ...changes].sort((a, b) => a.start - b.start), changes };
  }
}

// Match only the profiles actually used by the source plan. Preserve local IDs
// and temperatures and return no applicable week if any target is missing.
export function prepareWeek(source, destination) {
  const byName = new Map(
    Object.entries(destination.profiles).map(([id, p]) => [profileKey(p.name), id]),
  );
  const week = structuredClone(source.plans[0].week);
  const missing = new Set();
  for (const slot of week.flat()) {
    if (typeof slot.target !== "string") continue;
    const name = source.profiles[slot.target].name;
    const id = byName.get(profileKey(name));
    if (id === undefined) missing.add(name);
    else slot.target = id;
  }
  return { week: missing.size ? null : week, missing: [...missing] };
}
