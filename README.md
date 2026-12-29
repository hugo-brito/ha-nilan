# Nilan CTS400 (ES1077) for Home Assistant

A community integration for Nilan devices, currently supporting ventilation units with a **CTS400 / ES1077 controller**. It uses Home Assistant's local Modbus connection. It is not a Nilan product and does not include or replace the separate CTS602 integration. Contributions for other controllers are welcome; include the controller model, firmware, and hardware test results.

The reference hardware is a Comfort 250 Top, controller firmware 1.0, using a Waveshare RS485 TO ETH (B) gateway. The register map and verified-control behavior come from an existing installation. This standalone package has a separate release and hardware acceptance process; those are not the same claim.

## Installation and setup

The integration is in the Home Assistant Marketplace. Open it with this [direct link](https://my.home-assistant.io/redirect/marketplace_repository/?owner=hugo-brito&repository=ha-nilan&category=integration), or find it yourself:

1. On Home Assistant 2026.12.2 or newer, open **Settings > Marketplace > Browse** and search for **Nilan**. Choose **Nilan CTS400 (ES1077)**. Connect GitHub if prompted. If you have Nilan's own internet gateway instead of a Modbus connection, look at [Genvex Connect](https://github.com/superrob/genvexconnect).
2. Install the integration and restart Home Assistant.
3. Choose **Settings > Devices & services > Add integration > Nilan CTS400 (ES1077)**.
4. Confirm the controller model from its label. A reply to a Modbus read proves the endpoint is reachable, not which controller is attached. For a TCP gateway, enter its local address, TCP port and unit ID; use Modbus TCP, not raw serial forwarding. For a directly attached RS485 adapter, select its serial device in HA. The serial connection uses Modbus RTU at 19200 baud, 8E1. The reference controller uses unit ID 30.

That gives you the unit's readings and controls. The [dashboard](#dashboard) comes along with the installation, but you choose whether to add it.

No separate Modbus YAML or Python package installation is required. Do not configure two control paths for the same unit.

## What the controls mean

- **Ventilation:** stopped or one of four requested levels. A 50% request means level 2. The requested setting and the **reported physical fan level** are separate: the controller can run at a different level. A successful command means the setting was read back, not that the fan physically reached that speed.
- **Season threshold and filter interval:** configuration controls with range checks and read-back. The unit retains responsibility for seasonal changeover.
- **Reset filter timer:** press it after changing the filters. It restarts the controller's countdown from the configured interval and checks that the days left and the filter flag follow. It can't tell whether the filters were changed, and if the countdown was already full there is nothing to confirm.
- **Telemetry:** temperatures, humidity, ventilation status, filter state and raw controller alarms. CO2 or VOC readings are conditional on the fitted sensor. No alarm-code meanings are invented.
- **Lost readings:** a failed poll, or one with a value that makes no sense, is read once more. If one value is still wrong, only the entities that depend on it become unavailable. A command that was refused before anything was written shows an error and keeps the readings.
- The integration does not expose an arbitrary register-write service. It does not acknowledge alarms or change installer settings. The verified season threshold is **not** a room thermostat; no climate target is advertised. Notifications and automations remain yours.

## Dashboard

The integration comes with a dashboard for the unit: speed, temperatures, humidity, modes, filter and alarms.

![The dashboard on a wide screen](docs/dashboard.png)

| On a phone | When the filters are due |
| --- | --- |
| ![The dashboard on a phone](docs/dashboard-phone.png) | ![The filter banner with its confirm button](docs/dashboard-filter.png) |

The pictures show a simulated unit with invented values.

1. After adding your first unit, or updating from a version without the dashboard, **reload the page** in your browser, or restart the app.
2. Open **Settings > Dashboards > Add dashboard** and choose **Nilan CTS400** under **Community dashboards**.

It finds the unit by itself, also after you rename its entities. With more units, each gets its own tab, named after its device. The page is in English only.

The colors of the humidity gauge show how the unit reacts: blue means it slows down because the air is dry, red means it speeds up because the air is humid. The limits come from readings of one unit, so yours can differ.

A banner appears when the filters are due or the unit reports an alarm. Changing the filters? Follow the banner, then confirm on the page.

**Anyone who can open this dashboard can control the unit.** To limit who sees it, use the dashboard's settings.

### Dashboard options

Open the dashboard and choose **Edit dashboard**. Both options are optional.

```yaml
type: custom:nilan-cts400
device: 0123456789abcdef
boost:
  script: script.my_boost
  timer: timer.my_boost
  preset: input_select.my_boost_preset
```

- `device` shows one unit only. The ID is at the end of the address of the device's page.
- `boost` adds buttons for a boost that you built yourself. The script starts it. The preset is `none` when no boost is active, and otherwise the speed to return to: `1`, `2` or `3`. Canceling the timer must end the boost and restore that speed.

In a dashboard file of your own (YAML mode), put these lines under `strategy:`.

**Take control**, in the menu of the same dialog, turns the page into a normal dashboard that you can edit. It then no longer changes with updates.

### If the dashboard doesn't load

- **"Timeout waiting for strategy element":** reload the page. If it stays, check that the Nilan integration is still set up, and look for "dashboard" in the log.
- **An old version after an update:** restart Home Assistant, then reload the page.
- Casting this dashboard to a Chromecast isn't supported.

## Moving from another installation

The domain `nilan_modbus` is new. It does not import entries from a YAML Modbus package or another custom integration, and does not transfer Recorder history or device-based triggers automatically.

1. Back up Home Assistant and confirm you can restore that backup. Record existing entity IDs, device triggers, dashboards and automations.
2. Pause the affected automations. Disable only the old polling and control path for this CTS400. Do not stop ventilation or remove unrelated integrations.
3. Add the new entry and compare telemetry with the controller before enabling any automation. Remap both entity references and device triggers.
4. To roll back, disable the new entry, re-enable the old path, and verify fresh readings. Leave old registry entries and history intact.

## Development

For a real browser and local test user, use the [reusable Podman test installation](RELEASE.md#reusable-podman-test-installation). It keeps the test account across restarts. No personal Home Assistant instance or Nilan controller is required.

From the repository root in PowerShell, run the tests in the same Home Assistant image used by CI. The test container has no external network, mounts the source read-only and writes its disposable HA profiles to memory. It never uses a real controller.

```powershell
podman run --rm --network none --read-only --tmpfs /tmp:rw,size=128m `
  -v "${PWD}:/src:ro" -w /src --entrypoint python `
  ghcr.io/home-assistant/home-assistant:2026.12.2 `
  -B -m unittest discover -s tests -v
```

For the same static type check as CI, build the checker without any project code in its image, then mount the source read-only:

```powershell
podman build -t localhost/cts400-mypy:2026.12.2 -f .\tools\Containerfile.mypy .\tools
podman run --rm --network none --read-only -v "${PWD}:/src:ro" localhost/cts400-mypy:2026.12.2
```

The dashboard has two kinds of tests. The first needs only Node, the second runs the page in a browser against Home Assistant and simulated units. On Windows, run the second in the Podman machine:

```powershell
podman run --rm --network none -v "${PWD}:/src:ro" -w /src docker.io/library/node:22-slim sh -c 'node --test tests/*.test.mjs'
wsl.exe -d podman-machine-default sh tests/browser/run.sh
```

The [dashboard design](DASHBOARD.md) explains why the page works the way it does. See the [release checklist](RELEASE.md) for what must pass before publishing or migrating an installation.

## Credits and license

The [original Nilan integration](https://github.com/veista/nilan) and the [CTS400 contribution](https://github.com/veista/nilan/pull/223) are prior work. This repository implements the CTS400 independently of the upstream CTS602 device implementation. The [Apache-2.0 license](LICENSE), including upstream attribution, is also shipped inside the installable component.
