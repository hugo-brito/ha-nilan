/**
 * Dashboard for the Nilan CTS400 integration. See DASHBOARD.md for the design.
 *
 * Home Assistant serves this file as it is, also to old browsers. Keep the syntax
 * at ES2019: no `?.`, `??`, class fields or lookbehind.
 */
(() => {
  const PLATFORM = "nilan_modbus";
  const TYPE = "nilan-cts400";
  const ISSUES = "https://github.com/hugo-brito/ha-nilan/issues";
  const LEVELS = ["1", "2", "3", "4"];
  const FULL = { columns: "full" };
  const HALF_ROW = { columns: 6, rows: 1 };
  const NONE = { action: "none" };

  // ---- Finding units and entities ----

  /** Device IDs of the units, in the order of their names. */
  const findUnits = (hass) => {
    const ids = new Set();
    Object.values(hass.entities).forEach((entity) => {
      if (entity.platform === PLATFORM && entity.device_id) ids.add(entity.device_id);
    });
    return [...ids].sort(
      (a, b) => deviceName(hass, a).localeCompare(deviceName(hass, b)) || (a < b ? -1 : 1)
    );
  };

  const deviceName = (hass, id) => {
    const device = hass.devices[id] || {};
    return device.name_by_user || device.name || "Nilan CTS400";
  };

  /** Entity IDs of one unit by "domain.key". The key never changes; IDs and names can. */
  const findEntities = (hass, device) => {
    const found = {};
    Object.values(hass.entities).forEach((entity) => {
      if (entity.platform === PLATFORM && entity.device_id === device) {
        found[`${entity.entity_id.split(".")[0]}.${entity.translation_key}`] = entity.entity_id;
      }
    });
    return found;
  };

  // ---- Options ----

  const BOOST_DOMAINS = { script: "script", timer: "timer", preset: "input_select" };

  /** Return the units to show, a usable boost or nothing, and what is wrong. */
  const readOptions = (config, all) => {
    const problems = [];
    if (Object.keys(config).some((key) => !["type", "device", "boost"].includes(key))) {
      problems.push("An unknown option was ignored. The options are `device` and `boost`.");
    }
    let units = all;
    if (config.device) {
      if (all.includes(config.device)) units = [config.device];
      else problems.push("The `device` option doesn't match a Nilan CTS400.");
    }
    let boost;
    if (config.boost) {
      const { script, timer, preset } = config.boost;
      const given = { script, timer, preset };
      const valid = Object.keys(BOOST_DOMAINS).every((key) =>
        new RegExp(`^${BOOST_DOMAINS[key]}\\.[a-z0-9_]+$`).test(given[key])
      );
      if (!valid) {
        problems.push("Boost is hidden. The `boost` option needs a `script`, a `timer` and a `preset`.");
      } else if (units.length > 1) {
        problems.push("Boost is hidden. With more than one unit, `boost` needs the `device` option too.");
      } else {
        boost = given;
      }
    }
    return { units, boost, problems };
  };
  // ---- Small builders ----

  const is = (entity, state) => ({ condition: "state", entity, state });
  const isNot = (entity, state) => ({ condition: "state", entity, state_not: state });
  const any = (...conditions) => ({ condition: "or", conditions });

  const heading = (text, icon, extra) => ({ type: "heading", heading: text, icon, ...extra });
  const text = (content, extra) => ({ type: "markdown", text_only: true, content, ...extra });
  const alert = (type, title, body) =>
    `<ha-alert alert-type="${type}" title="${title}">${body}</ha-alert>`;
  const details = (summary, ...paragraphs) =>
    `<details>\n<summary>${summary}</summary>\n\n${paragraphs.join("\n\n")}\n\n</details>`;

  /** Show a card only while all conditions hold. */
  const when = (conditions, card, gridOptions) => ({
    type: "conditional",
    conditions,
    card,
    ...(gridOptions && { grid_options: gridOptions }),
  });

  const tile = (entity, name, icon, extra) => ({ type: "tile", entity, name, icon, ...extra });
  // For settings: the slider in their dialog follows a swipe that is meant to close it.
  const NO_DIALOG = { tap_action: NONE, icon_tap_action: NONE };

  /** A tile that does one thing. The icon must not get Home Assistant's own action. */
  const button = (entity, name, icon, action, target, extra) =>
    tile(entity, name, icon, {
      hide_state: true,
      tap_action: {
        action: "perform-action",
        perform_action: action,
        ...(target && { target: { entity_id: target } }),
        ...extra,
      },
      icon_tap_action: NONE,
    });

  const resetButton = (entity, name, icon) =>
    button(entity, name, icon, "button.press", entity, {
      confirmation: {
        text:
          "Have you replaced the filters? This restarts the countdown from the configured interval.",
      },
    });

  /** A section, or nothing if it would only have a heading. */
  const section = (head, cards, extra) => {
    const present = cards.filter(Boolean);
    return present.length ? { type: "grid", cards: [head, ...present], ...extra } : null;
  };

  // ---- Sections ----

  /** Banners. Alarm status 1 with the filter flag on is the filter reminder. */
  const attention = (e) => {
    const status = e["sensor.alarm_status"];
    const filter = e["binary_sensor.filter_change"];
    const reset = e["button.reset_filter"];
    if (!status || !filter) {
      return {
        type: "grid",
        column_span: 3,
        cards: [
          text(
            alert(
              "warning",
              "Alarms can't be fully shown",
              "The alarm status or filter sensor of this unit is turned off or missing in Home Assistant."
            ),
            { grid_options: FULL }
          ),
        ],
      };
    }
    const confirm = reset ? "then confirm here" : "then reset the reminder on the unit";
    // now() makes Home Assistant refresh this once a minute, so 90 seconds can take 150.
    // Keep the blank lines: each alert must stay its own HTML block.
    const content = `{% set raw = states('${status}') %}
{% set due = is_state('${filter}', 'on') %}
{% set checking = raw == '1' and not due and states['${filter}'] is not none
   and (now() - [states['${status}'].last_changed, states['${filter}'].last_changed] | max).total_seconds() < 90 %}

{% if not is_number(raw) %}
${alert("warning", "Alarm status unavailable", "No reading from the unit. An earlier alarm may still be active.")}
{% elif checking %}
${alert("info", "Checking the alarm", "Waiting for the next readings from the unit.")}
{% elif raw != '0' and not (due and raw == '1') %}
${alert("error", "Ventilation alarm", "{{ 'The unit may be reporting a fault besides the filter.' if due else 'The unit reports an alarm.' }} Check the unit.")}
{% endif %}

{% if due %}
${alert("warning", "Time to change the filters", `Switch the unit off, replace the filters as its manual describes, switch it back on, ${confirm}.{% if is_number(raw) and raw != '0' %} If the alarm stays on afterwards, something else is wrong.{% endif %}`)}
{% endif %}`;
    return {
      type: "grid",
      column_span: 3,
      visibility: [any(is(filter, "on"), isNot(status, "0"))],
      cards: [
        text(content, { grid_options: FULL }),
        reset &&
          when(
            [is(filter, "on")],
            resetButton(reset, "I've changed the filters", "mdi:check-circle-outline"),
            { columns: 12, rows: 1 }
          ),
      ].filter(Boolean),
    };
  };

  /** The reported level. Its caption never guesses the level from the run setting. */
  const levelGauge = (level, running) => {
    const size = { columns: 12, rows: 3 };
    const gauge = (name) => ({
      type: "gauge",
      entity: level,
      name,
      min: 0,
      max: 4,
      needle: false,
      unit: "",
      color: "#009bb1",
      tap_action: NONE,
    });
    const missing = when(
      [isNot(level, ["0", ...LEVELS])],
      text("**Current level unavailable**"),
      { columns: 12 }
    );
    if (!running) {
      return [when([is(level, ["0", ...LEVELS])], gauge("Reported level"), size), missing];
    }
    return [
      when([is(level, LEVELS), is(running, "on")], gauge("Running now"), size),
      when([is(level, "0"), is(running, "off")], gauge("Off"), size),
      when([is(level, LEVELS), is(running, "off")], gauge("Running now · Stop set"), size),
      when([is(level, "0"), is(running, "on")], gauge("Reported level · Run set"), size),
      when(
        [is(level, ["0", ...LEVELS]), isNot(running, ["on", "off"])],
        gauge("Reported level"),
        size
      ),
      missing,
    ];
  };

  /** What boost can't start without. */
  const boostNeeds = (e) => ({
    running: e["binary_sensor.running"],
    setpoint: e["sensor.fan_level_setpoint"],
    level: e["sensor.fan_level"],
    alarm: e["binary_sensor.alarm"],
    deicing: e["binary_sensor.deicing"],
  });

  const boostCards = (e, boost) => {
    const need = boostNeeds(e);
    const active = [is(boost.preset, ["1", "2", "3"]), is(boost.timer, "active")];
    // The timer's own dialog could pause it, and nothing would restore the speed.
    const locked = { hold_action: NONE, double_tap_action: NONE };
    return [
      Object.values(need).every(Boolean) &&
        when(
          [
            is(boost.preset, "none"),
            is(boost.timer, "idle"),
            is(boost.script, "off"),
            is(need.running, "on"),
            is(need.setpoint, ["1", "2", "3"]),
            is(need.level, LEVELS),
            is(need.alarm, "off"),
            is(need.deicing, "off"),
          ],
          // Not as an action of its own: that name stays the same when the script is renamed.
          button(boost.script, "Boost", "mdi:fan-plus", "script.turn_on", boost.script),
          { columns: 12, rows: 1 }
        ),
      when(
        active,
        tile(boost.timer, "Time left", "mdi:timer-outline", {
          tap_action: NONE,
          icon_tap_action: NONE,
          ...locked,
        }),
        HALF_ROW
      ),
      when(
        active,
        {
          ...button(boost.timer, "End boost", "mdi:fan-minus", "timer.cancel", boost.timer),
          ...locked,
        },
        HALF_ROW
      ),
    ];
  };

  /** One line about what isn't obvious from the cards above it. Often empty. */
  const statusLine = (e, boost) => {
    const { running, setpoint, level, alarm, deicing } = boostNeeds(e);
    const parts = [];
    if (boost) {
      parts.push(`{% set back = states('${boost.preset}') %}
{% if is_state('${boost.script}', 'on') %}
**Starting boost** · Waiting for confirmation.
{% elif back in ['1', '2', '3'] and is_state('${boost.timer}', 'active') %}
**Boost active** · Returns to speed **{{ back }}**.
{% elif back in ['1', '2', '3'] %}
**Ending boost** · Waiting for speed **{{ back }}**.
{% elif back != 'none' or not has_value('${boost.timer}') or not has_value('${boost.script}') %}
**Boost unavailable:** check the \`boost\` option of this dashboard.${
        alarm
          ? `
{% elif is_state('${alarm}', 'on') %}
**Boost unavailable** while the alarm is on.`
          : ""
      }${
        deicing
          ? `
{% elif is_state('${deicing}', 'on') %}
**Boost unavailable** while the unit is de-icing.`
          : ""
      }
{% endif %}`);
    }
    if (boost && !Object.values(boostNeeds(e)).every(Boolean)) {
      parts.push("**Boost can't be offered:** a sensor it needs is turned off in Home Assistant.");
    }
    if (running && setpoint && level) {
      parts.push(`{% set run = states('${running}') %}
{% set speed = states('${setpoint}') %}
{% set actual = states('${level}') %}
{% if run not in ['on', 'off'] or speed not in ['1', '2', '3', '4'] %}
**Control unavailable:** no reading of the run setting or the requested speed.
{% elif run == 'off' and actual == '0' %}
Stopped. **Raise** starts it at speed **{{ speed }}**.
{% elif run == 'off' and actual in ['1', '2', '3', '4'] %}
Set to stop. The unit still reports level **{{ actual }}**.
{% elif run == 'on' and actual == '0' %}
Set to speed **{{ speed }}**. The unit reports level **0**.
{% endif %}`);
    }
    return parts.length ? text(parts.join("\n\n")) : null;
  };

  /**
   * Lower must not stop the unit by accident. At speed 1 it asks. Above that it names the next
   * speed, so a second tap before the unit has answered asks for the same speed again.
   */
  const lowerButton = (fan, setpoint, running) => {
    const lower = (action, extra) =>
      button(fan, "Lower", "mdi:fan-chevron-down", action, fan, extra);
    const step = "fan.decrease_speed";
    if (!setpoint || !running) return [lower(step)];
    const at = (speed, card) => when([is(running, "on"), is(setpoint, speed)], card, HALF_ROW);
    const ask = { confirmation: { text: "This is the lowest speed. Do you want to stop the unit?" } };
    return [
      at("1", lower(step, ask)),
      ...["2", "3", "4"].map((speed) =>
        at(speed, lower("fan.set_percentage", { data: { percentage: (speed - 1) * 25 } }))
      ),
      when([any(isNot(running, "on"), isNot(setpoint, LEVELS))], lower(step), HALF_ROW),
    ];
  };

  const control = (e, boost) => {
    const fan = e["fan.ventilation"];
    const level = e["sensor.fan_level"];
    const cards = level ? levelGauge(level, e["binary_sensor.running"]) : [];
    if (fan) {
      cards.push(
        tile(fan, "Set speed", "mdi:fan", {
          hide_state: true,
          features: [{ type: "fan-speed" }],
          ...NO_DIALOG, // Home Assistant's own action for the icon would stop the unit.
          grid_options: FULL,
        }),
        ...lowerButton(fan, e["sensor.fan_level_setpoint"], e["binary_sensor.running"]),
        button(fan, "Raise", "mdi:fan-chevron-up", "fan.increase_speed", fan)
      );
      if (boost) cards.push(...boostCards(e, boost));
      cards.push(statusLine(e, boost));
    }
    cards.push(
      text(
        details(
          "Control details",
          "**Set speed** is what you ask for. **Lower** at 1 stops the unit, and **Raise** starts it again at the last speed. The level at the top is what the unit reports. It can differ, because the unit can adjust the speed itself.",
          ...(boost
            ? [
                "**Boost** starts your own script. It is offered only while the unit runs at speed 1-3, without an alarm or de-icing.",
              ]
            : []),
          "Readings update every minute and right after a command. Each command is checked by reading the setting back, which doesn't measure airflow. If a command fails, an error shows for a few seconds. If its result is uncertain, everything is unavailable until the next reading. Check the speed before you try again. While the unit can't be reached, the controls do nothing.",
          `Something wrong with this page? [Report it](${ISSUES}).`
        )
      )
    );
    return section(heading("Control", "mdi:hvac"), fan || level ? cards : []);
  };

  const TEMPERATURES = [
    ["sensor.outdoor_temperature", "Outdoor", "cyan"],
    ["sensor.supply_temperature", "Supply", "green"],
    ["sensor.extract_temperature", "Extract", "orange"],
    ["sensor.exhaust_temperature", "Exhaust", "blue"],
  ];

  const temperatures = (e) =>
    section(
      heading("Airflow temperatures", "mdi:thermometer"),
      TEMPERATURES.map(([key, name, color]) => e[key] && tile(e[key], name, undefined, { color }))
    );

  /**
   * How the unit reacts to humidity, seen in five weeks of readings of the reference unit: it slows
   * down at 30 %, speeds up 10 points above the average of the last 24 hours, and stays faster until
   * 5 points above it. Nilan documents only the 30 %, as the factory setting.
   */
  const humidityColors = (average) => {
    const low = 30;
    const colors = [
      { from: 0, color: "var(--info-color)" },
      { from: low, color: "var(--success-color)" },
    ];
    if (average !== undefined) {
      colors.push(
        { from: Math.max(low, Math.round(average + 5)), color: "var(--warning-color)" },
        { from: Math.max(low, Math.round(average + 10)), color: "var(--error-color)" }
      );
    }
    // In very dry air limits can meet. The last one wins.
    return colors.filter(({ from }, i) => i === colors.length - 1 || colors[i + 1].from > from);
  };

  /** Average humidity of the last 24 hours, or undefined without statistics. */
  const averageHumidity = async (hass, entity) => {
    try {
      const { mean } = await hass.callWS({
        type: "recorder/statistic_during_period",
        statistic_id: entity,
        types: ["mean"],
        rolling_window: { duration: { hours: 24 } },
      });
      return typeof mean === "number" ? mean : undefined;
    } catch (error) {
      return undefined; // The page works without the colors for high humidity.
    }
  };

  const air = (e, average) => {
    const humidity = e["sensor.humidity"];
    const unread = ["unavailable", "unknown"];
    const reading = (key, name, icon) => e[key] && tile(e[key], name, icon);
    return section(heading("Humidity and fans", "mdi:water-percent"), [
      // Without a reading, a gauge shows a raw error with the entity ID.
      humidity &&
        when([isNot(humidity, unread)], {
          type: "gauge",
          entity: humidity,
          name: "Humidity",
          min: 20,
          max: 80,
          needle: true,
          segments: humidityColors(average),
        }),
      humidity && when([is(humidity, unread)], tile(humidity, "Humidity", "mdi:water-percent"), HALF_ROW),
      humidity && {
        type: "statistic",
        entity: humidity,
        name: "24 h average",
        icon: "mdi:water-percent",
        stat_type: "mean",
        period: { rolling_window: { duration: { hours: 24 } } },
      },
      reading("sensor.supply_fan", "Supply fan", "mdi:home-import-outline"),
      reading("sensor.extract_fan", "Extract fan", "mdi:home-export-outline"),
      reading("sensor.co2", "CO2", "mdi:molecule-co2"),
      reading("sensor.voc", "VOC", "mdi:air-filter"),
      humidity &&
        text(
          details(
            "About the humidity colors",
            "They show how the unit reacts. **Blue:** it slows down, because the air is dry. **Green:** it runs at the speed you set. **Red:** it speeds up, because the air is humid. **Yellow:** once it runs faster, it stays faster until humidity is below this.",
            "Dry is below 30 %, Nilan's factory setting. Humid is 10 points above the average of the last 24 hours, so yellow and red move with your home. That comes from five weeks of readings of one unit; yours can be set differently."
          )
        ),
    ]);
  };

  const modes = (e) => {
    const threshold = e["number.season_threshold"];
    const heater = e["sensor.after_heater_percent"];
    const heating = e["binary_sensor.after_heating"];
    const mode = (key, name, icon) => e[key] && tile(e[key], name, icon);
    const cards = [
      threshold &&
        tile(threshold, "Season threshold", "mdi:sun-snowflake-variant", {
          features: [{ type: "numeric-input", style: "slider" }],
          ...NO_DIALOG,
          grid_options: FULL,
        }),
      threshold &&
        text(
          "The unit compares the outdoor temperature with this value to choose between winter and summer. Raise it to switch to winter sooner. Nilan's documentation gives 13 °C as the factory setting."
        ),
      mode("binary_sensor.winter_mode", "Winter mode", "mdi:snowflake"),
      mode("binary_sensor.deicing", "De-icing", "mdi:snowflake-melt"),
      mode("binary_sensor.bypass_open", "Bypass", "mdi:valve"),
      heater &&
        when(
          [
            any(
              ...(heating ? [is(heating, "on")] : []),
              { condition: "numeric_state", entity: heater, above: 0 }
            ),
          ],
          tile(heater, "After-heater", "mdi:radiator"),
          HALF_ROW
        ),
    ];
    if (cards.some(Boolean)) {
      cards.push(
        text(
          details(
            "About the modes",
            "The unit chooses all of these itself.",
            "**Winter mode** keeps the heat in the house. On the unit this was tested on, it started within a minute once the threshold was above the outdoor temperature, and took much longer to end.",
            "**Bypass** leads the air around the heat exchanger, so the outgoing air doesn't warm the incoming air. The unit opens and closes it itself.",
            "**De-icing** melts ice off the heat exchanger. The supply fan may stop meanwhile."
          )
        )
      );
    }
    return section(heading("Modes", "mdi:cog-transfer"), cards);
  };

  const filterAndAlarm = (e) => {
    const days = e["sensor.filter_days_remaining"];
    const interval = e["number.filter_interval"];
    const flag = e["binary_sensor.filter_change"];
    const alarm = e["binary_sensor.alarm"];
    const status = e["sensor.alarm_status"];
    const reset = e["button.reset_filter"];
    const codes = [1, 2, 3].map((n) => e[`sensor.alarm_code_${n}`]).filter(Boolean);
    const off = ["0", "0.0"];
    const timerOn = interval ? [isNot(interval, off)] : [];
    const notDue = flag ? [isNot(flag, "on")] : [];
    return section(heading("Filter and alarm", "mdi:air-filter"), [
      days && when([...notDue, ...timerOn], tile(days, "Filters due in", "mdi:air-filter"), HALF_ROW),
      interval && when([is(interval, off)], text("The filter timer is off."), HALF_ROW),
      // The banner explains status 1 while the filters are due.
      alarm &&
        when(
          flag && status ? [any(isNot(flag, "on"), isNot(status, "1"))] : [],
          tile(alarm, "Alarm", "mdi:alert"),
          HALF_ROW
        ),
      interval &&
        tile(interval, "Change every", "mdi:air-filter", {
          features: [{ type: "numeric-input", style: "buttons" }],
          ...NO_DIALOG,
          grid_options: FULL,
        }),
      reset &&
        flag &&
        when(
          [is(flag, "off"), ...timerOn],
          resetButton(reset, "Changed early? Reset timer", "mdi:restart"),
          { columns: 12, rows: 1 }
        ),
      (days || interval) &&
        text(
          details(
            "About the filter timer",
            "The unit counts down the days and then reminds you. Changing the interval changes the days left at once.",
            "A reset only restarts the timer; it can't tell whether the filters were replaced. It can take 20 seconds, and an error shows if the unit doesn't confirm it."
          )
        ),
      codes.length > 0 &&
        text(
          details(
            "Alarm codes",
            `Raw codes: ${codes.map((id) => `{{ states('${id}') }}`).join(" / ")}. Their meaning isn't documented, and they can show old values.`
          )
        ),
    ]);
  };

  const history = (e) => {
    const present = TEMPERATURES.filter(([key]) => e[key]);
    const ids = present.map(([key]) => e[key]).join(",");
    return section(
      heading("Temperature history (24 h)", "mdi:chart-line", {
        tap_action: { action: "navigate", navigation_path: `/history?entity_id=${ids}` },
      }),
      [
        present.length > 0 && {
          type: "history-graph",
          hours_to_show: 24,
          grid_options: FULL,
          entities: present.map(([key, name, color]) => ({ entity: e[key], name, color })),
        },
      ],
      { column_span: 3 }
    );
  };

  // ---- Strategies ----

  const message = (content) => ({
    type: "sections",
    sections: [{ type: "grid", cards: [text(content, { grid_options: FULL })] }],
  });

  const NO_UNIT =
    "**No Nilan CTS400 found.** Add or enable it under [Settings > Devices & services](/config/integrations/dashboard), then open this page again. It doesn't work with other Nilan integrations.";

  const HOUR = 60 * 60 * 1000;
  const generated = new Map(); // When each unit's page was last generated.

  /** One unit. The dashboard strategy has checked the options. */
  class NilanViewStrategy extends HTMLElement {
    /** Also once an hour, to move the humidity colors. Home Assistant keeps a page that is the same. */
    static shouldRegenerate({ device }, before, now) {
      const due = Date.now() - generated.get(device) >= HOUR;
      if (due) generated.set(device, Date.now());
      return due || ["entities", "devices"].some((registry) => before[registry] !== now[registry]);
    }

    static async generate({ device, boost, problems = [] }, hass) {
      const e = findEntities(hass, device);
      if (!Object.keys(e).length) return message(NO_UNIT);
      generated.set(device, Date.now());
      const average = e["sensor.humidity"] && (await averageHumidity(hass, e["sensor.humidity"]));
      return {
        type: "sections",
        max_columns: 3,
        dense_section_placement: true,
        sections: [
          problems.length > 0 && {
            type: "grid",
            column_span: 3,
            cards: [text(problems.join("\n\n"), { grid_options: FULL })],
          },
          attention(e),
          control(e, boost),
          temperatures(e),
          air(e, average),
          modes(e),
          filterAndAlarm(e),
          history(e),
        ].filter(Boolean),
      };
    }
  }

  class NilanDashboardStrategy extends HTMLElement {
    static async generate(config, hass) {
      const { units, boost, problems } = readOptions(config, findUnits(hass));
      if (!units.length) return { views: [message(NO_UNIT)] };
      const names = units.map((id) => deviceName(hass, id));
      return {
        views: units.map((id, i) => {
          const same = names.filter((name) => name === names[i]).length > 1;
          const nth = names.slice(0, i + 1).filter((name) => name === names[i]).length;
          return {
            path: `unit-${id}`,
            // Without a title, Home Assistant shows the name of the dashboard.
            ...(units.length > 1 && { title: same ? `${names[i]} ${nth}` : names[i] }),
            strategy: {
              type: `custom:${TYPE}`,
              device: id,
              ...(boost && { boost }),
              ...(problems.length > 0 && { problems }),
            },
          };
        }),
      };
    }

    static getCreateSuggestions() {
      return { title: "Ventilation", icon: "mdi:hvac" };
    }
  }
  // The file can be loaded twice, and defining an element twice throws.
  const define = (name, element) => {
    if (!customElements.get(name)) customElements.define(name, element);
  };
  define(`ll-strategy-dashboard-${TYPE}`, NilanDashboardStrategy);
  define(`ll-strategy-view-${TYPE}`, NilanViewStrategy);

  window.customStrategies = window.customStrategies || [];
  if (!window.customStrategies.some((strategy) => strategy.type === TYPE)) {
    window.customStrategies.push({
      type: TYPE,
      strategyType: "dashboard",
      name: "Nilan CTS400",
      description: "Control and readings of your ventilation unit.",
      documentationURL: "https://github.com/hugo-brito/ha-nilan#dashboard",
    });
  }
})();
