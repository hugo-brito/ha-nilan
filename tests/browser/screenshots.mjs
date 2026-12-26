/** Pictures of the dashboard for the README, with invented values. Started by run.sh. */
import { addUnit, onboard, poll, until } from "./home-assistant.mjs";
import { Dashboard, closeBrowser, openBrowser } from "./page.mjs";
import { connect, disconnect, units } from "./simulator.mjs";

const PATH = "dashboard-ventilation";
const NAME = "sensor.nilan_cts400_unit_30";
const HOUR = 3600 * 1000;
/** Average and daily swing of the last 24 hours, so that the graph isn't empty. */
const PAST = {
  outdoor_air_temperature: [-1.2, 2.6, "°C", "temperature"],
  supply_air_temperature: [18.6, 0.5, "°C", "temperature"],
  extract_air_temperature: [21.3, 0.4, "°C", "temperature"],
  exhaust_air_temperature: [4.4, 1.5, "°C", "temperature"],
  humidity: [39.6, 2.5, "%", "unitless"],
};

const addPast = async (dashboard) => {
  const now = Math.floor(Date.now() / HOUR) * HOUR;
  for (const [key, [average, swing, unit, unitClass]] of Object.entries(PAST)) {
    await dashboard.ask({
      type: "recorder/import_statistics",
      metadata: {
        source: "recorder", statistic_id: `${NAME}_${key}`, name: null, has_sum: false,
        mean_type: 1, unit_of_measurement: unit, unit_class: unitClass,
      },
      stats: Array.from({ length: 25 }, (_, i) => {
        // Ends where the current readings are, at the coldest hour.
        const mean = average - swing * Math.cos((i / 24) * 2 * Math.PI);
        return { start: new Date(now - (25 - i) * HOUR).toISOString(), mean, min: mean, max: mean };
      }),
    });
  }
  const ids = Object.keys(PAST).map((key) => `${NAME}_${key}`);
  await until("the past is stored", async () => Object.keys(await dashboard.ask({
    type: "recorder/statistics_during_period", start_time: new Date(now - 26 * HOUR).toISOString(),
    period: "hour", statistic_ids: ids, types: ["mean"],
  })).length === ids.length);
};

await connect();
const owner = await onboard();
await addUnit(30);
await openBrowser();
const look = { sidebar: false, scale: 2 };
const wide = await Dashboard.open(owner, 1280, { ...look, height: 800, scale: 1.5 });
const phone = await Dashboard.open(owner, 390, { ...look, height: 844 });

await wide.goto("/history");
await until("the owner is signed in", () => wide.page.evaluate(() => Boolean((document.querySelector("home-assistant") || {}).hass?.config)));
await wide.ask({ type: "lovelace/dashboards/create", url_path: PATH, title: "Ventilation", mode: "storage" });
await wide.ask({ type: "lovelace/config/save", url_path: PATH, config: { strategy: { type: "custom:nilan-cts400" } } });
await addPast(wide);

const picture = async (dashboard, name, text, fullPage) => {
  await dashboard.goto(`/${PATH}`);
  await dashboard.expect([text, "Alarm codes"], ["24 h average %"]);
  await dashboard.page.evaluate(() => document.fonts.ready);
  await dashboard.page.waitForLoadState("networkidle"); // The graph and icons load last.
  await dashboard.page.screenshot({ path: `/out/${name}.png`, fullPage, animations: "disabled" });
};
await picture(wide, "dashboard", "2 Running now", true);
await picture(phone, "dashboard-phone", "2 Running now", false);
units[30].set({ input: { 49: 1, 50: 1, 110: 0 } });
await poll();
await picture(phone, "dashboard-filter", "Time to change the filters", false);

await closeBrowser();
await disconnect();
