/** A fresh Home Assistant, driven through its own API like the frontend does. */
import { PORT } from "./simulator.mjs";

export const BASE = "http://127.0.0.1:8123";
const CLIENT = `${BASE}/`;
const ADMIN = { username: "admin", password: "only-for-this-run" };
export const PLAIN = { username: "plain", password: "only-for-this-run" };

/** Ask until the answer is truthy. A check must never depend on how long something takes. */
export const until = async (what, ask, seconds = 30) => {
  const end = Date.now() + seconds * 1000;
  for (;;) {
    const answer = await ask();
    if (answer) return answer;
    if (Date.now() > end) throw new Error(`Timed out after ${seconds} s: ${what}`);
    await new Promise((done) => { setTimeout(done, 100); });
  }
};

let token;

export const api = async (method, path, body) => {
  const response = await fetch(BASE + path, {
    method,
    headers: { "Content-Type": "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
    body: body && JSON.stringify(body),
  });
  if (!response.ok) throw new Error(`${method} ${path}: ${response.status} ${await response.text()}`);
  return response.json();
};

const exchange = async (code) => {
  const body = new URLSearchParams({ client_id: CLIENT, grant_type: "authorization_code", code });
  const tokens = await (await fetch(`${BASE}/auth/token`, { method: "POST", body })).json();
  // What the frontend keeps in localStorage after a login.
  return { ...tokens, hassUrl: BASE, clientId: CLIENT, expires: Date.now() + tokens.expires_in * 1000 };
};

export const login = async (user) => {
  const flow = { client_id: CLIENT, handler: ["homeassistant", null], redirect_uri: CLIENT };
  const { flow_id: id } = await api("POST", "/auth/login_flow", flow);
  const { result } = await api("POST", `/auth/login_flow/${id}`, { client_id: CLIENT, ...user });
  return exchange(result);
};

/** Wait for the start and create the owner. Returns the owner's login. */
export const onboard = async () => {
  await until("Home Assistant starts", () => fetch(`${BASE}/api/onboarding`).then((r) => r.ok, () => false), 180);
  const user = { client_id: CLIENT, name: "Admin", language: "en", ...ADMIN };
  const tokens = await exchange((await api("POST", "/api/onboarding/users", user)).auth_code);
  token = tokens.access_token;
  await api("POST", "/api/onboarding/core_config", {});
  await api("POST", "/api/onboarding/analytics", {});
  await api("POST", "/api/onboarding/integration", { client_id: CLIENT, redirect_uri: CLIENT });
  return tokens;
};

export const call = (service, data) => api("POST", `/api/services/${service.replace(".", "/")}`, data);
export const state = async (entity) => (await api("GET", `/api/states/${entity}`)).state;

/** Add a unit the way an owner does, and return its config entry. */
export const addUnit = async (id) => {
  const flows = "/api/config/config_entries/flow";
  const { flow_id: flow } = await api("POST", flows, { handler: "nilan_modbus" });
  await api("POST", `${flows}/${flow}`, { transport: "tcp", confirm_cts400: true });
  const entry = await api("POST", `${flows}/${flow}`, { host: "127.0.0.1", port: PORT, unit_id: id });
  if (entry.type !== "create_entry") throw new Error(JSON.stringify(entry));
  return entry.result;
};

/** The config entry of a unit that was added in the browser. */
export const findUnit = async (id) =>
  (await api("GET", "/api/config/config_entries/entry?domain=nilan_modbus")).find(({ title }) => title.endsWith(`unit ${id})`));

export const removeUnit = (entry) => api("DELETE", `/api/config/config_entries/entry/${entry.entry_id}`);

/** Read the unit now instead of at the next minute. */
export const poll = (unit = 30) =>
  call("homeassistant.update_entity", { entity_id: `fan.nilan_cts400_unit_${unit}_ventilation_requested_speed` });

/** Restart, for example after the integration changed. */
export const restart = async () => {
  const running = () => api("GET", "/api/config").then(({ state: phase }) => phase === "RUNNING", () => false);
  await call("homeassistant.restart", {});
  await until("Home Assistant stops", async () => !(await running()), 60);
  // It already answers while it starts, but then the dashboard isn't there yet.
  await until("Home Assistant starts again", running, 180);
};
