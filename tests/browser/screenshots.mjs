/** Pictures of the dashboard for the README, with invented values. Started by run.sh. */
import { addUnit, onboard, poll, until } from "./home-assistant.mjs";
import { Dashboard, closeBrowser, openBrowser } from "./page.mjs";
import { addPast } from "./past.mjs";
import { connect, disconnect, units } from "./simulator.mjs";

const PATH = "dashboard-ventilation";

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
