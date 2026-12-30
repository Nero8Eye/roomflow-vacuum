/* RoomFlow Vacuum editor panel: overview, rooms, robots, quiet times and notifications. */

const query = new URL(import.meta.url).search;
const [dom, i18n, styles] = await Promise.all(
  ["dom.js", "i18n.js", "styles.js"].map((name) => import(`./${name}${query}`)),
);

const { h } = dom;
const { translator } = i18n;

const POLL_MS = 4000;
const ALL_DAYS = [0, 1, 2, 3, 4, 5, 6];
const PRESENCE_CLASSES = ["motion", "occupancy", "presence"];
const TABS = ["overview", "rooms", "robots", "quiet", "notify"];
const TAB_KEYS = { overview: "tabOverview", rooms: "tabRooms", robots: "tabRobots", quiet: "tabQuiet", notify: "tabNotify" };
const SOURCE_KEYS = { planner: "sourcePlanner", manual: "sourceManual", external: "sourceExternal", marked: "sourceMarked" };

// Unsaved edits survive a navigation inside Home Assistant (the element is destroyed then).
let pendingDraft = null;

const clone = (value) => JSON.parse(JSON.stringify(value));

function defaultRoom() {
  return {
    enabled: false, robot_id: "", robot_room: "", interval_days: 1, weekdays: [...ALL_DAYS], mode: "",
    order: 0, presence: null, empty_minutes: null, note: "", duration_minutes: null, done_percent: 80,
  };
}

function uniqueId(prefix, taken) {
  let i = 1;
  while (taken.includes(`${prefix}_${i}`)) i += 1;
  return `${prefix}_${i}`;
}

class RoomFlowVacuumPanel extends HTMLElement {
  constructor() {
    super();
    this._root = this.attachShadow({ mode: "open" });
    this._hass = null;
    this._narrow = false;
    this._cfg = null;
    this._baseline = "";
    this._disc = null;
    this._status = { rooms: {}, robots: {}, quiet: [] };
    this._tab = "overview";
    this._open = new Set();
    this._ready = false;
    this._loading = false;
    this._timer = null;
    this._toastTimer = null;
    this._t = translator("en");
    this._beforeUnload = (e) => {
      if (this._dirty()) {
        e.preventDefault();
        e.returnValue = "";
      }
    };
  }

  // ----- Home Assistant element interface -----

  set hass(value) {
    this._hass = value;
    this._t = translator(value.language);
    if (this._menu) this._menu.hass = value;
    if (this.isConnected && !this._ready && !this._loading) this._load();
  }

  get hass() {
    return this._hass;
  }

  set narrow(value) {
    this._narrow = !!value;
    this.toggleAttribute("narrow", this._narrow);
    if (this._menu) this._menu.narrow = this._narrow;
  }

  set panel(_value) {}

  set route(_value) {}

  connectedCallback() {
    window.addEventListener("beforeunload", this._beforeUnload);
    this._timer = setInterval(() => this._poll(), POLL_MS);
    if (this._hass && !this._ready && !this._loading) this._load();
  }

  disconnectedCallback() {
    window.removeEventListener("beforeunload", this._beforeUnload);
    clearInterval(this._timer);
    clearTimeout(this._toastTimer);
    if (this._ready && this._dirty()) pendingDraft = { cfg: clone(this._cfg), baseline: this._baseline };
    this._ready = false;
    this._root.replaceChildren();
  }

  // ----- data -----

  async _load() {
    this._loading = true;
    try {
      const data = await this._hass.callWS({ type: "roomflow_vacuum/get_state" });
      this._disc = data.discovery;
      this._status = data.status;
      if (pendingDraft) {
        this._cfg = pendingDraft.cfg;
        this._baseline = pendingDraft.baseline;
        pendingDraft = null;
      } else {
        this._cfg = data.config;
        this._baseline = JSON.stringify(data.config);
      }
      if (!this._cfg.robots.length) this._tab = "robots";
      this._ready = true;
      this._renderAll();
    } catch (err) {
      this._root.replaceChildren(h("style", {}, styles.STYLES), h("div", { class: "content" }, h("p", {}, `${this._t("loadFailed")}: ${err.message || err}`)));
    } finally {
      this._loading = false;
    }
  }

  async _poll() {
    if (!this._ready || !this._hass) return;
    try {
      this._status = await this._hass.callWS({ type: "roomflow_vacuum/status" });
      if (this._tab === "overview") this._renderContent();
    } catch (_err) {
      // A failed poll is retried with the next interval.
    }
  }

  _dirty() {
    return this._cfg !== null && JSON.stringify(this._cfg) !== this._baseline;
  }

  async _save() {
    try {
      const result = await this._hass.callWS({ type: "roomflow_vacuum/save_config", config: this._cfg });
      this._cfg = result.config;
      this._baseline = JSON.stringify(result.config);
      this._toast(this._t("saved"));
      this._status = await this._hass.callWS({ type: "roomflow_vacuum/status" });
      this._renderAll();
    } catch (err) {
      this._toast(err.message || String(err), true);
    }
  }

  _discard() {
    this._cfg = JSON.parse(this._baseline);
    this._renderAll();
  }

  /** Apply a change; settings that act like switches are stored right away when nothing else is pending. */
  _change(mutate, { rerender = true, immediate = false } = {}) {
    const wasDirty = this._dirty();
    mutate(this._cfg);
    if (immediate && !wasDirty) {
      this._save();
      return;
    }
    this._renderBar();
    if (rerender) this._renderContent();
  }

  async _action(action, params = {}) {
    try {
      const result = await this._hass.callWS({ type: "roomflow_vacuum/action", action, ...params });
      if (result && Array.isArray(result.not_started) && result.not_started.length) {
        this._toast(this._t("notStarted", { rooms: result.not_started.map((a) => this._areaName(a)).join(", ") }), true);
      } else if (action === "clean" || action === "clean_due" || action === "calibrate") {
        const rooms = action === "clean_due" ? (this._status.robots[params.robot_id] || {}).due_rooms || [] : params.area_ids;
        this._toast(this._t("started", { rooms: rooms.map((a) => this._areaName(a)).join(", ") }));
      }
      this._status = await this._hass.callWS({ type: "roomflow_vacuum/status" });
      this._renderContent();
    } catch (err) {
      this._toast(`${this._t("actionFailed")}: ${err.message || err}`, true);
    }
  }

  // ----- lookups -----

  _areaName(id) {
    return this._disc?.areas?.[id]?.name || id;
  }

  _floorName(id) {
    if (!id) return this._t("floorNone");
    return (this._disc.floors.find((f) => f.id === id) || {}).name || id;
  }

  _entityName(entityId) {
    if (!entityId) return "";
    const state = this._hass.states[entityId];
    return state?.attributes?.friendly_name || this._disc.names[entityId] || entityId;
  }

  _options(entityId) {
    const state = entityId ? this._hass.states[entityId] : null;
    return Array.isArray(state?.attributes?.options) ? state.attributes.options : [];
  }

  _room(areaId) {
    return { ...defaultRoom(), ...(this._cfg.rooms[areaId] || {}) };
  }

  _setRoom(areaId, patch, opts) {
    this._change((cfg) => {
      cfg.rooms[areaId] = { ...defaultRoom(), ...(cfg.rooms[areaId] || {}), ...patch };
    }, opts);
  }

  _robotForArea(areaId) {
    const room = this._room(areaId);
    if (room.robot_id) return this._cfg.robots.find((r) => r.id === room.robot_id) || null;
    const floor = this._disc.areas[areaId]?.floor_id;
    const candidates = this._cfg.robots.filter((r) => !r.floors.length || r.floors.some((f) => f.floor_id === floor));
    return candidates.length === 1 ? candidates[0] : null;
  }

  _relDay(iso, future = false) {
    if (!iso) return this._t("never");
    const date = new Date(iso.length <= 10 ? `${iso}T00:00:00` : iso);
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const day = new Date(date);
    day.setHours(0, 0, 0, 0);
    const diff = Math.round((day - today) / 86400000);
    const time = iso.length > 10 ? ` ${date.toLocaleTimeString(this._hass.language, { hour: "2-digit", minute: "2-digit" })}` : "";
    if (diff === 0) return `${this._t("today")}${time}`;
    if (future) return diff === 1 ? this._t("tomorrow") : this._t("inDays", { n: diff });
    if (diff === -1) return `${this._t("yesterday")}${time}`;
    return this._t("daysAgo", { n: -diff });
  }

  // ----- small form builders -----

  _field(label, input, hint) {
    return h("label", { class: "field" }, h("span", { class: "lbl" }, label), input, hint ? h("small", {}, hint) : null);
  }

  _check(label, checked, onChange, hint) {
    return h(
      "label",
      { class: "check" },
      h("input", { type: "checkbox", checked: !!checked, onchange: (e) => onChange(e.target.checked) }),
      h("span", {}, label, hint ? h("small", { style: "display:block" }, hint) : null),
    );
  }

  _select(options, value, onChange) {
    const select = h("select", { onchange: (e) => onChange(e.target.value) });
    for (const [optValue, optLabel] of options) {
      select.append(h("option", { value: optValue, selected: optValue === value }, optLabel));
    }
    if (value && !options.some(([v]) => v === value)) select.append(h("option", { value, selected: true }, value));
    return select;
  }

  _text(value, onChange, placeholder = "") {
    return h("input", { type: "text", value: value || "", placeholder, onchange: (e) => onChange(e.target.value) });
  }

  _number(value, onChange, min, max, allowEmpty = false) {
    return h("input", {
      type: "number",
      value: value === null || value === undefined ? "" : String(value),
      min: String(min),
      max: String(max),
      onchange: (e) => {
        const raw = e.target.value.trim();
        if (raw === "" && allowEmpty) onChange(null);
        else onChange(Math.max(min, Math.min(max, parseInt(raw, 10) || 0)));
      },
    });
  }

  _time(value, onChange) {
    return h("input", { type: "time", value: value || "", onchange: (e) => onChange(e.target.value) });
  }

  _days(selected, onChange) {
    const set = new Set(selected);
    return h(
      "div",
      { class: "days" },
      this._t("days").map((label, index) =>
        h(
          "button",
          {
            class: set.has(index) ? "sel" : "",
            onclick: () => {
              if (set.has(index)) set.delete(index);
              else set.add(index);
              onChange([...set].sort());
            },
          },
          label,
        ),
      ),
    );
  }

  _details(key, summary, body, extraClass = "") {
    const el = h("details", { class: extraClass, open: this._open.has(key) }, h("summary", {}, summary), h("div", { class: "body" }, body));
    el.addEventListener("toggle", () => {
      if (el.open) this._open.add(key);
      else this._open.delete(key);
    });
    return el;
  }

  _pill(state, label) {
    return h("span", { class: `pill st-${state}` }, label);
  }

  _toast(text, error = false) {
    const toast = this._root.querySelector(".toast");
    if (!toast) return;
    toast.textContent = text;
    toast.className = error ? "toast error" : "toast";
    toast.hidden = false;
    clearTimeout(this._toastTimer);
    this._toastTimer = setTimeout(() => {
      toast.hidden = true;
    }, 3500);
  }

  // ----- rendering -----

  _renderAll() {
    this._menu = document.createElement("ha-menu-button");
    this._menu.hass = this._hass;
    this._menu.narrow = this._narrow;
    this._bar = h("div", { class: "bar" });
    this._tabs = h("div", { class: "tabs" });
    this._content = h("div", { class: "content" });
    this._root.replaceChildren(
      h("style", {}, styles.STYLES),
      h("div", { class: "app" }, this._bar, this._tabs, this._content),
      h("div", { class: "toast", hidden: true }),
    );
    this._renderBar();
    this._renderTabs();
    this._renderContent();
  }

  _renderBar() {
    const t = this._t;
    const dirty = this._dirty();
    this._bar.replaceChildren(
      this._menu,
      h("h1", {}, t("title")),
      this._check(t("planning"), this._cfg.enabled, (v) => this._change((cfg) => { cfg.enabled = v; }, { immediate: true })),
      dirty ? h("small", {}, t("unsaved")) : null,
      h("button", { disabled: !dirty, onclick: () => this._discard() }, t("discard")),
      h("button", { class: "primary", disabled: !dirty, onclick: () => this._save() }, t("save")),
    );
  }

  _renderTabs() {
    this._tabs.replaceChildren(
      ...TABS.map((tab) =>
        h(
          "button",
          {
            class: this._tab === tab ? "sel" : "",
            onclick: () => {
              this._tab = tab;
              this._renderTabs();
              this._renderContent();
            },
          },
          this._t(TAB_KEYS[tab]),
        ),
      ),
    );
  }

  _renderContent() {
    if (!this._content) return;
    const scroll = this.scrollTop;
    const views = {
      overview: () => this._viewOverview(),
      rooms: () => this._viewRooms(),
      robots: () => this._viewRobots(),
      quiet: () => this._viewQuiet(),
      notify: () => this._viewNotify(),
    };
    this._content.replaceChildren(...[views[this._tab]()].flat());
    this.scrollTop = scroll;
  }

  // ----- overview -----

  _viewOverview() {
    const t = this._t;
    const out = [];
    const status = this._status;
    const activeQuiet = (status.quiet || []).filter((q) => q.active);
    if (activeQuiet.length) {
      out.push(h("div", { class: "warn" }, `${t("quietActive")}: ${activeQuiet.map((q) => q.name).join(", ")}`));
    }
    if (!this._cfg.robots.length) out.push(h("p", { class: "empty" }, t("noRobots")));

    for (const robot of this._cfg.robots) {
      const live = status.robots?.[robot.id] || {};
      const reason = live.reason || live.problem;
      const job = live.job;
      const card = h(
        "div",
        { class: `card ${live.problem ? "problem" : ""}` },
        h(
          "div",
          { class: "head" },
          h("b", { class: "grow" }, robot.name),
          this._pill(live.state || "waiting", t(`robotState.${live.state || "waiting"}`)),
          reason ? h("small", {}, t(`reason.${reason}`)) : null,
        ),
        h(
          "div",
          { class: "row", style: "margin-top:6px" },
          h("small", {}, `${t("vacuum")}: ${this._hass.states[robot.entity_id]?.state || live.vacuum_state || "?"}`),
          live.active_floor ? h("small", {}, `· ${this._floorName(live.active_floor)}`) : null,
        ),
        job
          ? h(
              "p",
              { class: "hint" },
              `${t("job")}: ${job.rooms.map((a) => this._areaName(a)).join(", ")}`,
              job.remaining.length && job.remaining.length !== job.rooms.length
                ? ` (${t("remaining")}: ${job.remaining.map((a) => this._areaName(a)).join(", ")})`
                : "",
              job.attempts > 1 ? ` · ${t("attempt", { n: job.attempts })}` : "",
              job.calibration ? ` · ${t("calibrating")}` : "",
              job.eta ? ` · ${t("eta", { time: this._clock(job.eta) })}` : "",
            )
          : null,
        (live.maintenance || []).length
          ? h("div", { class: "warn" }, `${t("maintenance")}: ${live.maintenance.map((m) => m.name).join(", ")}`)
          : null,
        h(
          "div",
          { class: "actions" },
          this._select(
            [["off", t("planOff")], ["window", t("planWindow")], ["opportunistic", t("planOpportunistic")]],
            robot.plan_mode,
            (v) => this._change((cfg) => { cfg.robots.find((r) => r.id === robot.id).plan_mode = v; }, { immediate: true }),
          ),
          h(
            "button",
            { disabled: !(live.due_rooms || []).length, onclick: () => this._action("clean_due", { robot_id: robot.id }) },
            t("cleanDue"),
          ),
          live.problem ? h("button", { onclick: () => this._action("acknowledge", { robot_id: robot.id }) }, t("acknowledge")) : null,
        ),
        (live.log || []).length
          ? this._details(`log:${robot.id}`, h("span", {}, t("log")), h("ul", { class: "log" }, live.log.slice(0, 25).map((entry) => this._logItem(entry))))
          : null,
      );
      out.push(card);
    }

    const rooms = Object.entries(status.rooms || {});
    if (!rooms.length) {
      out.push(h("p", { class: "empty" }, t("noRooms")));
      return out;
    }
    const byFloor = new Map();
    for (const [areaId, room] of rooms) {
      const key = room.floor_id || "";
      if (!byFloor.has(key)) byFloor.set(key, []);
      byFloor.get(key).push([areaId, room]);
    }
    const floorOrder = ["", ...this._disc.floors.map((f) => f.id)].reverse();
    for (const floorId of [...byFloor.keys()].sort((a, b) => floorOrder.indexOf(a) - floorOrder.indexOf(b))) {
      out.push(h("h2", {}, this._floorName(floorId)));
      const list = byFloor.get(floorId).sort((a, b) => a[1].order - b[1].order || a[1].name.localeCompare(b[1].name));
      out.push(h("div", { class: "rooms" }, list.map(([areaId, room]) => this._roomCard(areaId, room))));
    }
    return out;
  }

  _logItem(entry) {
    const t = this._t;
    const time = new Date(entry.time);
    const params = {
      rooms: (entry.rooms || []).map((a) => this._areaName(a)).join(", "),
      reason: entry.reason ? t(`reason.${entry.reason}`) : "",
      rule: entry.rule || "",
      map: entry.map || "",
      minutes: entry.minutes ?? "",
    };
    return h(
      "li",
      {},
      h("time", {}, time.toLocaleString(this._hass.language, { weekday: "short", hour: "2-digit", minute: "2-digit" })),
      h("span", {}, t(`logCode.${entry.code}`, params)),
    );
  }

  _reasonText(room) {
    const t = this._t;
    if (room.reason === "before_quiet") return t("reason.before_quiet", { rule: room.detail || "" });
    const text = t(`reason.${room.reason}`);
    return text === `reason.${room.reason}` ? room.reason : text;
  }

  _minutesText(minutes) {
    const total = Math.round(minutes * 60);
    const m = Math.floor(total / 60);
    const s = total % 60;
    return s ? `${m}:${String(s).padStart(2, "0")} min` : `${m} min`;
  }

  _clock(iso) {
    return new Date(iso).toLocaleTimeString(this._hass.language, { hour: "2-digit", minute: "2-digit" });
  }

  _durationSection(areaId, room) {
    const t = this._t;
    const live = this._status.rooms?.[areaId];
    const learned = live && live.learned_minutes
      ? t("learnedInfo", { time: this._minutesText(live.learned_minutes), n: live.samples, mode: live.mode || t("modeUnknown") })
      : t("notLearned");
    const saved = !!JSON.parse(this._baseline).rooms?.[areaId]?.enabled;
    return [
      h("h3", {}, t("duration")),
      h("p", { class: "hint" }, learned),
      h(
        "div",
        { class: "grid2" },
        this._field(
          t("durationManual"),
          this._number(room.duration_minutes, (v) => this._setRoom(areaId, { duration_minutes: v }, { rerender: false }), 1, 240, true),
          t("durationManualHint"),
        ),
        this._field(
          t("donePercent"),
          this._number(room.done_percent, (v) => this._setRoom(areaId, { done_percent: v }, { rerender: false }), 10, 100),
          t("donePercentHint"),
        ),
      ),
      h(
        "div",
        { class: "actions" },
        h(
          "button",
          { disabled: !saved, title: saved ? "" : t("calibrateSaveFirst"), onclick: () => this._action("calibrate", { area_ids: [areaId] }) },
          t("calibrate"),
        ),
        live && live.samples
          ? h(
              "button",
              {
                class: "danger",
                onclick: () => {
                  if (confirm(t("confirmForget"))) this._action("forget_durations", { area_ids: [areaId] });
                },
              },
              t("forgetDurations"),
            )
          : null,
      ),
      h("p", { class: "hint" }, saved ? t("calibrateHint") : t("calibrateSaveFirst")),
    ];
  }

  _roomCard(areaId, room) {
    const t = this._t;
    const presence =
      room.has_presence && room.state !== "done"
        ? room.free_minutes === null
          ? t("occupiedNow")
          : t("free", { n: room.free_minutes })
        : "";
    const source = room.last_source && SOURCE_KEYS[room.last_source] ? ` (${t(SOURCE_KEYS[room.last_source])})` : "";
    return h(
      "div",
      { class: "room" },
      h("div", { class: "head" }, h("b", { class: "grow" }, room.name), this._pill(room.state, t(`room.${room.state}`))),
      room.reason ? h("small", {}, this._reasonText(room)) : null,
      room.state === "cleaning" && room.progress !== null && room.progress !== undefined
        ? h("div", { class: "progress" }, h("span", { style: `width:${room.progress}%` }))
        : null,
      room.expected_minutes
        ? h("div", { class: "meta" }, `${t("duration")}: ≈ ${this._minutesText(room.expected_minutes)}${room.duration_source ? ` (${t(`durationSource.${room.duration_source}`)})` : ""}`)
        : null,
      h("div", { class: "meta" }, `${t("lastCleaned")}: ${this._relDay(room.last_cleaned)}${source}`),
      room.state !== "due" && room.next_due ? h("div", { class: "meta" }, `${t("nextDue")}: ${this._relDay(room.next_due, true)}`) : null,
      presence ? h("div", { class: "meta" }, presence) : null,
      room.note ? h("div", { class: "note" }, room.note) : null,
      h(
        "div",
        { class: "row" },
        h("button", { class: "small", onclick: () => this._action("clean", { area_ids: [areaId] }) }, t("cleanNow")),
        h(
          "button",
          { class: `small ${room.skipped ? "on" : ""}`, onclick: () => this._action(room.skipped ? "unskip" : "skip", { area_ids: [areaId] }) },
          room.skipped ? t("unskip") : t("skipToday"),
        ),
        room.state === "done"
          ? h("button", { class: "small", onclick: () => this._action("reset", { area_ids: [areaId] }) }, t("resetRoom"))
          : h("button", { class: "small", onclick: () => this._action("mark", { area_ids: [areaId] }) }, t("markCleaned")),
      ),
    );
  }

  // ----- rooms -----

  _viewRooms() {
    const t = this._t;
    const out = [h("p", { class: "hint" }, t("roomDisabledHint"))];
    const floors = [...this._disc.floors.map((f) => f.id), ""];
    for (const floorId of floors) {
      const areas = Object.entries(this._disc.areas)
        .filter(([, area]) => (area.floor_id || "") === floorId)
        .sort((a, b) => a[1].name.localeCompare(b[1].name));
      if (!areas.length) continue;
      out.push(h("h2", {}, this._floorName(floorId)));
      for (const [areaId, area] of areas) out.push(this._roomEditor(areaId, area));
    }
    return out;
  }

  _roomEditor(areaId, area) {
    const t = this._t;
    const room = this._room(areaId);
    const robot = this._robotForArea(areaId);
    const enabledBox = h("input", {
      type: "checkbox",
      checked: room.enabled,
      onclick: (e) => e.stopPropagation(),
      onchange: (e) => this._setRoom(areaId, { enabled: e.target.checked }),
    });
    const summary = h(
      "span",
      { class: "row grow" },
      enabledBox,
      h("b", { class: "grow" }, area.name),
      room.note ? h("small", {}, room.note) : null,
      room.enabled && robot ? h("span", { class: "pill" }, robot.name) : null,
    );

    const robotOptions = [["", t("robotAuto")], ...this._cfg.robots.map((r) => [r.id, r.name])];
    const roomNames = robot ? this._options(robot.current_room_entity) : [];
    const modes = robot ? this._options(robot.mode_entity) : [];
    const discovered = area.presence || [];
    const custom = room.presence !== null;
    const selected = custom ? room.presence : discovered;

    const body = [
      h(
        "div",
        { class: "grid2" },
        this._field(t("robot"), this._select(robotOptions, room.robot_id, (v) => this._setRoom(areaId, { robot_id: v }))),
        this._field(
          t("robotRoom"),
          roomNames.length
            ? this._select([["", `= ${area.name}`], ...roomNames.map((n) => [n, n])], room.robot_room, (v) => this._setRoom(areaId, { robot_room: v }))
            : this._text(room.robot_room, (v) => this._setRoom(areaId, { robot_room: v }, { rerender: false }), area.name),
          t("robotRoomHint"),
        ),
        this._field(t("interval"), this._number(room.interval_days, (v) => this._setRoom(areaId, { interval_days: v }, { rerender: false }), 1, 60)),
        this._field(
          t("mode"),
          this._select([["", t("modeKeep")], ...modes.map((m) => [m, m])], room.mode, (v) => this._setRoom(areaId, { mode: v })),
        ),
        this._field(t("order"), this._number(room.order, (v) => this._setRoom(areaId, { order: v }, { rerender: false }), -999, 999)),
        this._field(
          t("emptyMinutes"),
          this._number(room.empty_minutes, (v) => this._setRoom(areaId, { empty_minutes: v }, { rerender: false }), 0, 240, true),
          t("emptyRobotDefault"),
        ),
      ),
      this._field(t("weekdays"), this._days(room.weekdays, (v) => this._setRoom(areaId, { weekdays: v }))),
      h("h3", {}, t("presence")),
      this._check(t("presenceAuto"), !custom, (v) => this._setRoom(areaId, { presence: v ? null : [...discovered] })),
      !custom && !discovered.length ? h("p", { class: "hint" }, t("presenceNone")) : null,
      ...[...new Set([...discovered, ...selected])].map((entityId) =>
        h(
          "label",
          { class: "check" },
          h("input", {
            type: "checkbox",
            checked: selected.includes(entityId),
            disabled: !custom,
            onchange: (e) => {
              const next = new Set(room.presence || []);
              if (e.target.checked) next.add(entityId);
              else next.delete(entityId);
              this._setRoom(areaId, { presence: [...next] });
            },
          }),
          h("span", {}, this._entityName(entityId), h("small", { style: "display:block" }, entityId)),
        ),
      ),
      custom ? this._presenceAdder(areaId, room) : null,
      ...this._durationSection(areaId, room),
      this._field(t("note"), this._text(room.note, (v) => this._setRoom(areaId, { note: v }, { rerender: false }), t("notePlaceholder"))),
    ];
    return this._details(`room:${areaId}`, summary, body, room.enabled ? "" : "off");
  }

  _presenceAdder(areaId, room) {
    const t = this._t;
    const taken = new Set(room.presence || []);
    const candidates = Object.values(this._hass.states)
      .filter((s) => {
        const [domain] = s.entity_id.split(".");
        if (taken.has(s.entity_id)) return false;
        if (domain === "input_boolean") return true;
        return domain === "binary_sensor" && PRESENCE_CLASSES.includes(s.attributes.device_class);
      })
      .map((s) => [s.entity_id, `${s.attributes.friendly_name || s.entity_id}`])
      .sort((a, b) => a[1].localeCompare(b[1]));
    return this._select([["", t("presenceAdd")], ...candidates], "", (v) => {
      if (v) this._setRoom(areaId, { presence: [...(room.presence || []), v] });
    });
  }

  // ----- robots -----

  _viewRobots() {
    const t = this._t;
    const out = [];
    for (const robot of this._cfg.robots) out.push(this._robotEditor(robot));
    const used = new Set(this._cfg.robots.map((r) => r.entity_id));
    const free = this._disc.robots.filter((r) => !used.has(r.entity_id));
    if (free.length) {
      let choice = free[0].entity_id;
      out.push(
        h(
          "div",
          { class: "card" },
          h("h3", { style: "margin-top:0" }, t("addRobot")),
          h(
            "div",
            { class: "row" },
            h("div", { class: "grow" }, this._select(free.map((r) => [r.entity_id, `${r.name} (${r.entity_id})`]), choice, (v) => { choice = v; })),
            h("button", { class: "primary", onclick: () => this._addRobot(free.find((r) => r.entity_id === choice)) }, t("addRobot")),
          ),
        ),
      );
    } else if (!this._cfg.robots.length) {
      out.push(h("p", { class: "empty" }, t("noVacuums")));
    }
    return out;
  }

  _addRobot(found) {
    if (!found) return;
    const id = uniqueId("robot", this._cfg.robots.map((r) => r.id));
    this._change((cfg) => {
      cfg.robots.push({
        id,
        name: found.name,
        entity_id: found.entity_id,
        current_room_entity: found.suggest.current_room_entity || "",
        map_entity: found.suggest.map_entity || "",
        mode_entity: found.suggest.mode_entity || "",
        floors: [],
        change_floors: false,
        plan_mode: "window",
        window_start: "09:00",
        window_end: "18:00",
        weekdays: [...ALL_DAYS],
        force_from: "",
        empty_minutes: 10,
        require_away: false,
        away_entities: [],
        min_dwell: 120,
        start_timeout: 300,
        abort_seconds: 90,
        stuck_minutes: 10,
        retries: 1,
        maintenance_entities: [...(found.suggest.maintenance_entities || [])],
      });
    });
    this._open.add(`robot:${id}`);
    this._renderContent();
  }

  _setRobot(robotId, patch, opts) {
    this._change((cfg) => {
      const robot = cfg.robots.find((r) => r.id === robotId);
      Object.assign(robot, patch);
    }, opts);
  }

  _robotEditor(robot) {
    const t = this._t;
    const info = this._disc.robots.find((r) => r.entity_id === robot.entity_id) || { selects: [], sensors: [] };
    const sensorOptions = [["", t("none")], ...info.sensors.map((e) => [e, this._entityName(e)])];
    const selectOptions = [["", t("none")], ...info.selects.map((e) => [e, this._entityName(e)])];
    const maps = this._options(robot.map_entity);
    const set = (patch, opts) => this._setRobot(robot.id, patch, opts);

    const floors = this._disc.floors.map((floor) => {
      const entry = robot.floors.find((f) => f.floor_id === floor.id);
      return h(
        "div",
        { class: "row" },
        h(
          "div",
          { class: "grow" },
          this._check(floor.name, !!entry, (v) => {
            const next = robot.floors.filter((f) => f.floor_id !== floor.id);
            if (v) next.push({ floor_id: floor.id, map: maps.length === 1 ? maps[0] : "" });
            set({ floors: next });
          }),
        ),
        entry && robot.map_entity
          ? h(
              "div",
              { style: "min-width:200px" },
              this._select([["", `${t("mapName")}: –`], ...maps.map((m) => [m, m])], entry.map, (v) =>
                set({ floors: robot.floors.map((f) => (f.floor_id === floor.id ? { ...f, map: v } : f)) }),
              ),
            )
          : null,
      );
    });

    const persons = this._disc.persons.map((person) =>
      this._check(this._entityName(person), robot.away_entities.includes(person), (v) => {
        const next = new Set(robot.away_entities);
        if (v) next.add(person);
        else next.delete(person);
        set({ away_entities: [...next] });
      }),
    );

    const maintenance = info.sensors
      .filter((e) => {
        const s = this._hass.states[e];
        return s && !Number.isNaN(parseFloat(s.state));
      })
      .map((e) =>
        this._check(`${this._entityName(e)} (${this._hass.states[e].state}${this._hass.states[e].attributes.unit_of_measurement || ""})`, robot.maintenance_entities.includes(e), (v) => {
          const next = new Set(robot.maintenance_entities);
          if (v) next.add(e);
          else next.delete(e);
          set({ maintenance_entities: [...next] });
        }),
      );

    const body = [
      h(
        "div",
        { class: "grid2" },
        this._field(t("name"), this._text(robot.name, (v) => set({ name: v }, { rerender: false }))),
        this._field(t("vacuum"), h("input", { type: "text", value: robot.entity_id, disabled: true })),
        this._field(t("currentRoom"), this._select(sensorOptions, robot.current_room_entity, (v) => set({ current_room_entity: v }))),
        this._field(t("mapSelect"), this._select(selectOptions, robot.map_entity, (v) => set({ map_entity: v }))),
        this._field(t("modeSelect"), this._select(selectOptions, robot.mode_entity, (v) => set({ mode_entity: v }))),
      ),
      h("h3", {}, t("floors")),
      h("p", { class: "hint" }, t("floorsHint")),
      ...floors,
      this._check(t("changeFloors"), robot.change_floors, (v) => set({ change_floors: v }), t("changeFloorsHint")),
      h("h3", {}, t("planMode")),
      this._field(
        t("planMode"),
        this._select(
          [["off", t("planOff")], ["window", t("planWindow")], ["opportunistic", t("planOpportunistic")]],
          robot.plan_mode,
          (v) => set({ plan_mode: v }),
        ),
        robot.plan_mode === "opportunistic" ? t("planHintOpportunistic") : robot.plan_mode === "window" ? t("planHintWindow") : "",
      ),
      h(
        "div",
        { class: "grid3" },
        this._field(t("windowStart"), this._time(robot.window_start, (v) => set({ window_start: v }, { rerender: false }))),
        this._field(t("windowEnd"), this._time(robot.window_end, (v) => set({ window_end: v }, { rerender: false }))),
        this._field(t("forceFrom"), this._time(robot.force_from, (v) => set({ force_from: v }, { rerender: false })), t("forceFromHint")),
      ),
      this._field(t("weekdays"), this._days(robot.weekdays, (v) => set({ weekdays: v }))),
      this._field(t("emptyMinutes"), this._number(robot.empty_minutes, (v) => set({ empty_minutes: v }, { rerender: false }), 0, 240)),
      this._check(t("requireAway"), robot.require_away, (v) => set({ require_away: v })),
      robot.require_away ? h("div", {}, h("small", {}, t("awayPersons")), ...persons) : null,
      maintenance.length ? h("h3", {}, t("maintenanceSensors")) : null,
      ...maintenance,
      this._details(
        `robot-adv:${robot.id}`,
        h("span", {}, t("advanced")),
        h(
          "div",
          { class: "grid2" },
          this._field(t("minDwell"), this._number(robot.min_dwell, (v) => set({ min_dwell: v }, { rerender: false }), 10, 1800)),
          this._field(t("startTimeout"), this._number(robot.start_timeout, (v) => set({ start_timeout: v }, { rerender: false }), 20, 900)),
          this._field(t("abortSeconds"), this._number(robot.abort_seconds, (v) => set({ abort_seconds: v }, { rerender: false }), 0, 1800)),
          this._field(t("stuckMinutes"), this._number(robot.stuck_minutes, (v) => set({ stuck_minutes: v }, { rerender: false }), 1, 240)),
          this._field(t("retries"), this._number(robot.retries, (v) => set({ retries: v }, { rerender: false }), 0, 5)),
        ),
      ),
      h(
        "div",
        { class: "actions" },
        h(
          "button",
          {
            class: "danger",
            onclick: () => {
              if (!confirm(t("confirmRemove"))) return;
              this._change((cfg) => {
                cfg.robots = cfg.robots.filter((r) => r.id !== robot.id);
                for (const room of Object.values(cfg.rooms)) if (room.robot_id === robot.id) room.robot_id = "";
              });
            },
          },
          t("removeRobot"),
        ),
      ),
    ];
    return this._details(`robot:${robot.id}`, h("span", { class: "row grow" }, h("b", { class: "grow" }, robot.name), h("small", {}, robot.entity_id)), body);
  }

  // ----- quiet times -----

  _viewQuiet() {
    const t = this._t;
    const out = [];
    if (!this._cfg.quiet.length) out.push(h("p", { class: "empty" }, t("noQuiet")));
    for (const rule of this._cfg.quiet) out.push(this._quietEditor(rule));
    out.push(
      h(
        "div",
        { class: "actions" },
        h(
          "button",
          {
            class: "primary",
            onclick: () => {
              const id = uniqueId("quiet", this._cfg.quiet.map((q) => q.id));
              this._change((cfg) => {
                cfg.quiet.push({
                  id, name: t("tabQuiet"), enabled: true, kind: "time", start: "12:00", end: "15:00", weekdays: [...ALL_DAYS],
                  entity_id: "", states: ["sleeping", "asleep", "on"], lead_entity: "", lead_minutes: 30, grace_minutes: 30,
                  scope: "all", rooms: [], action: "return",
                });
              });
              this._open.add(`quiet:${id}`);
              this._renderContent();
            },
          },
          t("addQuiet"),
        ),
      ),
    );
    return out;
  }

  _quietEditor(rule) {
    const t = this._t;
    const set = (patch, opts) =>
      this._change((cfg) => {
        Object.assign(cfg.quiet.find((q) => q.id === rule.id), patch);
      }, opts);
    const entities = Object.values(this._hass.states)
      .filter((s) => ["sensor", "binary_sensor", "input_boolean", "input_select", "switch", "select"].includes(s.entity_id.split(".")[0]))
      .map((s) => [s.entity_id, `${s.attributes.friendly_name || s.entity_id}`])
      .sort((a, b) => a[1].localeCompare(b[1]));
    const timestamps = Object.values(this._hass.states)
      .filter((s) => s.attributes.device_class === "timestamp" || s.entity_id.startsWith("input_datetime."))
      .map((s) => [s.entity_id, `${s.attributes.friendly_name || s.entity_id}`])
      .sort((a, b) => a[1].localeCompare(b[1]));
    const stateOptions = this._options(rule.entity_id);
    const entityState = rule.entity_id ? this._hass.states[rule.entity_id]?.state : "";
    const knownStates = [...new Set([...stateOptions, ...rule.states, ...(entityState ? [entityState] : [])])];

    const enabledRooms = Object.entries(this._cfg.rooms)
      .filter(([areaId, room]) => room.enabled && this._disc.areas[areaId])
      .map(([areaId]) => areaId)
      .sort((a, b) => this._areaName(a).localeCompare(this._areaName(b)));

    const body = [
      h(
        "div",
        { class: "grid2" },
        this._field(t("quietName"), this._text(rule.name, (v) => set({ name: v }, { rerender: false }))),
        this._field(t("quietKind"), this._select([["time", t("kindTime")], ["entity", t("kindEntity")]], rule.kind, (v) => set({ kind: v }))),
      ),
      this._check(t("quietEnabled"), rule.enabled, (v) => set({ enabled: v }, { rerender: false })),
      rule.kind === "time"
        ? h(
            "div",
            { class: "grid2" },
            this._field(t("from"), this._time(rule.start, (v) => set({ start: v }, { rerender: false }))),
            this._field(t("to"), this._time(rule.end, (v) => set({ end: v }, { rerender: false }))),
          )
        : h(
            "div",
            {},
            this._field(t("entity"), this._select([["", t("none")], ...entities], rule.entity_id, (v) => set({ entity_id: v }))),
            rule.entity_id
              ? h(
                  "div",
                  {},
                  h("small", {}, t("statesHint")),
                  ...knownStates.map((state) =>
                    this._check(state, rule.states.includes(state), (v) => {
                      const next = new Set(rule.states);
                      if (v) next.add(state);
                      else next.delete(state);
                      set({ states: [...next] });
                    }),
                  ),
                )
              : null,
            this._field(
              t("leadEntity"),
              this._select([["", t("none")], ...timestamps], rule.lead_entity, (v) => set({ lead_entity: v })),
              t("leadEntityHint"),
            ),
            rule.lead_entity
              ? h(
                  "div",
                  { class: "grid2" },
                  this._field(t("leadMinutes"), this._number(rule.lead_minutes, (v) => set({ lead_minutes: v }, { rerender: false }), 0, 240)),
                  this._field(t("graceMinutes"), this._number(rule.grace_minutes, (v) => set({ grace_minutes: v }, { rerender: false }), 0, 240)),
                )
              : null,
          ),
      this._field(t("weekdays"), this._days(rule.weekdays, (v) => set({ weekdays: v }))),
      this._field(t("scope"), this._select([["all", t("scopeAll")], ["rooms", t("scopeRooms")]], rule.scope, (v) => set({ scope: v }))),
      rule.scope === "rooms"
        ? h(
            "div",
            {},
            ...enabledRooms.map((areaId) =>
              this._check(this._areaName(areaId), rule.rooms.includes(areaId), (v) => {
                const next = new Set(rule.rooms);
                if (v) next.add(areaId);
                else next.delete(areaId);
                set({ rooms: [...next] });
              }),
            ),
          )
        : null,
      this._field(
        t("action"),
        this._select(
          [["return", t("actionReturn")], ["pause", t("actionPause")], ["continue", t("actionContinue")]],
          rule.action,
          (v) => set({ action: v }, { rerender: false }),
        ),
      ),
      h(
        "div",
        { class: "actions" },
        h(
          "button",
          {
            class: "danger",
            onclick: () => {
              if (!confirm(t("confirmRemove"))) return;
              this._change((cfg) => {
                cfg.quiet = cfg.quiet.filter((q) => q.id !== rule.id);
              });
            },
          },
          t("removeQuiet"),
        ),
      ),
    ];
    const live = (this._status.quiet || []).find((q) => q.id === rule.id);
    const summary = h(
      "span",
      { class: "row grow" },
      h("b", { class: "grow" }, rule.name),
      h("small", {}, rule.kind === "time" ? `${rule.start}–${rule.end}` : this._entityName(rule.entity_id)),
      live?.active ? this._pill("quiet", t("room.quiet")) : null,
    );
    return this._details(`quiet:${rule.id}`, summary, body, rule.enabled ? "" : "off");
  }

  // ----- notifications -----

  _viewNotify() {
    const t = this._t;
    const notify = this._cfg.notify;
    const set = (patch) =>
      this._change((cfg) => {
        Object.assign(cfg.notify, patch);
      });
    const targets = [...new Set([...this._disc.notify, ...notify.targets])];
    return [
      h("h2", {}, t("notifyTargets")),
      targets.length
        ? h(
            "div",
            {},
            ...targets.map((target) =>
              this._check(`notify.${target}`, notify.targets.includes(target), (v) => {
                const next = new Set(notify.targets);
                if (v) next.add(target);
                else next.delete(target);
                set({ targets: [...next] });
              }),
            ),
          )
        : h("p", { class: "hint" }, t("notifyNone")),
      h("h2", {}, t("tabNotify")),
      this._check(t("onAbort"), notify.on_abort, (v) => set({ on_abort: v })),
      this._check(t("onDone"), notify.on_done, (v) => set({ on_done: v })),
      this._check(t("onMaintenance"), notify.on_maintenance, (v) => set({ on_maintenance: v })),
    ];
  }
}

customElements.define("roomflow-vacuum-panel", RoomFlowVacuumPanel);
