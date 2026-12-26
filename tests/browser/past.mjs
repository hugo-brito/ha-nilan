/** An invented last day of unit 30, stored as statistics. */
import { until } from "./home-assistant.mjs";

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

export const addPast = async (dashboard) => {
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
