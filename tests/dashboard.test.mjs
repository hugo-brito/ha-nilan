/** The generated dashboard, without a browser: node --test tests/*.test.mjs */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

const SOURCE = readFileSync(
  new URL("../custom_components/nilan_modbus/www/dashboard.js", import.meta.url),
  "utf8"
);
const KEYS = {
  sensor: [
    "outdoor_temperature", "supply_temperature", "extract_temperature", "exhaust_temperature",
    "humidity", "extract_fan", "supply_fan", "after_heater_percent", "fan_level",
    "fan_level_setpoint", "filter_days_remaining", "alarm_status", "alarm_code_1",
    "alarm_code_2", "alarm_code_3",
  ],
  binary_sensor: [
    "bypass_open", "filter_change", "winter_mode", "after_heating", "deicing", "running", "alarm",
  ],
  fan: ["ventilation"],
  number: ["season_threshold", "filter_interval"],
  button: ["reset_filter"],
};
const BOOST = { script: "script.up", timer: "timer.up", preset: "input_select.up" };

/** Load the file as a browser would, `times` times. */
const load = (times = 1, clock = Date) => {
  const elements = new Map();
  const window = {};
  const context = vm.createContext({
    window,
    HTMLElement: class {},
    Date: clock,
    customElements: {
      get: (name) => elements.get(name),
      define: (name, element) => {
        if (elements.has(name)) throw new Error(`${name} is already defined`);
        elements.set(name, element);
      },
    },
  });
  for (let i = 0; i < times; i += 1) vm.runInContext(SOURCE, context);
  return { elements, window };
};

/** A unit whose entity IDs don't look like its keys, as after renaming. */
const unit = (id, name, { without = [], rename = (domain, key) => `${domain}.${id}_x${key}` } = {}) => ({
  device: { id, name },
  entities: Object.entries(KEYS).flatMap(([domain, keys]) =>
    keys
      .filter((key) => !without.includes(`${domain}.${key}`))
      .map((key) => ({
        entity_id: rename(domain, key), platform: "nilan_modbus", device_id: id, translation_key: key,
      }))
  ),
});

const home = (...units) => ({
  devices: Object.fromEntries(units.map(({ device }) => [device.id, device])),
  entities: Object.fromEntries([
    ...units.flatMap(({ entities }) => entities.map((entity) => [entity.entity_id, entity])),
    ["light.lamp", { entity_id: "light.lamp", platform: "hue", device_id: "lamp" }],
  ]),
});

/** Generate the dashboard and then each view, like Home Assistant. */
const generate = async (hass, options = {}) => {
  const { elements } = load();
  const { views } = await elements
    .get("ll-strategy-dashboard-nilan-cts400")
    .generate({ type: "custom:nilan-cts400", ...options }, hass);
  const built = await Promise.all(
    views.map(async ({ strategy, ...view }) => ({
      ...view,
      ...(strategy && (await elements.get("ll-strategy-view-nilan-cts400").generate(strategy, hass))),
    }))
  );
  return JSON.parse(JSON.stringify(built)); // Objects from another context don't compare.
};

/** Every object in a configuration. */
const walk = (node) =>
  node && typeof node === "object" ? [node, ...Object.values(node).flatMap(walk)] : [];
const entityIds = (config) =>
  new Set(JSON.stringify(config).match(/\b(?:sensor|binary_sensor|fan|number|button|script|timer|input_select)\.[a-z0-9_]+/g));
const headings = (view) => view.sections.map(({ cards }) => cards[0].heading).filter(Boolean);
const named = (view, name) => walk(view).find((node) => node.name === name);

test("one unit uses every entity it should, and only its own", async () => {
  const [view, ...rest] = await generate(home(unit("a", "Unit")));
  assert.equal(rest.length, 0);
  assert.equal(view.path, "unit-a");
  assert.equal(view.title, undefined);
  const expected = Object.entries(KEYS).flatMap(([domain, keys]) => keys.map((key) => `${domain}.a_x${key}`));
  const actions = ["fan.decrease_speed", "fan.increase_speed", "fan.set_percentage", "button.press"];
  assert.deepEqual([...entityIds(view)].filter((id) => !actions.includes(id)).sort(), expected.sort());
});

test("each missing entity leaves a working page that doesn't name it", async () => {
  for (const [domain, keys] of Object.entries(KEYS)) {
    for (const key of keys) {
      const [view] = await generate(home(unit("a", "Unit", { without: [`${domain}.${key}`] })), { boost: BOOST });
      const page = JSON.stringify(view);
      assert.ok(!page.includes(`${domain}.a_x${key}"`) && !page.includes(`${domain}.a_x${key}'`), key);
      assert.ok(!page.includes("undefined"), key);
      view.sections.forEach(({ cards }) => assert.ok(cards.length > (cards[0].type === "heading" ? 1 : 0), key));
      const blind = ["alarm_status", "filter_change"].includes(key);
      assert.equal(page.includes("Alarms can't be fully shown"), blind, key);
    }
  }
});

test("a unit with nothing but one temperature gets no empty sections", async () => {
  const all = Object.entries(KEYS).flatMap(([domain, keys]) => keys.map((key) => `${domain}.${key}`));
  const without = all.filter((key) => key !== "sensor.outdoor_temperature");
  const [view] = await generate(home(unit("a", "Unit", { without })));
  assert.deepEqual(headings(view), ["Airflow temperatures", "Temperature history (24 h)"]);
});

test("two units get a view each, also with the same name", async () => {
  const other = await generate(home(unit("b", "Upstairs"), unit("a", "Downstairs")));
  assert.deepEqual(other.map(({ title, path }) => [title, path]), [["Downstairs", "unit-a"], ["Upstairs", "unit-b"]]);
  assert.ok([...entityIds(other[0].sections)].every((id) => !id.includes(".b_")));
  const same = await generate(home(unit("b", "Unit"), unit("a", "Unit")));
  assert.deepEqual(same.map(({ title }) => title), ["Unit 1", "Unit 2"]);
});

test("the owner's device name wins", async () => {
  const a = unit("a", "Unit");
  a.device.name_by_user = "Attic";
  const views = await generate(home(a, unit("b", "Unit")));
  assert.deepEqual(views.map(({ title }) => title), ["Attic", "Unit"]);
});

test("without a unit, the page says where to add one", async () => {
  const [view] = await generate(home());
  assert.match(JSON.stringify(view), /No Nilan CTS400 found.*\/config\/integrations/);
});

test("device names never reach templates or HTML", async () => {
  const name = `<img src=x onerror=alert(1)> {{ states('x') }} "`;
  const views = await generate(home(unit("a", name), unit("b", "Unit")));
  assert.ok(views.every(({ sections }) => !JSON.stringify(sections).includes("onerror")));
});

test("only one unit is shown with the device option", async () => {
  const views = await generate(home(unit("a", "A"), unit("b", "B")), { device: "b", boost: BOOST });
  assert.deepEqual(views.map(({ path }) => path), ["unit-b"]);
  assert.ok(named(views[0], "End boost"));
});

test("boost shows only what the owner configured", async () => {
  const [without] = await generate(home(unit("a", "Unit")));
  assert.ok(!/boost/i.test(JSON.stringify(without)));
  const [view] = await generate(home(unit("a", "Unit")), { boost: BOOST });
  const start = named(view, "Boost").tap_action;
  assert.deepEqual([start.perform_action, start.target.entity_id], ["script.turn_on", "script.up"]);
  const end = named(view, "End boost");
  assert.deepEqual([end.tap_action.perform_action, end.tap_action.target.entity_id], ["timer.cancel", "timer.up"]);
  for (const name of ["End boost", "Time left"]) assert.equal(named(view, name).hold_action.action, "none");
});

test("wrong options are explained and never repeated", async () => {
  const bad = "x') }} <b>";
  const two = home(unit("a", "A"), unit("b", "B"));
  for (const [hass, options, expected] of [
    [home(unit("a", "A")), { device: bad }, "`device` option doesn't match"],
    [home(unit("a", "A")), { boost: { ...BOOST, preset: bad } }, "Boost is hidden"],
    [home(unit("a", "A")), { boost: { ...BOOST, script: "light.up" } }, "Boost is hidden"],
    [home(unit("a", "A")), { boost: true }, "Boost is hidden"],
    [home(unit("a", "A")), { [bad]: 1 }, "unknown option was ignored"],
    [two, { boost: BOOST }, "needs the `device` option too"],
  ]) {
    const views = await generate(hass, options);
    const page = JSON.stringify(views);
    assert.ok(page.includes(expected), expected);
    assert.ok(!page.includes("<b>") && !named(views, "Boost"), expected);
    assert.ok(named(views[0], "Set speed"), "the page still works");
  }
});

test("buttons act once, on this unit, and resets ask first", async () => {
  const [view] = await generate(home(unit("a", "Unit")), { boost: BOOST });
  const actions = walk(view).filter(({ action }) => action === "perform-action");
  assert.equal(actions.length, 10); // Five of them are Lower, for each speed and for a stopped unit.
  for (const { perform_action: name, target, confirmation } of actions) {
    if (name.startsWith("fan.")) assert.equal(target.entity_id, "fan.a_xventilation");
    if (name !== "fan.decrease_speed") assert.equal(Boolean(confirmation), name === "button.press");
  }
  const tiles = walk(view).filter((node) => node.type === "tile" && (node.tap_action || node.features));
  tiles.forEach((node) => assert.equal(node.icon_tap_action.action, "none", node.name));
  for (const name of ["Set speed", "Season threshold", "Change every"]) {
    assert.equal(named(view, name).tap_action.action, "none", `${name} opens a dialog with a slider`);
  }
});

test("the humidity colors follow the unit", async () => {
  const starts = async (mean) => {
    const callWS = async () => {
      if (mean === undefined) throw new Error("no recorder");
      return { mean };
    };
    const [view] = await generate({ ...home(unit("a", "Unit")), callWS });
    return walk(view).find(({ type, name }) => type === "gauge" && name === "Humidity")
      .segments.map(({ from, color }) => `${from} ${color.slice(6, -7)}`);
  };
  assert.deepEqual(await starts(34.6), ["0 info", "30 success", "40 warning", "45 error"]);
  assert.deepEqual(await starts(22.1), ["0 info", "30 warning", "32 error"]);
  assert.deepEqual(await starts(18), ["0 info", "30 error"]);
  for (const missing of [undefined, null]) assert.deepEqual(await starts(missing), ["0 info", "30 success"]);
});

test("the page is generated again every hour and when the unit changes", async () => {
  const clock = { time: 0, now: () => clock.time };
  const { elements } = load(1, clock);
  const view = elements.get("ll-strategy-view-nilan-cts400");
  const hass = home(unit("a", "Unit"));
  const due = (after = hass) => view.shouldRegenerate({ device: "a" }, hass, after);
  await view.generate({ device: "a" }, hass);
  assert.deepEqual([due(), due({ ...hass, entities: {} })], [false, true]);
  clock.time = 60 * 60 * 1000;
  assert.deepEqual([due(), due()], [true, false]);
});
test("open explanations stay open: only the alarm codes mix details and templates", async () => {
  const [view] = await generate(home(unit("a", "Unit")), { boost: BOOST });
  const mixed = walk(view).filter(({ content }) => content && content.includes("<details>") && content.includes("{{"));
  assert.equal(mixed.length, 1);
  assert.match(mixed[0].content, /Alarm codes/);
});

test("loading the file twice changes nothing", () => {
  const { elements, window } = load(2);
  assert.equal(elements.size, 2);
  assert.equal(window.customStrategies.length, 1);
  assert.deepEqual({ ...window.customStrategies[0] }.type, "nilan-cts400");
});