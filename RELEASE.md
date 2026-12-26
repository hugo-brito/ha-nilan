# Release gates

The goal is a CTS400 owner installing a tagged release through Home Assistant, seeing trustworthy measurements, and controlling **only the intended unit**. Being listed in search is a later milestone. The user installing from a link need not wait for catalog review.

## What counts as evidence

| Gate | Pass condition | Save |
| --- | --- | --- |
| 1. Independent package | A clean profile loads only `nilan_modbus` from the installed component directory. No CTS602 or original `nilan` installation is required. The license and icon are present in the installed payload. | Source revision, component inventory, and package check |
| 2. Read-only setup | In HA 2026.12.2 a real config flow reaches two simulated units. Input `0xFFCE` displays as -5.0 C, the base unit has no optional air-quality entities, and the simulator records zero writes on setup or polling. | Test run, HA version and image ID |
| 3. Correct controls and recovery | An addressed fan request is read back before starting; a mismatched read-back fails and never starts the unit. Requested and reported speed remain distinct. The connection recovers after an outage, closes after the last unload, and a fresh HA process restores both devices with identical registry IDs. | Board tests and isolated wire/HA test output |
| 4. Installable beta | On the intended public repository, tests, hassfest and HACS validation pass on the same SHA, without ignores. Publish `0.1.0b1` as a GitHub pre-release. A tester installs that tag through **Add from link** into an empty profile; a separate test leaves the original Nilan integration's files unchanged. | Release URL, three check URLs, independent Marketplace install record |
| 5. Real hardware pilot | Owner approves the cutover. Verify a restorable backup and alarm coverage, pause write-capable automations, and disable the old CTS400 polling/control path. Collect 24 hours of read-only measurements and compare with an independent reference as described below. Rehearse rollback and verify the old path reports fresh readings before proceeding. | Private, redacted results and an entity/device mapping |
| 6. First stable release | Put `0.1.0` in the manifest, rerun the gates on the final SHA, and publish a full GitHub Release. Test both a fresh stable install and an upgrade from beta, including an automation reference and unchanged device/entity IDs. | Stable release URL, check URLs and both installation results |
| 7. Catalog discovery | Submit an editable PR to the `integration` list in `hacs/default`. After merge and catalog refresh, a clean profile finds and installs the integration by name **without** a repository link. | Catalog PR and dated install result |

Local test results are not GitHub check results. A matching manifest is not a Marketplace install. Tests on a simulator do not qualify as a hardware pilot, and a Git tag by itself is not a release.

## Automatic stable releases

After a push to `main` passes **Validate**, [Release](.github/workflows/release.yml) bumps the manifest to `major.minor.YYDDD.revision`, tags the bump commit with a `v` prefix, and publishes a full GitHub Release with generated notes. It keeps major and minor from the manifest, uses the UTC year and day of year, and starts the day's revision at `1`. For example, December 16, 2026 starts at `0.1.26350.1`, tagged `v0.1.26350.1`.

A push that changed nothing under `custom_components` since the last stable release publishes nothing. A manual run always publishes.

To publish manually, run **Actions > Release > Run workflow** on `main`; it runs the same validation before bumping. The workflow skips stale commits, changes only the manifest version, and marks its commit `[skip ci]`. The existing `0.1.0` release and beta tags are unchanged. Prerelease versions are not promoted automatically.

## Publish a beta from a pull request

Every merge to `main` that changes the integration is a stable release, so prove a change on real hardware before merging it. Keep the pull request open and publish a beta from it:

1. The pull request sets the next numeric version, for example `0.3.0`.
2. On a throwaway branch, add one commit that changes only the manifest version to `0.3.0b1`. The next beta is `0.3.0b2`: browsers keep the dashboard file for a month per version, so a reused number would show the old page. Never merge that commit: the release job refuses a beta version on `main`.
3. Push the branch. With that branch selected, run **Actions > Validate** and **Actions > Upgrade rehearsal**. Both must pass on this commit; Validate doesn't run on its own outside `main` and pull requests.
4. Tag that commit `v0.3.0b1` and publish it as a GitHub pre-release. Only installations that chose the beta see it. They are offered the stable release later.

Don't merge anything else to `main` while the pull request is open. The version bump would conflict with it.

## Local qualification

The test command in the [README](README.md#development) uses the official HA 2026.12.2 runtime with the public package copied into a new profile. Its TCP test uses real Modbus frames, intentionally acknowledges a write without retaining it, drops the link, then starts a new HA process with the persisted config, device and entity registries. A separate serial test sends RTU frames through a pair of disposable pseudo-terminals at 19200 8E1. Neither test mounts a host serial device or can reach the home network.

The reference hardware and these tests serve different purposes: hardware evidence informs the register map, while the tests qualify this particular package and release tree. Mark a beta as hardware-piloted only after completing gate 5 with that beta.

For the hardware comparison, use the controller's numeric display if fitted. On a buttons-and-LEDs unit, use a passive record of the beta's actual requests and responses, decoded independently using the CTS400 register map. Pair each sample with the same unit, register space, address and HA poll; compare flags and levels exactly, and temperatures after signed conversion and rounding to the displayed precision. Do not start a second poller. LEDs, historical readings and two views of the same HA entity are not numeric references. Keep captures private. If independent readings, evidence of zero pilot writes, or alarm monitoring through loss of telemetry are missing, gate 5 stays open.

### Dashboard in a real browser

The dashboard ships in the integration, so the same release covers both. These checks start Home Assistant and simulated units in Podman, create the dashboard the way an owner does, and compare what every control writes to the unit. They take about a minute, and need the Internet only the first time, for the images.

```sh
sh tests/browser/run.sh                      # every state and control; VERSION picks the Home Assistant version
sh tests/browser/run.sh --subset             # normal, alarm and unreachable only
sh tests/browser/run.sh --screenshots docs   # the pictures in the README, with invented values
```

On Windows, put `wsl -d podman-machine-default` in front. **Validate** runs the full set on the newest supported Home Assistant and the subset on the oldest. Every Monday, [Home Assistant changes](.github/workflows/home-assistant-changes.yml) runs the Python tests and the full set on `stable` and `beta`. A red run there blocks nothing, but means that owners will see the problem soon. GitHub pauses the schedule after 60 days without a commit.

## Verify the published beta through Marketplace

`Verify` below checks only the first beta, `0.1.0b1`. For a newer beta, use the lab's `Start`, enable pre-releases and install that version from the repository page.

### Reusable Podman test installation

Use the [PowerShell lab launcher](tools/marketplace-lab.ps1) from the root of this checkout on the test workstation. It runs a real Home Assistant Container, without a host Python installation. The `clean` lab is at `http://127.0.0.1:18223`; `coexist` uses a different config volume, test password and port (`18224`). Neither uses your home configuration, a hardware device, the Podman socket or a checkout of the integration as its installed code. Setup has **no countdown**. The lab needs outbound Internet access for the real Marketplace.

1. **Start one profile and create its test user.** With PowerShell 7.2+ and Podman running:

   ```powershell
   podman pull ghcr.io/home-assistant/home-assistant:2026.12.2
   .\tools\marketplace-lab.ps1 -Case clean -Action Start
   .\tools\marketplace-lab.ps1 -Case clean -Action Status
   ```

   `Start` uses HA's normal onboarding to create the local `cts400tester` administrator. Subsequent starts authenticate the same user; they do not reset it. A random test-only password is kept as a Podman secret, outside Git and not mounted into the HA server. Alternatively, on the **first** start supply `-InitialPassword (Read-Host 'Choose a test-only HA password' -AsSecureString)` to choose your own 20-128 character printable ASCII test password. Never use your home or GitHub password.

2. **Authorize once per independent lab.** Open the loopback URL in a dedicated browser profile. Sign in as `cts400tester`. To use the generated password, run the following in a private local terminal, paste into the **local HA** password field with **Ctrl+V**, then clear the clipboard. On Windows, `CopyPassword` [excludes this one item from Windows clipboard history and cloud sync](https://learn.microsoft.com/en-us/windows/win32/dataxchg/clipboard-formats#cloud-clipboard-and-clipboard-history-formats); your settings stay unchanged. It will not appear in **Win+V**. On other platforms, disable clipboard history and sync before copying. Other applications can still read the current clipboard, so do not use an untrusted clipboard manager or a shared desktop.

   ```powershell
   .\tools\marketplace-lab.ps1 -Case clean -Action CopyPassword
   # After pasting into the local HA form:
   Set-Clipboard -Value ''
   ```

   Review the Marketplace warning yourself. In the **same signed-in tab**, open the repository shortcut for the lab you started: [clean (port 18223)](http://127.0.0.1:18223/marketplace/repository?owner=hugo-brito&repository=ha-nilan&category=integration) or [coexist (port 18224)](http://127.0.0.1:18224/marketplace/repository?owner=hugo-brito&repository=ha-nilan&category=integration). If the warning took you to the catalog, open the shortcut again. HA 2026.12.2 hides **Reconfigure** on the system-created Marketplace entry; you do not need that menu.

   If GitHub is not connected, the shortcut opens **Connect GitHub**. Click **Continue** to see a fresh code in HA. Leave that dialog open and complete the [official GitHub device flow](https://www.home-assistant.io/integrations/marketplace/#connecting-your-github-account) on GitHub with your **test account**. If HA offers **Add repository** after connecting, cancel it for now. A local HA login and a GitHub connection are separate. Do not import a PAT, copy authorization files between labs, or accept a warning by editing HA storage. Leave both packages **uninstalled** and the beta **unadded** until `Verify`.

3. **Verify the real installation.** `Status` tests an actual login and reports `WarningAccepted` and `GitHubConnected`, not passwords or tokens. Once both are true:

   ```powershell
   .\tools\marketplace-lab.ps1 -Case clean -Action Verify
   ```

   `Verify` restarts only the lab on the same volume and URL and runs the existing checker in the foreground. Refresh the same browser tab if necessary. Use **Add from link** for `hugo-brito/ha-nilan`, enable pre-releases, and install `0.1.0b1`. Do **not** configure a device: the checker configures and reads its own loopback simulator and checks the actual installed files. Only `PASS:` is success. For `coexist`, repeat with `-Case coexist`: in verification mode install `veista/nilan` `1.2.28` first, leave it unconfigured, then add and install the beta.

4. **Stop and resume.** `.\tools\marketplace-lab.ps1 -Case clean -Action Stop` stops the server, not the test account or its volume. `Start` brings it back. The two profiles can retain their own legitimately approved connections across restarts. A revoked grant must be authorized again. Before repeating an install test, use the lab's normal HA UI to remove the test config entry, uninstall the packages under test and remove the beta from **Added from links**. The checker refuses a dirty baseline; it never deletes a profile to make a run pass.

The labeled Podman volume contains private **test** configuration (including any GitHub grant HA stores); the labeled secret contains only that profile's **HA** password. Do not publish, cache or copy the volume as a fixture. Protect the Podman machine as you would any development account. Revoke the grant in GitHub before retiring a lab. Nothing in `Stop` or `Verify` deletes a volume or resets credentials. If you deliberately want to discard a stopped clean lab, the two exact resources are `ha-nilan-marketplace-lab-clean-config` (volume) and `ha-nilan-marketplace-lab-clean-owner` (secret); removing them loses that test account. See [Home Assistant Container](https://www.home-assistant.io/installation/linux/#install-home-assistant-container) for the underlying installation type.

### Single-use alternative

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

The read-only **Upgrade rehearsal** GitHub workflow runs the same check without a local setup. Choose the published tag to upgrade from and the Home Assistant version. New entities are fine; a missing or changed one fails the check. It creates no tag, release or deployment.

## Production behavior, not a copy of the fork

The running reference system uses a native Modbus YAML package plus a verified-control component. The earlier [CTS400 PR](https://github.com/veista/nilan/pull/223) was a separate implementation. Preserve the reference system's distinctions when deciding what to publish:

- The fan control requests a preset; the level the controller actually runs at is independent telemetry. An FC06 acknowledgement alone does not prove a change took effect.
- Failed or missing reads must not turn into zero, an all-clear alarm, a successful command, or a stale available entity.
- Probe and poll without writing. Do not select or probe other board families or search the network. A manually confirmed board type plus a successful read does not prove the device's identity.
- A new config-entry domain cannot preserve existing history, trigger IDs, or dashboards by magic. Test migration and rollback without deleting old registry entries.
- Public telemetry, supported commands and a dashboard for them belong here. Private notification routing, automations, boost scripts, credentials, IDs and backups do not. Changes to other models and installer writes require separate evidence and must not be inferred from register names. The filter reset (H51) was confirmed on the reference unit first.

Future controller support should add a tested board implementation behind the shared Modbus connection. Do not add a generic driver framework or board picker before there is a second verified board.

## Release references

- [Home Assistant shared Modbus units](https://contributors.home-assistant.io/core/internals/modbus/)
- [Packaging a custom integration](https://contributors.home-assistant.io/marketplace/guides/integrations/)
- [Marketplace and HACS validation](https://contributors.home-assistant.io/marketplace/reference/validation/)
- [Publishing GitHub releases](https://contributors.home-assistant.io/marketplace/guides/releases/)
- [Submitting to the catalog](https://contributors.home-assistant.io/marketplace/guides/catalog/)
