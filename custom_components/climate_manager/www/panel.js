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
const profile = (key) => labels.get(key) || key || "—";
const temp = (n) =>
  n === "off" ? "Arrêt" : typeof n === "number" ? n.toLocaleString("fr-FR") + " °C" : "—";
const clock = (n) => [Math.floor(n / 60), n % 60].map((v) => String(v).padStart(2, "0")).join(":");
const newWeek = () => Array.from({ length: 7 }, () => []);
const newCondition = () => [{ condition: "state", entity_id: "", state: "on" }];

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
.reading{font-weight:500;font-size:29px;font-variant-numeric:tabular-nums}.spacer{flex:1}
footer{position:sticky;bottom:0;padding:12px 16px;background:var(--card-background-color);box-shadow:0 -4px 20px #0001;z-index:3}
footer>.row{max-width:1048px;margin:auto}
.track{display:flex;overflow:hidden;border-radius:6px;height:20px;background:#53aa9238;flex:1;position:relative}.track span{position:absolute;height:100%;border-right:1px solid #fff6}
.day{display:grid;grid-template-columns:110px 1fr;gap:10px;align-items:center}
.week{display:grid;gap:4px}
.times{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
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
    this.editors = new WeakMap();
    this.dirty = false;
  }
  set hass(value) {
    this.ha = value;
    for (const input of this.shadowRoot.querySelectorAll(
      "ha-form, ha-selector, ha-code-editor, ha-menu-button",
    )) {
      input.hass = value;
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
      if (!this.dirty) this.load(await this.call("get"));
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
          if ([0, 3].includes(this.tab) && !this.dirty) this.render();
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
    this.dirty = true;
    if (this.preview) {
      this.preview = null;
      this.main.querySelector("[data-preview]")?.remove();
    }
    this.footer.hidden = false;
    this.save.disabled = this.errors.size > 0;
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
    if (this.dirty)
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
    this.plan = index === this.index ? plan : 0;
    this.day = day;
    this.scrollTop = 0;
    this.tab = tab;
    this.index = index;
    this.render();
  }
  render() {
    const rooms = this.config.rooms;
    this.index = Math.min(this.index, Math.max(0, rooms.length - 1));
    const room = rooms[this.index];
    if (!this.main?.isConnected) this.layout();
    this.nav.active = String(this.tab);
    this.notice.hidden = true;
    this.save.disabled = this.errors.size > 0;
    this.footer.hidden = !this.dirty;
    const lastScroll = this.scrollTop;
    this.main.replaceChildren(this.notice);
    this.content(room);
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
    this.save = button("Enregistrer", () => this.commit(), "primary");
    this.footer = el(
      "footer",
      "",
      row(
        note("Modifications en attente"),
        el("div", "spacer"),
        button("Annuler", () => this.reload()),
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
    if (this.tab === 1) this.roomEditor(room);
    else this.planning(room);
  }
  overview() {
    if (this.dirty)
      this.main.append(
        note("Les décisions affichées correspondent à la dernière configuration enregistrée."),
      );
    this.main.append(
      el("h1", "", this.tab === 3 ? "Analyse des décisions" : "Chauffage par pièce"),
      grid(
        ...this.config.rooms.map((r, i) => {
          const s = this.status[r.id] || {};
          const next = s.next
            ? new Date(s.next).toLocaleString("fr-FR", {
                weekday: "short",
                hour: "2-digit",
                minute: "2-digit",
                timeZone: this.ha.config.time_zone,
              })
            : null;
          const mode = button(s.manual ? "Reprendre en Auto" : "Passer en Manuel", () =>
            this.request(async () =>
              this.load(await this.call("mode", { room_id: r.id, manual: !s.manual })),
            ),
          );
          mode.disabled = this.dirty;
          const state = this.ha.states[r.climate];
          return card(
            r.name,
            row(
              el("ha-badge", "", (s.simulation ?? r.simulation) ? "Simulation" : "Pilotage actif"),
              el("ha-badge", "", s.manual ? "Manuel" : "Auto"),
              s.pending ? el("ha-badge", "", "En attente") : null,
            ),
            row(
              el("span", "reading", temp(s.target)),
              note("Consigne relevée · " + temp(s.actual)),
            ),
            row(
              [
                s.profile ? profile(s.profile) : null,
                s.rule || sources[s.source] || "À enregistrer",
              ]
                .filter(Boolean)
                .join(" · "),
            ),
            s.error ? alertBox(s.error) : null,
            this.tab === 3
              ? note(
                  r.climate +
                    " · Température mesurée " +
                    temp(state?.attributes.current_temperature),
                )
              : null,
            this.tab === 3
              ? note(
                  "Planning · " +
                    (s.plan || "—") +
                    " · " +
                    (s.pending
                      ? "Confirmation en attente"
                      : s.manual
                        ? "Suivi suspendu"
                        : s.simulation
                          ? "Aucun ordre transmis"
                          : s.error
                            ? "Contrôle nécessaire"
                            : s.actual === s.target
                              ? "Consigne conforme"
                              : "Écart de consigne"),
                )
              : null,
            note(
              next
                ? "Prochain créneau · " +
                    next +
                    " · " +
                    profile(s.next_profile) +
                    " · " +
                    temp(s.next_target)
                : "Aucun changement de plage prévu",
            ),
            row(
              button("Réglages", () => this.navigate(1, i)),
              button("Planning", () => this.navigate(2, i)),
              mode,
            ),
          );
        }),
      ),
    );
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
    Object.assign(editor, { hass: this.ha, value, mode: "yaml", autocompleteEntities: true });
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
        if (input && !input.reportValidity()) return;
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
    for (const control of this.main.querySelectorAll("ha-input, ha-form")) {
      if (!control.reportValidity()) {
        control.scrollIntoView({ block: "center" });
        return false;
      }
    }
    return true;
  }
  addRoom() {
    const id =
      "room_" +
      Array.from(crypto.getRandomValues(new Uint8Array(8)), (n) =>
        n.toString(16).padStart(2, "0"),
      ).join("");
    this.edit(() => {
      this.index =
        this.config.rooms.push({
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
        }) - 1;
      this.tab = 1;
      this.plan = 0;
    });
  }
  temperature(title, n, set) {
    return field(title, n, set, { type: "number", min: 10, max: 25, step: 0.5, required: true });
  }
  conditions(item) {
    // Complex groups stay intact in the advanced editor. Never flatten a rule.
    const simple =
      Array.isArray(item.conditions) &&
      item.conditions.every(
        (c) =>
          c &&
          ["state", "numeric_state"].includes(c.condition) &&
          typeof c.entity_id === "string" &&
          Object.keys(c).every((k) =>
            ["condition", "entity_id", "attribute", "state", "above", "below"].includes(k),
          ) &&
          (c.condition === "state"
            ? typeof c.state === "string"
            : (typeof c.above === "number" && c.below === undefined) ||
              (typeof c.below === "number" && c.above === undefined)),
      );
    const switchEditor = (label, mode) =>
      button(label, () => {
        if (!this.valid()) return;
        this.editors.set(item, mode);
        this.render();
      });
    const json = switchEditor("Éditeur JSON", "json");
    const basic = simple ? switchEditor("Éditeur simple", "simple") : null;
    const native = switchEditor("Éditeur Home Assistant", "native");
    if (this.editors.get(item) === "native") {
      // Direct panel visits do not preload the automation editor's translations.
      this.ha.loadFragmentTranslation("config");
      const list = Array.isArray(item.conditions) ? item.conditions : [item.conditions];
      return el(
        "div",
        "conditions",
        note(
          "Utilisez des conditions d’état, de seuil, d’heure ou des groupes. Les autres types ne sont pas pris en charge.",
        ),
        this.selector("Conditions", { condition: {} }, list, (conditions) => {
          item.conditions = conditions || [];
          this.changed();
        }),
        row(basic, json),
      );
    }
    if (!simple || this.editors.get(item) === "json") {
      const error = alertBox("Une liste JSON de conditions est attendue.");
      error.hidden = true;
      const editor = this.code(JSON.stringify(item.conditions, null, 2), (value) => {
        try {
          const data = JSON.parse(value);
          if (!Array.isArray(data) || !data.length) throw Error();
          item.conditions = data;
          this.errors.delete(editor);
          error.hidden = true;
        } catch {
          this.errors.add(editor);
          error.hidden = false;
        }
        this.changed();
      });
      return el(
        "div",
        "conditions",
        el("h3", "", "Conditions Home Assistant · JSON"),
        editor,
        error,
        row(basic, native),
      );
    }
    const list = el("div", "conditions", el("h3", "", "Toutes les conditions suivantes"));
    item.conditions.forEach((c, i) => {
      const mode = c.condition === "state" ? "state" : c.above !== undefined ? "above" : "below";
      const remove =
        item.conditions.length > 1
          ? button("Retirer la condition", () => this.edit(() => item.conditions.splice(i, 1)))
          : null;
      const entity = this.selector(
        "Entité",
        {
          entity: {
            extra_options: [
              {
                id: "schedule.internal",
                primary: "Planning de la pièce",
                icon: "mdi:calendar-clock",
              },
            ],
          },
        },
        c.entity_id,
        (id) => {
          if (id === "schedule.internal" || c.entity_id === "schedule.internal") {
            return this.edit(() => {
              item.conditions[i] =
                id === "schedule.internal"
                  ? { condition: "state", entity_id: id, attribute: "target", state: "home" }
                  : { condition: "state", entity_id: id || "", state: "on" };
            });
          } else {
            c.entity_id = id || "";
            this.changed();
          }
        },
      );
      if (c.entity_id === "schedule.internal" && c.attribute === "target" && mode === "state") {
        const choices = Object.keys(this.config.rooms[this.index].profiles).map((id) => [
          id,
          profile(id),
        ]);
        if (!choices.some(([id]) => id === c.state)) choices.push([c.state, c.state]);
        list.append(
          el(
            "article",
            "",
            entity,
            this.pick("Profil du planning", c.state, choices, (id) => {
              c.state = id;
              this.changed();
            }),
            remove,
          ),
        );
        return;
      }
      const choice = this.pick(
        "Test",
        mode,
        [
          ["state", "Égal à"],
          ["above", "Supérieur à"],
          ["below", "Inférieur à"],
        ],
        (v) =>
          this.edit(() => {
            delete c[mode];
            c.condition = v === "state" ? "state" : "numeric_state";
            c[v] = v === "state" ? "on" : 0;
          }),
      );
      const value =
        mode === "state"
          ? field("État", c.state, (v) => (c.state = v))
          : field("Seuil", c[mode], (v) => (c[mode] = v), {
              type: "number",
              step: "any",
              required: true,
            });
      const attribute = field(
        "Attribut facultatif",
        c.attribute,
        (v) => {
          if (v) c.attribute = v;
          else delete c.attribute;
        },
        { placeholder: "target" },
      );
      list.append(el("article", "", row(entity, attribute), row(choice, value), remove));
    });
    list.append(
      row(
        button("Ajouter une condition", () =>
          this.edit(() => item.conditions.push(...newCondition())),
        ),
        native,
        json,
      ),
    );
    return list;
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
  ruleEditor(r, rule, i) {
    const move = (delta) => this.edit(() => r.rules.splice(i + delta, 0, r.rules.splice(i, 1)[0]));
    const setTarget = (v) => {
      if (typeof v === "number") {
        rule.temperature = v;
        delete rule.profil;
      } else rule.profil = v;
    };
    return el(
      "article",
      "",
      field("Nom de la règle", rule.nom, (v) => (rule.nom = v), { required: true }),
      this.conditions(rule),
      this.target(r, rule.profil || rule.temperature, setTarget),
      this.selector("Utiliser comme minimum", { boolean: {} }, !!rule.minimum, (v) => {
        rule.minimum = v;
        this.changed();
      }),
      row(
        i ? button("Monter", () => move(-1)) : null,
        i + 1 < r.rules.length ? button("Descendre", () => move(1)) : null,
        button("Supprimer", () => this.edit(() => r.rules.splice(i, 1)), "danger"),
      ),
    );
  }
  roomEditor(r) {
    const profiles = Object.entries(r.profiles).map(([id, t]) =>
      row(
        this.temperature(profile(id) + " (°C)", t, (v) => (r.profiles[id] = v)),
        !labels.has(id) || id === "vacances"
          ? button("Retirer", () => {
              if (
                r.rules.some((rule) => rule.profil === id) ||
                r.plans.some((p) => p.week.flat().some((slot) => slot.target === id))
              ) {
                this.message("Ce profil est encore utilisé par une règle ou un planning.");
                return;
              }
              this.edit(() => delete r.profiles[id]);
            })
          : null,
      ),
    );
    const controls = card(
      "Pilotage",
      this.form(
        [
          { name: "name", label: "Nom de la pièce", required: true, selector: { text: {} } },
          entityField("climate", "Thermostat", "climate"),
          { name: "simulation", label: "Simulation · aucune commande", selector: { boolean: {} } },
        ],
        { name: r.name, climate: r.climate, simulation: r.simulation },
        ({ name, climate, simulation }, form) => {
          r.name = name || "";
          r.simulation = simulation;
          if ((climate || "") !== r.climate) {
            r.climate = climate || "";
            r.simulation = true;
            form.data = { ...form.data, simulation: true };
          }
        },
      ),
      alertBox(
        "Avant de désactiver la simulation, arrêtez l’ancien pilotage de cette pièce.",
        "info",
      ),
      this.form(
        [entityField("contacts", "Contacts d’ouverture", "binary_sensor", true)],
        { contacts: r.contacts },
        ({ contacts }) => {
          r.contacts = contacts || [];
        },
      ),
      field("Délai (min)", r.delay, (v) => (r.delay = v), {
        type: "number",
        min: 0,
        max: 60,
        step: 1,
        required: true,
      }),
    );
    const settings = card(
      "Profils",
      ...profiles,
      r.profiles.vacances === undefined
        ? button("Activer Vacances", () => this.edit(() => (r.profiles.vacances = 16)))
        : field("Anticipation du retour (h)", r.advance, (v) => (r.advance = v), {
            type: "number",
            step: 0.5,
            min: 0,
            max: 24,
            required: true,
          }),
      button("Créer un profil", () => {
        const input = field("Nom du profil", "", () => {}, { required: true });
        this.dialog(
          "Créer un profil",
          "",
          "Créer",
          () => {
            const key = input.value.trim();
            if (!key || key in r.profiles || labels.has(key) || key === "prototype") {
              this.message("Nom manquant, déjà utilisé ou réservé.");
              return;
            }
            this.edit(() => (r.profiles[key] = 20));
          },
          input,
        );
      }),
    );
    this.main.append(
      grid(controls, settings),
      card(
        "Règles par ordre de priorité",
        note(
          "La première règle applicable l’emporte. Pour vérifier le profil du créneau en cours, choisissez « Planning de la pièce » dans la liste des entités.",
        ),
        ...r.rules.map((rule, i) => this.ruleEditor(r, rule, i)),
        button("Ajouter une règle", () =>
          this.edit(() =>
            r.rules.push({
              nom: "Nouvelle règle",
              conditions: newCondition(),
              profil: "home",
              minimum: false,
            }),
          ),
        ),
      ),
      row(
        button("Ouvrir le planning", () => this.navigate(2, this.index), "primary"),
        button(
          "Supprimer la pièce",
          () => {
            this.dialog(
              "Retirer " + r.name + " et ses plannings ?",
              "Le thermostat conservera son réglage.",
              "Supprimer",
              () =>
                this.edit(() => {
                  this.config.rooms.splice(this.index, 1);
                  this.plan = 0;
                }),
            );
          },
          "danger",
        ),
      ),
    );
  }
  planning(r) {
    this.plan = Math.min(this.plan, r.plans.length - 1);
    const p = r.plans[this.plan];
    const slots = p.week[this.day];
    const preview = p.week.map((day, i) => {
      const track = el("div", "track");
      for (const s of day) {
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
                  conditions: newCondition(),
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
