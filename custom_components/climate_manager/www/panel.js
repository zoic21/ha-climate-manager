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
const card = (title, ...items) => el("section", "card", el("h2", "", title), ...items);
function button(label, fn, cls = "") {
  const btn = el("button", cls, label);
  btn.type = "button";
  btn.onclick = fn;
  return btn;
}
function field(name, value, set, options = {}) {
  const input = el("input");
  Object.assign(input, { type: "text", value: value ?? "" }, options);
  input.oninput = () => set(input.type === "number" ? input.valueAsNumber : input.value);
  return el("label", "", name, input);
}
function pick(name, value, pairs, set) {
  const input = el("select");
  for (const [key, label] of pairs) input.add(new Option(label, key, false, value === key));
  input.onchange = () => set(input.value);
  return el("label", "", name, input);
}
function toggle(label, value, set) {
  const input = el("input");
  input.type = "checkbox";
  input.checked = value;
  input.onchange = () => set(input.checked);
  if (days.includes(label)) input.dataset.copy = "";
  return el("label", "toggle", input, label);
}
const style = `
:host{display:block;color:var(--primary-text-color,#202b32);background:var(--primary-background-color,#f3f6f7);height:100%;overflow:auto;--accent:var(--primary-color,#147c85);font:15px/1.45 var(--paper-font-body1_-_font-family,system-ui)}
*{box-sizing:border-box;min-width:0} header{background:var(--app-header-background-color,#135560);color:var(--app-header-text-color,white);padding:10px 16px;display:flex;align-items:center;gap:14px;min-height:56px;font-size:19px}
main{width:min(1080px,100%);margin:auto;padding:16px 16px 96px}nav{display:flex;gap:6px;overflow-x:auto;padding-bottom:10px}
h1,h2,h3,p{margin:0}h1{font-size:23px;margin:12px 0}h2{font-size:18px}h3{font-size:15px}
.row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}.row>label{flex:1 1 124px}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(300px,100%),1fr));gap:14px}
.card,article{display:flex;flex-direction:column;gap:14px;padding:18px;border:1px solid var(--divider-color,#dce3e6);border-radius:18px;background:var(--card-background-color,white);overflow-wrap:anywhere}
article{border-radius:12px;padding:12px;gap:10px}form>.card,form>.row,form>.grid{margin-bottom:14px}
label,.muted,small{font-size:13px;color:var(--secondary-text-color,#5d6e76)}label{display:flex;flex-direction:column;gap:5px}.toggle{flex-direction:row;align-items:center;color:inherit;gap:8px}
input,select,textarea,button{font:inherit;font-size:14px;border:1px solid var(--divider-color,#cdd6d9);background:var(--card-background-color,#fff);color:var(--primary-text-color,#20343c);border-radius:10px;padding:10px;max-width:100%;min-height:41px}
input[type=checkbox]{width:19px;min-height:19px;accent-color:var(--accent)}
textarea{font:13px/1.5 monospace;width:100%;resize:vertical}button{cursor:pointer;font-weight:550;padding:9px 14px}button:hover{border-color:var(--accent)}button:disabled{opacity:.55;cursor:default}
.primary,.active{background:var(--accent);border-color:transparent;color:var(--text-primary-color,#fff)}nav button{white-space:nowrap;flex-shrink:0;border-radius:22px}
.danger,.error{color:var(--error-color,#b63d36)}.error{padding:10px 0;overflow-wrap:anywhere}
.pill{background:color-mix(in srgb,var(--accent) 12%,transparent);padding:4px 10px;border-radius:20px;font-size:13px}
.reading{font-weight:550;font-size:29px;font-variant-numeric:tabular-nums}.spacer{flex:1}
footer{position:sticky;bottom:0;padding:12px;background:var(--card-background-color,#fff);box-shadow:0 -4px 20px #0001;z-index:3}
.track{display:flex;overflow:hidden;border-radius:6px;height:20px;background:#53aa9238;flex:1;position:relative}.track span{position:absolute;height:100%;border-right:1px solid #fff6}
.day{display:grid;grid-template-columns:85px 1fr;gap:10px;align-items:center}.day button{padding:6px;font-size:13px;min-height:34px}
.conditions{display:grid;gap:10px}.error:empty{display:none}
@media(max-width:550px){nav{flex-wrap:wrap}nav button{flex:1;font-size:13px;padding:7px 10px;min-height:36px}main{padding:12px 10px 78px}.card{padding:14px}.row{gap:8px}header{font-size:18px}button{padding:9px 11px}footer{padding:8px}}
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
    this.advanced = new WeakSet();
    this.dirty = false;
  }
  set hass(value) {
    this.ha = value;
    if (this.isConnected && !this.session) this.connect();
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
    if (this.errors.size || !this.main.reportValidity()) return;
    fn();
    this.changed();
    this.render();
  }
  async request(fn) {
    if (this.busy) return;
    this.busy = true;
    this.main.inert = true;
    this.footer.inert = true;
    try {
      await fn();
      this.render();
    } catch (e) {
      this.message(e.message || "Échec de la demande.");
    } finally {
      this.busy = false;
      this.main.inert = false;
      this.footer.inert = false;
    }
  }
  reload() {
    if (!this.dirty || confirm("Abandonner les modifications en cours ?"))
      this.request(async () => this.load(await this.call("get")));
  }
  commit() {
    if (this.errors.size || !this.main.reportValidity()) return;
    if (
      this.config.rooms.some((r) => !r.simulation) &&
      !confirm(
        "Les pièces hors simulation pourront être pilotées immédiatement. Avez-vous arrêté leurs anciens automatismes ?",
      )
    )
      return;
    this.request(async () => {
      this.load(await this.call("save", { revision: this.revision, config: this.config }));
      this.yaml = "";
      this.tab = 0;
      this.scrollTop = 0;
    });
  }
  navigate(tab, index = this.index) {
    if (this.errors.size || !this.main.reportValidity()) return;
    if (index !== this.index) this.plan = 0;
    this.scrollTop = 0;
    this.tab = tab;
    this.index = index;
    this.render();
  }
  render() {
    const rooms = this.config.rooms;
    this.index = Math.min(this.index, Math.max(0, rooms.length - 1));
    const room = rooms[this.index];
    const menu = el("ha-menu-button");
    menu.hass = this.ha;
    menu.narrow = this.narrow;
    const nav = el(
      "nav",
      "",
      ...tabs.map((name, i) => button(name, () => this.navigate(i), i === this.tab ? "active" : "")),
    );
    this.notice = el("div", "error");
    this.notice.role = "alert";
    this.main = el("form", "", nav, this.notice);
    this.main.oninput = (e) => {
      if (!e.target.matches("select, [data-copy]")) this.changed();
    };
    this.main.addEventListener("focusin", (event) => {
      if (
        event.target.getAttribute("list") !== "cm-entities" ||
        this.main.querySelector("#cm-entities")
      )
        return;
      const list = el("datalist");
      list.id = "cm-entities";
      for (const id of ["schedule.internal", ...Object.keys(this.ha.states).sort()])
        list.append(new Option(this.ha.states[id]?.attributes.friendly_name || "", id));
      this.main.append(list);
    });
    this.main.onsubmit = (e) => e.preventDefault();
    this.save = button("Enregistrer", () => this.commit(), "primary");
    this.save.disabled = this.errors.size > 0;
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
    this.footer.hidden = !this.dirty;
    const lastScroll = this.scrollTop;
    this.shadowRoot.replaceChildren(
      el("style", "", style),
      el(
        "header",
        "",
        menu,
        "Climate Manager",
        el("div", "spacer"),
        button("Recharger", () => this.reload()),
      ),
      el("main", "", this.main),
      this.footer,
    );
    if (lastScroll) queueMicrotask(() => (this.scrollTop = lastScroll));
    nav.scrollLeft = Math.max(0, nav.children[this.tab].offsetLeft - nav.offsetLeft - 20);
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
        pick(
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
              el("span", "pill", (s.simulation ?? r.simulation) ? "Simulation" : "Pilotage actif"),
              el("span", "pill", s.manual ? "Manuel" : "Auto"),
              s.pending ? "◷ En attente" : null,
            ),
            row(el("span", "reading", temp(s.target)), note("Consigne relevée · " + temp(s.actual))),
            row(
              [s.profile ? profile(s.profile) : null, s.rule || sources[s.source] || "À enregistrer"]
                .filter(Boolean)
                .join(" · "),
            ),
            s.error ? el("div", "error", s.error) : null,
            this.tab === 3
              ? note(
                  r.climate + " · Température mesurée " + temp(state?.attributes.current_temperature),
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

  entity(title, domains, value, set) {
    const choices = Object.keys(this.ha.states).filter((k) => domains.includes(k.split(".")[0]));
    if (value && !choices.includes(value)) choices.push(value);
    return pick(
      title,
      value,
      [
        ["", "Choisir…"],
        ...choices
          .sort()
          .map((key) => [key, (this.ha.states[key]?.attributes.friendly_name || key) + " · " + key]),
      ],
      (v) => {
        set(v);
        this.changed();
      },
    );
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
    if (!simple || this.advanced.has(item)) return this.jsonConditions(item, simple);
    const list = el("div", "conditions", el("h3", "", "Toutes les conditions suivantes"));
    item.conditions.forEach((c, i) => {
      const mode = c.condition === "state" ? "state" : c.above !== undefined ? "above" : "below";
      const choice = pick(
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
      const entity = field("Entité", c.entity_id, (v) => (c.entity_id = v), {
        placeholder: "sensor.humidite",
      });
      entity.querySelector("input").setAttribute("list", "cm-entities");
      const attribute = field(
        "Attribut facultatif",
        c.attribute,
        (v) => {
          if (v) c.attribute = v;
          else delete c.attribute;
        },
        { placeholder: "target" },
      );
      list.append(
        el(
          "article",
          "",
          row(entity, attribute),
          row(choice, value),
          item.conditions.length > 1
            ? button("Retirer la condition", () => this.edit(() => item.conditions.splice(i, 1)))
            : null,
        ),
      );
    });
    list.append(
      row(
        button("Ajouter une condition", () => this.edit(() => item.conditions.push(...newCondition()))),
        button("Éditeur JSON", () => {
          if (this.main.reportValidity()) {
            this.advanced.add(item);
            this.render();
          }
        }),
      ),
    );
    return list;
  }
  jsonConditions(item, simple) {
    const area = el("textarea");
    area.rows = 7;
    area.spellcheck = false;
    area.value = JSON.stringify(item.conditions, null, 2);
    area.oninput = () => {
      try {
        const data = JSON.parse(area.value);
        if (!Array.isArray(data) || !data.length) throw Error();
        item.conditions = data;
        this.errors.delete(area);
        area.setCustomValidity("");
      } catch {
        this.errors.add(area);
        area.setCustomValidity("Une liste JSON de conditions est attendue.");
      }
      this.changed();
    };
    return el(
      "div",
      "conditions",
      el("label", "", "Conditions Home Assistant · JSON", area),
      simple
        ? button("Éditeur simple", () => {
            if (this.main.reportValidity()) {
              this.advanced.delete(item);
              this.render();
            }
          })
        : null,
    );
  }
  target(room, value, set) {
    const fixed = typeof value === "number";
    const choices = Object.entries(room.profiles).map(([id, t]) => [id, profile(id) + " · " + temp(t)]);
    if (!fixed && !Object.hasOwn(room.profiles, value))
      choices.push([value, "Profil absent · " + value]);
    return row(
      pick("Cible", fixed ? "fixed" : value, [...choices, ["fixed", "Température fixe"]], (v) =>
        this.edit(() => set(v === "fixed" ? 19 : v)),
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
      toggle("Utiliser comme minimum", !!rule.minimum, (v) => (rule.minimum = v)),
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
          ? button("Retirer", () =>
              this.edit(() => {
                if (
                  r.rules.some((rule) => rule.profil === id) ||
                  r.plans.some((p) => p.week.flat().some((slot) => slot.target === id))
                ) {
                  alert("Ce profil est encore utilisé par une règle ou un planning.");
                  return;
                }
                delete r.profiles[id];
              }),
            )
          : null,
      ),
    );
    const controls = card(
      "Pilotage",
      field("Nom de la pièce", r.name, (v) => (r.name = v), { required: true, maxLength: 100 }),
      this.entity("Thermostat", ["climate"], r.climate, (v) => {
        r.climate = v;
        r.simulation = true;
        this.render();
      }),
      toggle("Simulation · aucune commande", r.simulation, (v) => (r.simulation = v)),
      note("Avant de désactiver la simulation, arrêtez l’ancien pilotage de cette pièce."),
      ...r.contacts.map((c, i) =>
        row(
          this.entity("Contact d’ouverture", ["binary_sensor"], c, (v) => (r.contacts[i] = v)),
          button("Retirer", () => this.edit(() => r.contacts.splice(i, 1))),
        ),
      ),
      row(
        button("Ajouter un contact", () => this.edit(() => r.contacts.push(""))),
        field("Délai (min)", r.delay, (v) => (r.delay = v), {
          type: "number",
          min: 0,
          max: 60,
          required: true,
        }),
      ),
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
        const key = prompt("Nom du profil")?.trim();
        if (!key) return;
        if (key in r.profiles || labels.has(key) || key === "prototype") {
          this.message("Nom déjà utilisé ou réservé.");
          return;
        }
        this.edit(() => (r.profiles[key] = 20));
      }),
    );
    this.main.append(
      grid(controls, settings),
      card(
        "Règles par ordre de priorité",
        note(
          "La première règle applicable l’emporte. Pour tester la plage active, utilisez schedule.internal avec l’attribut target.",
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
            if (
              confirm("Retirer " + r.name + " et ses plannings ? Le thermostat conservera son réglage.")
            )
              this.edit(() => {
                this.config.rooms.splice(this.index, 1);
                this.plan = 0;
              });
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
          () => {
            this.day = i;
            this.navigate(2);
          },
          this.day === i ? "active" : "",
        ),
        track,
      );
    });
    this.main.append(
      card(
        "Semaine type",
        row(
          pick(
            "Planning",
            p.name,
            r.plans.map((t) => [t.name, t.name]),
            (v) => {
              this.plan = r.plans.findIndex((k) => k.name === v);
              this.navigate(2);
            },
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
        ...preview,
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
    const time = (label, slot, k) =>
      field(
        label,
        clock(slot[k]),
        (v) => {
          if (/^([01]\d|2[0-3]):[0-5]\d$/.test(v) || v === "24:00")
            slot[k] = Number(v.slice(0, 2)) * 60 + Number(v.slice(-2));
        },
        {
          required: true,
          pattern: "([01][0-9]|2[0-3]):[0-5][0-9]|24:00",
          placeholder: "HH:MM",
          title: "HH:MM (ex. 07:30)",
        },
      );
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
    const copies = new Set();
    const others = this.config.rooms.filter((o) => o !== r);
    let source = others[0];
    this.main.append(
      card(
        days[this.day],
        ...slots.map((s, i) =>
          el(
            "article",
            "",
            row(time("Début", s, "start"), time("Fin", s, "end")),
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
        row(
          ...days.map((d, i) =>
            i === this.day ? null : toggle(d, false, (on) => (on ? copies.add(i) : copies.delete(i))),
          ),
        ),
        button("Copier la journée", () => {
          if (copies.size && confirm("Remplacer les jours sélectionnés ?"))
            this.edit(() => {
              for (const i of copies) p.week[i] = structuredClone(slots);
            });
        }),
      ),
      ...(source
        ? [
            card(
              "Copier une semaine depuis une autre pièce",
              pick(
                "Pièce source",
                source.id,
                others.map((o) => [o.id, o.name]),
                (v) => (source = others.find((o) => o.id === v)),
              ),
              button("Reprendre sa semaine standard", () => {
                if (confirm("Remplacer cette semaine par celle de " + source.name + " ?"))
                  this.edit(() => (p.week = structuredClone(source.plans[0].week)));
              }),
            ),
          ]
        : []),
    );
  }
  configuration() {
    const c = this.config;
    const input = el("textarea");
    input.rows = 9;
    input.placeholder = "use_blueprint: …";
    input.value = this.yaml;
    input.oninput = (e) => {
      e.stopPropagation();
      this.yaml = input.value;
      this.preview = null;
      this.main.querySelector("[data-preview]")?.remove();
    };
    this.main.append(
      card(
        "Maison",
        this.entity(
          "Mode de la maison",
          ["input_select", "select", "sensor"],
          c.mode_entity,
          (v) => (c.mode_entity = v),
        ),
        this.entity(
          "Date et heure de retour",
          ["input_datetime"],
          c.return_entity,
          (v) => (c.return_entity = v),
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
          ...this.preview.warnings.map((w) => el("div", "error", w)),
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
