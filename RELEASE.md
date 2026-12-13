# Release gates

The goal is a CTS400 owner installing a tagged release through Home Assistant, seeing trustworthy measurements, and controlling **only the intended unit**. Being listed in search is a later milestone. The user installing from a link need not wait for catalog review.

## What counts as evidence

| Gate | Pass condition | Save |
| --- | --- | --- |
| 1. Independent package | A clean profile loads only `nilan_modbus` from the installed component directory. No CTS602 or original `nilan` installation is required. The license and icon are present in the installed payload. | Source revision, component inventory, and package check |
| 2. Read-only setup | In HA 2026.12.2 a real config flow reaches two simulated units. Input `0xFFCE` displays as -5.0 C, the base unit has no optional air-quality entities, and the simulator records zero writes on setup or polling. | Test run, HA version and image ID |
| 3. Correct controls and recovery | An addressed fan request is read back before starting; a mismatched read-back fails and never starts the unit. Requested and reported speed remain distinct. The connection recovers after an outage, closes after the last unload, and a fresh HA process restores both devices with identical registry IDs. | Board tests and isolated wire/HA test output |
| 4. Installable beta | On the intended public repository, tests, hassfest and HACS validation pass on the same SHA, without ignores. Publish `0.1.0b1` as a GitHub pre-release. A tester installs that tag through **Add from link** into an empty profile; a separate test leaves the original Nilan integration's files unchanged. | Release URL, three check URLs, independent Marketplace install record |
| 5. Real hardware pilot | Owner approves the cutover. Verify a restorable backup, pause dependent automations, and disable the old CTS400 polling/control path. Collect 24 hours of read-only measurements and compare with the display. Rehearse rollback and verify the old path reports fresh readings before proceeding. | Private, redacted results and an entity/device mapping |
| 6. Stable release | Put `0.1.0` in the manifest, rerun the gates on the final SHA, and publish a full GitHub Release. Test both a fresh stable install and an upgrade from beta, including an automation reference and unchanged device/entity IDs. | Stable release URL, check URLs and both installation results |
| 7. Catalog discovery | Submit an editable PR to the `integration` list in `hacs/default`. After merge and catalog refresh, a clean profile finds and installs the integration by name **without** a repository link. | Catalog PR and dated install result |

Local test results are not GitHub check results. A matching manifest is not a Marketplace install. Tests on a simulator do not qualify as a hardware pilot, and a Git tag by itself is not a release.

## Local qualification

The test command in the [README](README.md#development) uses the official HA 2026.12.2 runtime with the public package copied into a new profile. Its TCP test uses real Modbus frames, intentionally acknowledges a write without retaining it, drops the link, then starts a new HA process with the persisted config, device and entity registries. A separate serial test sends RTU frames through a pair of disposable pseudo-terminals at 19200 8E1. Neither test mounts a host serial device or can reach the home network.

The reference hardware and these tests serve different purposes: hardware evidence informs the register map, while the tests qualify this particular package and release tree. Mark a beta as hardware-piloted only after completing gate 5 with that beta.

## Verify the published beta through Marketplace

The [operator-assisted smoke check](tools/marketplace_smoke.py) includes the PowerShell commands for three runs: `preflight`, `clean`, and `coexist`. Use the pinned HA image on a machine with Podman. No production config, controller, or personal credentials should be mounted.

- `preflight` verifies the two public tags and component-file hashes anonymously. A pass here is **not** a Marketplace install.
- `clean` starts an empty HA profile on loopback. A tester must onboard, accept the Marketplace warning, connect a test GitHub account through the normal device flow, and install `0.1.0b1` by link. Do not configure a physical controller. The check verifies the installed release and reads a loopback simulator. The same fixture should show -5.0 C in a Celsius profile or 23.0 F in a Fahrenheit profile; the verifier checks the reported unit as well as the reading.
- `coexist` starts a different empty profile. Install the original `veista/nilan` version `1.2.28` from the catalog first and leave it unconfigured. Then install the beta by link. The check also verifies that the original component files stayed unchanged.

Start one profile at a time when the tester is present. For the beta, the helper allows up to 60 minutes for onboarding and GitHub authorization. Only when Home Assistant reports a connection does the separate 15-minute install window begin. These are local test timers, not GitHub device-code lifetimes. If GitHub says a code expired, request a fresh code through the same still-running test profile. The original catalog install in `coexist` gets its own 60-minute window and does not require GitHub sign-in.

Record a pass only when the corresponding run prints `PASS`. A tester can post the result in the [beta installation sign-off](https://github.com/hugo-brito/ha-nilan/issues/1) on their own schedule. The tester handles authorization in their own browser; do not put account tokens in the shell or in an issue. Close the disposable profiles and revoke the test grant afterward.

## Rehearse a package upgrade before promotion

Use the [upgrade check](tools/upgrade_smoke.py) with the actual beta and proposed release packages. From the repository root, set `$baseline` and `$candidate` to the absolute paths of their extracted `custom_components/nilan_modbus` directories. Mount the packages read-only, not a Home Assistant configuration or backup:

```powershell
$tools = Join-Path $PWD 'tools'
$tests = Join-Path $PWD 'tests'
podman run --rm --network none --read-only --cap-drop=ALL --security-opt=no-new-privileges `
  --tmpfs /tmp:rw,size=192m -v "${tools}:/qa/tools:ro" -v "${tests}:/qa/tests:ro" `
  -v "${baseline}:/baseline:ro" -v "${candidate}:/candidate:ro" `
  -e PYTHONPATH=/qa/tests -w /tmp --entrypoint python `
  ghcr.io/home-assistant/home-assistant:2026.12.2 -B /qa/tools/upgrade_smoke.py /baseline /candidate
```

Keep the package revisions with the result. A passing local promotion rehearsal is useful evidence about registry identities and automation behavior. It is not a Marketplace download of a public stable release, a restoration of the household installation, or a hardware test. Repeat qualification if the installable package changes.

The read-only **Upgrade rehearsal** GitHub workflow runs the same check without a local setup. Choose a commit with a genuinely newer manifest for release qualification. To test the promotion procedure while the runtime still matches the first beta, select `version_only`: only the runner's temporary copy gets version `0.1.0`. Neither mode creates a tag, a release, or a deployment.

## Production behavior, not a copy of the fork

The running reference system uses a native Modbus YAML package plus a verified-control component. The earlier [CTS400 PR](https://github.com/veista/nilan/pull/223) was a separate implementation. Preserve the reference system's distinctions when deciding what to publish:

- The fan control requests a preset; the level the controller actually runs at is independent telemetry. An FC06 acknowledgement alone does not prove a change took effect.
- Failed or missing reads must not turn into zero, an all-clear alarm, a successful command, or a stale available entity.
- Probe and poll without writing. Do not select or probe other board families or search the network. A manually confirmed board type plus a successful read does not prove the device's identity.
- A new config-entry domain cannot preserve existing history, trigger IDs, or dashboards by magic. Test migration and rollback without deleting old registry entries.
- Public telemetry and supported commands belong here. Private notification routing, automations, dashboard conventions, credentials, IDs and backups do not. Filter-reset pulses, changes to other models and installer writes require separate evidence and must not be inferred from register names.

Future controller support should add a tested board implementation behind the shared Modbus connection. Do not add a generic driver framework or board picker before there is a second verified board.

## Release references

- [Home Assistant shared Modbus units](https://contributors.home-assistant.io/core/internals/modbus/)
- [Packaging a custom integration](https://contributors.home-assistant.io/marketplace/guides/integrations/)
- [Marketplace and HACS validation](https://contributors.home-assistant.io/marketplace/reference/validation/)
- [Publishing GitHub releases](https://contributors.home-assistant.io/marketplace/guides/releases/)
- [Submitting to the catalog](https://contributors.home-assistant.io/marketplace/guides/catalog/)
