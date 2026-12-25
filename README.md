# Nilan CTS400 (ES1077) for Home Assistant

A community integration for Nilan devices, currently supporting ventilation units with a **CTS400 / ES1077 controller**. It uses Home Assistant's local Modbus connection. It is not a Nilan product and does not include or replace the separate CTS602 integration. Contributions for other controllers are welcome; include the controller model, firmware, and hardware test results.

The reference hardware is a Comfort 250 Top, controller firmware 1.0, using a Waveshare RS485 TO ETH (B) gateway. The register map and verified-control behavior come from an existing installation. This standalone package has a separate release and hardware acceptance process; those are not the same claim.

## Installation and setup

Use the [Marketplace install link](https://my.home-assistant.io/redirect/marketplace_repository/?owner=hugo-brito&repository=ha-nilan-modbus&category=integration) or add the repository manually:

1. On Home Assistant 2026.12.2 or newer, open **Settings > Marketplace > Add from link**. Connect GitHub if prompted and enter `https://github.com/hugo-brito/ha-nilan-modbus`.
2. Install the integration, then choose **Settings > Devices & services > Add integration > Nilan CTS400 (ES1077)**.
3. Confirm the controller model from its label. A reply to a Modbus read proves the endpoint is reachable, not which controller is attached. For a TCP gateway, enter its local address, TCP port and unit ID; use Modbus TCP, not raw serial forwarding. For a directly attached RS485 adapter, select its serial device in HA. The serial connection uses Modbus RTU at 19200 baud, 8E1. The reference controller uses unit ID 30.

No separate Modbus YAML or Python package installation is required. Do not configure two control paths for the same unit.

## What the controls mean

- **Ventilation:** stopped or one of four requested levels. A 50% request means level 2. The requested setting and the **reported physical fan level** are separate: the controller can run at a different level. A successful command means the setting was read back, not that the fan physically reached that speed.
- **Season threshold and filter interval:** configuration controls with range checks and read-back. The unit retains responsibility for seasonal changeover.
- **Reset filter timer:** press it after changing the filters. It restarts the controller's countdown from the configured interval and checks that the days left and the filter flag follow. It can't tell whether the filters were changed, and if the countdown was already full there is nothing to confirm.
- **Telemetry:** temperatures, humidity, ventilation status, filter state and raw controller alarms. CO2 or VOC readings are conditional on the fitted sensor. No alarm-code meanings are invented.
- **Lost readings:** a failed poll, or one with a value that makes no sense, is read once more. If one value is still wrong, only the entities that depend on it become unavailable. A command that was refused before anything was written shows an error and keeps the readings.
- The integration does not expose an arbitrary register-write service. It does not acknowledge alarms or change installer settings. The verified season threshold is **not** a room thermostat; no climate target is advertised. Household notifications, dashboard templates and automations remain yours.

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

See the [release checklist](RELEASE.md) for what must pass before publishing or migrating an installation.

## Credits and license

The [original Nilan integration](https://github.com/veista/nilan) and the [CTS400 contribution](https://github.com/veista/nilan/pull/223) are prior work. This repository implements the CTS400 independently of the upstream CTS602 device implementation. The [Apache-2.0 license](LICENSE), including upstream attribution, is also shipped inside the installable component.
