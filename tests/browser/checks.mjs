/** The dashboard in a real browser. Started by run.sh, which explains the options. */
import assert from "node:assert/strict";
import { appendFileSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { after, test } from "node:test";
import {
  BASE, PLAIN, addUnit, call, findUnit, login, onboard, poll, removeUnit, restart, until,
} from "./home-assistant.mjs";
import { Dashboard, addUser, closeBrowser, openBrowser } from "./page.mjs";
import { addPast } from "./past.mjs";
import { PORT, answerAfter, connect, disconnect, units } from "./simulator.mjs";

const COMPONENT = "/config/custom_components/nilan_modbus";
const PATH = "/dashboard-ventilation";
const unit = units[30];

// Texts that only belong to some states. A state must show its own and none of the others.
const NOTICES = [
  "Ventilation alarm", "Time to change the filters", "Checking the alarm", "Alarm status unavailable",
  "Alarms can't be fully shown", "Current level unavailable", "Control unavailable", "Unavailable",
  "Stopped.", "Set to stop.", "Set to speed", "The filter timer is off.", "After-heater",
  "I've changed the filters", "Boost active", "Ending boost", "End boost", "Boost ends", "Boost unavailable",
  "Boost can't", "undefined", "NaN",
];
const NORMAL = [
  "2 Running now", "Set speed", "Lower", "Raise", "Boost to 4 6h", "Outdoor -3.4 °C", "Supply 18.2 °C",
  "Extract 21.4 °C", "Exhaust 3.1 °C", "38.4% Humidity", "Supply fan 45.0%", "Extract fan 47.0%",
  "Season threshold 13.0 °C", "Winter mode On", "De-icing Not running", "Bypass Closed",
  "Filters due in 67d", "Alarm OK", "Change every 90d", "Changed early? Reset timer",
];
const RESET = "Changed early? Reset timer";
const BLOCKED = "Boost unavailable while the alarm is on.";
/** Registers that differ from a healthy unit, texts it must show, and texts it must not. */
const STATES = {
  normal: [{}, NORMAL],
  alarm: [{ input: { 50: 4, 51: 2 } }, ["Ventilation alarm The unit reports an alarm.", "Alarm Problem", BLOCKED], ["Alarm OK", "Boost to 4"]],
  "filters due": [
    { input: { 49: 1, 50: 1, 110: 0 } },
    ["Time to change the filters", "I've changed the filters", BLOCKED],
    ["Filters due in", "Alarm OK", RESET],
  ],
  "filters due and an alarm": [
    { input: { 49: 1, 50: 4, 110: 0 } },
    ["Ventilation alarm The unit may be reporting a fault besides the filter.", "Time to change the filters",
      "I've changed the filters", "Alarm Problem", BLOCKED],
  ],
  "status 1 without the filter flag": [{ input: { 50: 1 } }, ["Checking the alarm", BLOCKED], ["Alarm OK"]],
  stopped: [
    { input: { 63: 0 }, holding: { 70: 0 } },
    ["0 Off", "Stopped. Raise starts it at speed 2."],
    ["Running now", "Boost to 4"],
  ],
  stopping: [
    { holding: { 70: 0 } },
    ["2 Running now · Stop set", "Set to stop. The unit still reports level 2."],
  ],
  "de-icing": [{ input: { 25: 0, 91: 1 } }, ["De-icing Running", "Supply fan 0.0%", "Alarm OK", "Boost unavailable while the unit is de-icing."]],
  "bypass open": [{ input: { 23: 1, 72: 0 } }, ["Bypass Open", "Winter mode Off", "Alarm OK"]],
  "after-heater on": [{ input: { 26: 350, 74: 1 } }, ["After-heater 35.0%", "Alarm OK"]],
  "unreadable humidity": [{ input: { 31: 1001 } }, ["2 Running now", "Alarm OK", "Outdoor -3.4 °C"], ["38.4%"]],
  "unreadable alarm": [
    { input: { 49: 2 } },
    ["Alarm status unavailable", "Alarm Unavailable", "2 Running now"],
    ["Alarm OK"],
  ],
  "filter interval 0": [
    { input: { 110: 0 }, holding: { 50: 0 } },
    ["The filter timer is off.", "Change every 0d", "Alarm OK"],
    ["Filters due in", RESET],
  ],
  unreachable: [
    null,
    ["Alarm status unavailable", "Current level unavailable", "Control unavailable", "Outdoor Unavailable", "Alarm Unavailable"],
    ["Alarm OK", "Running now", "-3.4 °C"],
  ],
};
const SUBSET = ["normal", "alarm", "unreachable"];

await connect();
const admin = await onboard();
const entries = [await addUnit(30)];
await openBrowser();
const wide = await Dashboard.open(admin, 1440);
const phone = await Dashboard.open(admin, 390);
after(async () => {
  await closeBrowser();
  await disconnect();
});

test("create the dashboard without YAML", async () => {
  await wide.goto("/config/lovelace/dashboards");
  await wide.page.getByText("Add dashboard").click();
  await wide.expect(["Community dashboards", "Nilan CTS400 Control and readings of your ventilation unit."]);
  await wide.page.getByText("Nilan CTS400", { exact: true }).click();
  await wide.page.getByText("Create", { exact: true }).click();
  await until("the new dashboard is listed", async () =>
    (await wide.page.getByText("Ventilation", { exact: true }).filter({ visible: true }).count()) > 0);
  await wide.goto(PATH);
  await wide.expect(["Ventilation", ...NORMAL], NOTICES);
});

/** Put the unit in one state and read it. */
const enter = async (registers) => {
  if (registers) unit.set(registers);
  else await disconnect();
  await poll();
};

for (const [name, [registers, shown, hidden = []]] of Object.entries(STATES)) {
  if (process.env.MODE === "subset" && !SUBSET.includes(name)) continue;
  test(`state: ${name}`, async () => {
    const others = NOTICES.filter((notice) => !shown.some((part) => part.includes(notice)));
    // "Unavailable" is also the state of the single value that can't be read.
    const unwanted = [...others.filter((notice) => name !== "unreadable humidity" || notice !== "Unavailable"), ...hidden];
    try {
      await enter(registers);
      // The wide window was open already and has to update. The phone loads the page.
      await wide.expect(shown, unwanted);
      await phone.goto(PATH);
      await phone.expect(shown, unwanted);
      await phone.expectNoSidewaysScroll();
      assert.deepEqual(unit.writes, [], "Looking at the page wrote to the unit");
    } finally {
      if (!registers) await connect();
      unit.set();
      await poll();
    }
  });
}

if (process.env.MODE !== "subset") {
  /** Do something and compare everything that reached the unit. */
  const writes = async (expected, act, id = 30) => {
    units[id].writes = [];
    await act();
    await until("the command reaches the unit", () => units[id].writes.length >= expected.length);
    // Home Assistant finishes a command before it reads, so this also waits for a wrong extra one.
    await phone.settle();
    await poll(id);
    assert.deepEqual(units[id].writes, expected);
  };
  const speed = (name) => phone.page.getByRole("radio", { name, exact: true }).tap();
  const answer = (name) => phone.page.locator("ha-button").filter({ hasText: name, visible: true }).tap();

  test("speed controls", async () => {
    await enter({});
    await phone.goto(PATH);
    await phone.expect(NORMAL);
    await writes([[69, 3]], () => phone.tap("Raise"));
    await phone.expect(["3 Running now"]);
    await writes([[69, 4]], () => speed("Speed 4"));
    await writes([[69, 3]], () => phone.tap("Lower"));
    await writes([[69, 1]], () => speed("Speed 1"));
    await phone.expect(["1 Running now"]);
    // At the lowest speed, Lower stops the unit, so it asks.
    const question = "Do you want to stop the unit?";
    await writes([], async () => {
      await phone.tap("Lower");
      await phone.expect([question]);
      await answer("Cancel");
      await phone.expect([], [question]);
    });
    await writes([[70, 0]], async () => {
      await phone.tap("Lower");
      await phone.expect([question]);
      await answer("OK");
    });
    await phone.expect(["Stopped. Raise starts it at speed 1."]);
    await writes([[69, 1], [70, 1]], () => phone.tap("Raise"));
    await writes([[70, 0]], () => speed("Off"));
    await writes([[69, 2], [70, 1]], () => speed("Speed 2"));
    await phone.expect(["2 Running now"]);
  });

  test("quick taps on Lower never stop a unit that answers slowly", async () => {
    answerAfter(40);
    try {
      for (const [from, taps] of [[2, 2], [4, 5]]) {
        await enter({ input: { 63: from }, holding: { 69: from } });
        await phone.expect([`${from} Running now`]);
        for (let i = 0; i < taps; i += 1) await phone.tap("Lower");
        await phone.expect([`${from - 1} Running now`]);
        await phone.settle();
        await poll();
        assert.ok(unit.writes.every(([address]) => address === 69), JSON.stringify(unit.writes));
      }
    } finally {
      answerAfter(0);
    }
  });

  test("tiles with a setting open nothing and change nothing", async () => {
    await writes([], async () => {
      for (const name of ["Set speed", "Season threshold", "Change every"]) {
        await phone.tapIcon(name);
        await phone.card(name).getByText(name, { exact: true }).tap({ force: true });
      }
      await phone.settle();
      await phone.expect([], ["Filter change interval", "Season changeover threshold", "Ventilation (requested speed)"]);
    });
  });

  test("filter interval", async () => {
    await enter({});
    await phone.goto(PATH);
    await phone.expect(NORMAL);
    const press = (sign) => phone.card("Change every").locator(`button.${sign}`).tap();
    await writes([[50, 120]], () => press("plus"));
    await phone.expect(["Change every 120d"]);
    await writes([[50, 90]], () => press("minus"));
    await phone.expect(["Change every 90d"]);
  });

  test("the humidity colors follow the average of the last day", async () => {
    const colors = () => phone.page.locator("hui-gauge-card").evaluateAll((cards) =>
      cards.map((card) => card._config).find(({ name }) => name === "Humidity").segments.map(({ from }) => from));
    await addPast(wide); // Averages about 40 %.
    await phone.goto(PATH);
    await phone.expect(NORMAL);
    const [blue, green, yellow, red] = await colors();
    assert.deepEqual([blue, green, red - yellow], [0, 30, 5]);
    assert.ok(red >= 48 && red <= 52, `red starts at ${red}`);
  });

  test("season threshold", async () => {
    await enter({});
    await phone.goto(PATH);
    await phone.expect(NORMAL);
    // The middle of the slider, between 5 and 20 °C.
    await writes([[45, 125]], () => phone.card("Season threshold").getByRole("slider").tap());
    await phone.expect(["Season threshold 12.5 °C"]);
  });

  test("a reset asks first", async () => {
    const question = "Have you replaced the filters?";
    await phone.goto(PATH);
    for (const [name, registers] of [[RESET, {}], ["I've changed the filters", { input: { 49: 1, 50: 1, 110: 0 } }]]) {
      await enter(registers);
      await writes([], async () => {
        await phone.tap(name);
        await phone.expect([question]);
        await answer("Cancel");
        await phone.expect([], [question]);
      });
      await writes([[51, 1]], async () => {
        await phone.tap(name);
        await phone.expect([question]);
        await answer("OK");
      });
      // A closing dialog goes back in the history, which would undo opening the next page.
      await phone.expect(["Filters due in 90d", "Alarm OK"], ["Time to change the filters", question]);
    }
  });

  test("a boost and the way back", async () => {
    await enter({});
    await phone.goto(PATH);
    await phone.expect(NORMAL, NOTICES);
    const BOOSTED = ["4 Running now", "Boost active until", "Returns to speed 2.", "Boost ends In 6 hours", "End boost"];
    await writes([[69, 4]], () => phone.tap("Boost to 4"));
    await phone.expect(BOOSTED, ["Boost to 4"]);
    if (existsSync("/out")) await phone.page.screenshot({ path: "/out/boost.png" });
    await wide.goto(PATH);
    await wide.expect(BOOSTED, ["Boost to 4"]);
    await writes([[69, 2]], () => phone.tap("End boost"));
    await phone.expect(NORMAL, NOTICES);

    // Another speed ends it, and stopping too. The next start is at the earlier speed.
    await writes([[69, 4]], () => phone.tap("Boost to 4"));
    await phone.expect(BOOSTED);
    await writes([[69, 3]], () => speed("Speed 3"));
    await phone.expect(["3 Running now", "Boost to 4 6h"], NOTICES);
    await writes([[69, 4]], () => phone.tap("Boost to 4"));
    await phone.expect(["Returns to speed 3."]);
    await writes([[70, 0]], () => call("fan.turn_off", { entity_id: "fan.nilan_cts400_unit_30_ventilation_requested_speed" }));
    await phone.expect(["0 Off", "Stopped. Raise starts it at speed 3."], ["Boost active", "Ending boost", "End boost"]);
    await writes([[69, 4], [70, 1], [69, 3]], () => phone.tap("Raise"));
    await phone.expect(["3 Running now", "Boost to 4 6h"], NOTICES);
  });

  test("a YAML dashboard with the old boost option", async () => {
    await enter({});
    await phone.goto("/yaml-boost");
    await phone.expect([...NORMAL, "The boost option isn't used anymore."], NOTICES);
  });

  test("a user without admin rights", async () => {
    await enter({});
    await addUser(wide);
    const plain = await Dashboard.open(await login(PLAIN), 390);
    await plain.goto(PATH);
    await plain.expect(NORMAL, NOTICES);
    await plain.tap("Raise");
    await plain.expect(["3 Running now"]);
    assert.deepEqual(unit.writes, [[69, 3]]);
  });

  test("two units have their own tabs and controls", async () => {
    await enter({});
    // The other unit has a CO2 sensor and runs at speed 1.
    units[31].set({ input: { 63: 1 }, holding: { 48: 2, 69: 1 } });
    // Added in the browser, because the last screen of the setup points to the dashboard.
    const setup = await Dashboard.open(admin, 1440);
    setup.page.removeAllListeners("console"); // The logos of other integrations can't load here.
    await setup.goto("/config/integrations/dashboard/add?domain=nilan_modbus");
    await setup.page.getByRole("button", { name: "OK" }).click();
    await setup.expect(["Confirm the controller"]);
    await setup.page.getByText("I have confirmed this is a Nilan CTS400").click();
    await setup.page.getByRole("button", { name: "Submit" }).click();
    await setup.expect(["Connect over Modbus TCP"]);
    // The host, the port and the unit ID.
    const fields = setup.page.locator("ha-form input");
    for (const [index, value] of ["127.0.0.1", String(PORT), "31"].entries()) await fields.nth(index).fill(value);
    await setup.page.getByRole("button", { name: "Submit" }).click();
    await setup.expect(["Your unit is ready.", "Want a ready-made dashboard?", "Settings > Dashboards > Add dashboard"], ["**"]);
    if (existsSync("/out")) await setup.page.screenshot({ path: "/out/setup-finished.png" });
    await setup.page.close();
    entries.push(await findUnit(31));
    for (const dashboard of [phone, wide]) {
      await dashboard.goto(PATH);
      await dashboard.expect(["Nilan CTS400 (unit 30)", "Nilan CTS400 (unit 31)", ...NORMAL], ["CO2"]);
    }
    await phone.page.getByText("Nilan CTS400 (unit 31)").tap();
    await phone.expect(["1 Running now", "CO2 640 ppm"]);
    await phone.expectNoSidewaysScroll();
    await writes([[69, 2]], () => phone.tap("Raise"), 31);
    await phone.expect(["2 Running now"]);
    assert.deepEqual(unit.writes, []);
  });

  test("a new version of the integration replaces the page", async () => {
    const loaded = () => phone.page.evaluate(() =>
      performance.getEntriesByType("resource").map(({ name }) => name).filter((name) => name.includes("nilan_modbus")));
    const address = (version) => [`${BASE}/nilan_modbus/dashboard.js?v=${version}`];
    const manifest = JSON.parse(readFileSync(`${COMPONENT}/manifest.json`, "utf8"));
    assert.deepEqual(await loaded(), address(manifest.version));
    // An open dashboard would report the lost connection.
    for (const dashboard of [phone, wide]) await dashboard.goto("/manifest.json");
    writeFileSync(`${COMPONENT}/manifest.json`, JSON.stringify({ ...manifest, version: "99.0.0" }));
    appendFileSync(`${COMPONENT}/www/dashboard.js`, "\nwindow.newVersion = true;\n");
    // A boost must survive the restart.
    await enter({});
    await call("switch.turn_on", { entity_id: "switch.nilan_cts400_unit_30_boost" });
    await restart();
    await phone.goto(PATH);
    await phone.expect(["Nilan CTS400 (unit 31)", "4 Running now", "Boost active until", "Returns to speed 2."]);
    assert.deepEqual(unit.writes, [[69, 4]]);
    await phone.tap("End boost");
    await phone.expect(NORMAL, NOTICES);
    assert.deepEqual(await loaded(), address("99.0.0"));
    assert.equal(await phone.page.evaluate(() => window.newVersion), true);
  });

  test("without a unit, the page says so", async () => {
    await Promise.all(entries.map(removeUnit));
    for (const dashboard of [phone, wide]) {
      await dashboard.goto(PATH);
      await dashboard.expect(["No Nilan CTS400 found."], ["Set speed", "Unavailable"]);
    }
  });
}
