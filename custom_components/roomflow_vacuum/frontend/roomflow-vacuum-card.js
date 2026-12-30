/* RoomFlow Vacuum dashboard card: room states with "clean now" and "not needed today" per room.
 *
 * type: custom:roomflow-vacuum-card
 * title: Saugroboter          (optional)
 * robot: robot_1              (optional, only rooms of this robot)
 * floor: og1                  (optional, only rooms on this floor)
 * hide_not_due: true          (optional, hide rooms that are not due today)
 * show_robots: true           (optional, robot status line with "clean due rooms" button)
 */

const CARD_POLL_MS = 10000;

const CARD_TEXTS = {
  de: {
    title: "Saugroboter", cleanNow: "Jetzt reinigen", skip: "Heute nicht nötig", unskip: "Doch reinigen", cleanDue: "Fällige jetzt",
    last: "zuletzt", never: "noch nie", today: "heute", yesterday: "gestern", daysAgo: "vor {n} Tagen", notLoaded: "RoomFlow Vacuum ist nicht geladen.",
    empty: "Keine Räume.", done: "Alles erledigt für heute",
    room: { cleaning: "Wird gereinigt", done: "Erledigt", skipped: "Heute nicht nötig", not_due: "Nicht fällig", quiet: "Ruhezeit", occupied: "Besetzt", unreachable: "Nicht erreichbar", due: "Fällig" },
    robot: { off: "Aus", outside_window: "Ausserhalb Zeitfenster", waiting: "Wartet", cleaning: "Reinigt", quiet: "Ruhezeit", problem: "Problem", done: "Alles erledigt", busy: "Beschäftigt", unavailable: "Nicht verfügbar" },
  },
  en: {
    title: "Vacuum", cleanNow: "Clean now", skip: "Not needed today", unskip: "Clean after all", cleanDue: "Clean due now",
    last: "last", never: "never", today: "today", yesterday: "yesterday", daysAgo: "{n} days ago", notLoaded: "RoomFlow Vacuum is not loaded.",
    empty: "No rooms.", done: "All done for today",
    room: { cleaning: "Cleaning", done: "Done", skipped: "Not needed today", not_due: "Not due", quiet: "Quiet time", occupied: "Occupied", unreachable: "Unreachable", due: "Due" },
    robot: { off: "Off", outside_window: "Outside window", waiting: "Waiting", cleaning: "Cleaning", quiet: "Quiet time", problem: "Problem", done: "All done", busy: "Busy", unavailable: "Unavailable" },
  },
};

const STATE_COLORS = {
  cleaning: "var(--primary-color)",
  done: "var(--success-color, #43a047)",
  skipped: "var(--disabled-text-color, #9e9e9e)",
  not_due: "var(--disabled-text-color, #9e9e9e)",
  quiet: "#7e57c2",
  occupied: "var(--warning-color, #ff9800)",
  unreachable: "var(--error-color, #db4437)",
  due: "var(--info-color, #039be5)",
};

const CARD_STYLES = `
  ha-card { padding: 12px 16px 8px; }
  .title { display: flex; align-items: center; gap: 8px; font-size: 18px; font-weight: 500; margin-bottom: 6px; }
  .robot { display: flex; align-items: center; gap: 8px; padding: 6px 0; border-bottom: 1px solid var(--divider-color); flex-wrap: wrap; }
  .robot .name { flex: 1; min-width: 0; font-weight: 500; }
  .chip { font-size: 12px; padding: 2px 10px; border-radius: 12px; background: var(--secondary-background-color); white-space: nowrap; }
  .chip.problem { background: color-mix(in srgb, var(--error-color, #db4437) 25%, transparent); }
  .room { display: flex; align-items: center; gap: 10px; padding: 8px 0; border-bottom: 1px solid var(--divider-color); }
  .room:last-child { border-bottom: 0; }
  .room.faded { opacity: .55; }
  .dot { width: 10px; height: 10px; border-radius: 50%; flex: none; }
  .info { flex: 1; min-width: 0; }
  .info .name { font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .info .sub { font-size: 12.5px; color: var(--secondary-text-color); }
  button { background: none; border: 0; color: var(--primary-text-color); cursor: pointer; padding: 6px; border-radius: 50%; display: grid; place-items: center; }
  button:hover { background: var(--secondary-background-color); }
  button.on { color: var(--primary-color); }
  button.text { border-radius: 8px; border: 1px solid var(--divider-color); padding: 4px 10px; font: inherit; font-size: 13px; }
  .empty { color: var(--secondary-text-color); padding: 12px 0; }
  .progress { height: 4px; border-radius: 2px; background: var(--divider-color); overflow: hidden; margin-top: 4px; }
  .progress span { display: block; height: 100%; background: var(--primary-color); }
`;

class RoomFlowVacuumCard extends HTMLElement {
  constructor() {
    super();
    this._root = this.attachShadow({ mode: "open" });
    this._config = {};
    this._hass = null;
    this._status = null;
    this._error = "";
    this._timer = null;
    this._busy = false;
  }

  static getStubConfig() {
    return {};
  }

  setConfig(config) {
    this._config = config || {};
    this._render();
  }

  set hass(value) {
    const first = !this._hass;
    this._hass = value;
    if (first) this._refresh();
  }

  connectedCallback() {
    this._timer = setInterval(() => this._refresh(), CARD_POLL_MS);
    if (this._hass) this._refresh();
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  getCardSize() {
    const rooms = this._status ? Object.keys(this._status.rooms || {}).length : 3;
    return 1 + Math.ceil(rooms / 2);
  }

  _t(key, params = {}) {
    const lang = ((this._hass && this._hass.language) || "en").split("-")[0];
    const table = CARD_TEXTS[lang] || CARD_TEXTS.en;
    const value = key.split(".").reduce((obj, part) => (obj ? obj[part] : undefined), table);
    if (typeof value !== "string") return key;
    return value.replace(/\{(\w+)\}/g, (_m, name) => String(params[name] ?? ""));
  }

  async _refresh() {
    if (!this._hass || this._busy) return;
    this._busy = true;
    try {
      this._status = await this._hass.callWS({ type: "roomflow_vacuum/status" });
      this._error = "";
    } catch (_err) {
      this._error = this._t("notLoaded");
    } finally {
      this._busy = false;
    }
    this._render();
  }

  async _action(action, params) {
    try {
      await this._hass.callWS({ type: "roomflow_vacuum/action", action, ...params });
    } catch (err) {
      this._error = err.message || String(err);
    }
    await this._refresh();
  }

  _ago(iso) {
    if (!iso) return this._t("never");
    const date = new Date(iso);
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const day = new Date(date);
    day.setHours(0, 0, 0, 0);
    const diff = Math.round((today - day) / 86400000);
    const time = date.toLocaleTimeString(this._hass.language, { hour: "2-digit", minute: "2-digit" });
    if (diff === 0) return `${this._t("today")} ${time}`;
    if (diff === 1) return `${this._t("yesterday")} ${time}`;
    return this._t("daysAgo", { n: diff });
  }

  _subline(room) {
    const parts = [this._t(`room.${room.state}`)];
    if (room.state === "cleaning" && typeof room.progress === "number") parts.push(`${room.progress} %`);
    else parts.push(`${this._t("last")} ${this._ago(room.last_cleaned)}`);
    if (room.expected_minutes && room.state !== "done") parts.push(`≈ ${Math.round(room.expected_minutes)} min`);
    return parts.join(" · ");
  }

  _el(tag, props = {}, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
      else if (key === "class") el.className = value;
      else if (key === "style") el.setAttribute("style", value);
      else el.setAttribute(key, value === true ? "" : value);
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      el.append(child.nodeType ? child : document.createTextNode(String(child)));
    }
    return el;
  }

  _icon(icon) {
    return this._el("ha-icon", { icon });
  }

  _render() {
    const cfg = this._config;
    const card = this._el("ha-card");
    card.append(this._el("div", { class: "title" }, this._el("span", {}, cfg.title || this._t("title"))));

    if (this._error && !this._status) {
      card.append(this._el("div", { class: "empty" }, this._error));
      this._root.replaceChildren(this._el("style", {}, CARD_STYLES), card);
      return;
    }
    const status = this._status || { rooms: {}, robots: {} };

    if (cfg.show_robots !== false) {
      for (const [robotId, robot] of Object.entries(status.robots || {})) {
        if (cfg.robot && cfg.robot !== robotId) continue;
        card.append(
          this._el(
            "div",
            { class: "robot" },
            this._icon("mdi:robot-vacuum"),
            this._el("span", { class: "name" }, robot.name),
            this._el("span", { class: `chip ${robot.problem ? "problem" : ""}` }, this._t(`robot.${robot.state}`)),
            (robot.due_rooms || []).length && robot.state !== "cleaning"
              ? this._el("button", { class: "text", onclick: () => this._action("clean_due", { robot_id: robotId }) }, this._t("cleanDue"))
              : null,
          ),
        );
      }
    }

    const rooms = Object.entries(status.rooms || {})
      .filter(([, room]) => (!cfg.robot || room.robot_id === cfg.robot) && (!cfg.floor || room.floor_id === cfg.floor))
      .filter(([, room]) => !cfg.hide_not_due || room.state !== "not_due")
      .sort((a, b) => a[1].order - b[1].order || a[1].name.localeCompare(b[1].name));

    if (!rooms.length) card.append(this._el("div", { class: "empty" }, this._t("empty")));
    for (const [areaId, room] of rooms) {
      const faded = ["done", "skipped", "not_due"].includes(room.state);
      card.append(
        this._el(
          "div",
          { class: `room ${faded ? "faded" : ""}` },
          this._el("span", { class: "dot", style: `background:${STATE_COLORS[room.state] || "var(--divider-color)"}` }),
          this._el(
            "div",
            { class: "info" },
            this._el("div", { class: "name" }, room.name),
            this._el("div", { class: "sub" }, this._subline(room)),
            room.state === "cleaning" && typeof room.progress === "number"
              ? this._el("div", { class: "progress" }, this._el("span", { style: `width:${room.progress}%` }))
              : null,
          ),
          this._el(
            "button",
            {
              title: room.skipped ? this._t("unskip") : this._t("skip"),
              class: room.skipped ? "on" : "",
              onclick: () => this._action(room.skipped ? "unskip" : "skip", { area_ids: [areaId] }),
            },
            this._icon(room.skipped ? "mdi:calendar-refresh" : "mdi:calendar-remove-outline"),
          ),
          this._el(
            "button",
            { title: this._t("cleanNow"), onclick: () => this._action("clean", { area_ids: [areaId] }) },
            this._icon("mdi:play-circle-outline"),
          ),
        ),
      );
    }
    this._root.replaceChildren(this._el("style", {}, CARD_STYLES), card);
  }
}

if (!customElements.get("roomflow-vacuum-card")) {
  customElements.define("roomflow-vacuum-card", RoomFlowVacuumCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "roomflow-vacuum-card",
    name: "RoomFlow Vacuum",
    description: "Room states of the vacuum robots with clean now and not needed today.",
  });
}
