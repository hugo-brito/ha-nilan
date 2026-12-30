# Nilan CTS400 (ES1077) for Home Assistant

Home Assistant integration for Nilan ventilation units with a **CTS400 / ES1077 controller**.

Reads and controls the unit over its local Modbus connection - no cloud and no account. It comes with a [dashboard](#dashboard).

![The dashboard on a wide screen, with a simulated unit](docs/dashboard.png)

## Features

- Ventilation speed: off or level 1 to 4, and the level the unit really runs at
- Outdoor, supply, extract and exhaust air temperatures
- Humidity, and CO2 or VOC if the unit has the sensor
- Winter mode, bypass, de-icing, after-heater and alarms
- Filter countdown, filter change interval and a button that resets the timer
- Boost: speed 4 for 1 to 24 hours, then back to the earlier speed
- Season threshold
- A ready-made dashboard, if you want it
- More than one unit

This is a community project, not a Nilan product. It has been tested on a Comfort 250 Top with controller firmware 1.0, through a Waveshare RS485 TO POE ETH (B) gateway. Contributions for other controllers are welcome; include the controller model, firmware, and hardware test results.

## Requirements

- Home Assistant 2026.12.2 or newer
- A Nilan unit with a CTS400 / ES1077 controller. Check the label on the controller.
- A Modbus connection to the unit: a Modbus TCP gateway, or an RS485 adapter connected to Home Assistant. See [how to connect the unit](docs/wiring.md), with a wiring diagram and the settings for a Waveshare gateway.

Do you have Nilan's own internet gateway instead? Then look at [Genvex Connect](https://github.com/superrob/genvexconnect).

## Installation

### Marketplace (recommended)

Nilan CTS400 (ES1077) is in the Marketplace catalog.

1. Go to **Settings** > **Marketplace**
2. Search for **Nilan CTS400 (ES1077)**, open it, and select **Install**

When the installation is done, the integration setup opens. Updates need a restart, which the Marketplace offers as a repair.

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=hugo-brito&repository=ha-nilan&category=integration)

### Manual

1. Copy `custom_components/nilan_modbus/` into your Home Assistant `config/custom_components/` directory
2. Restart Home Assistant

## Setup

Is something else already reading or controlling this unit, such as Modbus YAML or another integration? Turn that off first. See [Moving from another installation](#moving-from-another-installation).

[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=nilan_modbus)

Or manually:

1. Go to **Settings** > **Devices & services** > **Add integration**
2. Search for **Nilan CTS400 (ES1077)**
3. Choose the connection, and confirm the controller model from its label. A reply only proves that something answers, not which controller it is.
4. Enter the connection details:
   - **Modbus TCP gateway:** its local address, TCP port and unit ID. Use Modbus TCP, not raw serial forwarding.
   - **RS485 adapter:** its serial device and unit ID. The connection uses Modbus RTU at 19200 baud, 8E1.

The tested controller uses unit ID 30, which is also the default.

If it can't connect, the [connection guide](docs/wiring.md#if-it-cant-connect) lists what to check.

The last screen tells you where to add the [dashboard](#dashboard). It's optional.

## What the controls mean

- **Ventilation:** stopped or one of four requested levels. A 50% request means level 2. The requested setting and the **reported physical fan level** are separate: the controller can run at a different level. A successful command means the setting was read back, not that the fan physically reached that speed.
- **Boost:** runs the unit at speed 4, then goes back to the speed it had. It lasts 6 hours, unless you change **Boost duration** (1 to 24 hours). It starts only while the unit runs at speed 1 to 3, without an alarm, a filter reminder or de-icing. Choosing another speed or stopping the unit ends it, also on the unit's own panel. In dry air, below about 30% humidity, the controller can keep the fans at level 1 whatever speed is set, so a boost then has no effect until the air is less dry. Home Assistant ends the boost, not the unit. If Home Assistant is off or can't reach the unit at that moment, the unit stays at speed 4 until it can. End a boost before you remove or disable the integration.
- **Season threshold and filter interval:** configuration controls with range checks and read-back. The unit retains responsibility for seasonal changeover.
- **Reset filter timer:** press it after changing the filters. It restarts the controller's countdown from the configured interval and checks that the days left and the filter flag follow. It can't tell whether the filters were changed, and if the countdown was already full there is nothing to confirm.
- **Telemetry:** temperatures, humidity, ventilation status, filter state and raw controller alarms. CO2 or VOC readings are conditional on the fitted sensor. No alarm-code meanings are invented.
- **Lost readings:** a failed poll, or one with a value that makes no sense, is read once more. If one value is still wrong, only the entities that depend on it become unavailable. A command that was refused before anything was written shows an error and keeps the readings.
- The integration does not expose an arbitrary register-write service. It does not acknowledge alarms or change installer settings. The verified season threshold is **not** a room thermostat; no climate target is advertised. Notifications and automations remain yours.

## Dashboard

The integration comes with a dashboard for the unit: speed, temperatures, humidity, modes, filter and alarms.

| On a phone | When the filters are due |
| --- | --- |
| ![The dashboard on a phone](docs/dashboard-phone.png) | ![The filter banner with its confirm button](docs/dashboard-filter.png) |

The pictures show a simulated unit with invented values.

1. After adding your first unit, or updating from a version without the dashboard, **reload the page** in your browser, or restart the app.
2. Go to **Settings** > **Dashboards** > **Add dashboard** and choose **Nilan CTS400** under **Community dashboards**.

It finds the unit by itself, also after you rename its entities. With more units, each gets its own tab, named after its device. The page is in English only.

The colors of the humidity gauge show how the unit reacts: blue means it slows down because the air is dry, red means it speeds up because the air is humid. The limits come from readings of one unit, so yours can differ.

A banner appears when the filters are due or the unit reports an alarm. Changing the filters? Follow the banner, then confirm on the page.

**Anyone who can open this dashboard can control the unit.** To limit who sees it, use the dashboard's settings.

### Dashboard options

With more than one unit, a dashboard can show only one of them. Open the dashboard, choose **Edit dashboard** and add its ID, which is at the end of the address of the device's page:

```yaml
type: custom:nilan-cts400
device: 0123456789abcdef
```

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
