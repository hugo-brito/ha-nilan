# Dashboard design

Version 2, 2026-12-26, after two independent reviews. One of them ran a prototype
in Home Assistant 2026.12.3 and 2026.12.2.

## Goal

After adding a CTS400, the owner opens **Settings > Dashboards > Add dashboard**,
picks **Nilan CTS400** and gets a working control panel. No YAML, no entity IDs.

- Nothing on the page is a guess. Requested and reported speed are shown apart.
- The page is quiet when all is well. A banner appears only when something needs doing.
- What can't be undone asks first.

## Why it ships in the integration

HACS doesn't list a dashboard on its own when it only works with one integration by
the same author ([example](https://github.com/hacs/default/pull/16073)). It also means
one install and matching versions. The price: a fix to the page is an integration
update and needs a restart.

## Loading the page

One plain file, `custom_components/nilan_modbus/www/dashboard.js`. No dependencies and
no build step.

- `async_setup` serves it from the integration's own path and passes the address to
  `frontend.add_extra_js_url`, with the manifest version in the address. It runs once,
  for any number of units.
- Any failure there is logged and **never stops the integration**. Ventilation control
  matters more than its page.
- The manifest lists `frontend` and `http` under `after_dependencies`.

| Alternative | Why not |
| --- | --- |
| Register a dashboard resource | Three times the code, uses the storage directly, needs a fallback for YAML resources and leaves a dead entry when the files go. It would load on a Chromecast and right after setup; this needs one page reload |

Browsers keep the file for a month per version, so every published version needs its own
number.

## The strategy

| Element | Job |
| --- | --- |
| `ll-strategy-dashboard-nilan-cts400` | Finds the units, returns one view each |
| `ll-strategy-view-nilan-cts400` | Builds the view of one unit |

Two elements, because Home Assistant then keeps an unchanged page on a reconnect or a
rename instead of building it again.

- A unit is a device with an entity from platform `nilan_modbus`. Entities are found by
  domain and translation key, never by ID or name.
- The view path is `unit-<device id>`. With one unit the view has no title, so Home
  Assistant shows the dashboard's name. With more, it is the device's name, with a
  number added when names match.
- Define elements and the picker entry only once, because the file can be loaded twice.
- `noEditor` is never set: it would hide the options.
- Syntax up to ES2019, because Home Assistant still supports old browsers and doesn't
  convert this file.

### Missing entities

- A card whose entity is missing is left out, and so is a section without cards.
- **Alarms are the exception.** If the alarm status or filter flag is missing, the banner
  says that alarms can't be fully shown.
- An entity that is only unavailable keeps its card. Gauges are the exception: without a reading
  they show a raw error, so a tile or a text takes their place.

### Options

Edited under **Edit dashboard**. Both are optional.

```yaml
type: custom:nilan-cts400
device: 0123456789abcdef
boost:
  script: script.my_boost
  timer: timer.my_boost
  preset: input_select.my_boost_preset
```

- `device` limits the dashboard to one unit.
- `boost` shows a boost that the owner built. The script starts it. The preset is `none`
  when no boost is active, and otherwise the speed to return to (`1`, `2` or `3`).
  Canceling the timer ends it and restores the speed.
- With more than one unit, `boost` needs `device`. For boost on two units, make two
  dashboards.
- Nothing is detected by name. A wrong option shows a message that names the option and
  never repeats its value.

The integration has no boost of its own. A script can't do it safely in a home with other
fans, so it isn't offered as an example.

## The page

| Section | Cards |
| --- | --- |
| Attention, only when needed | Filter change, alarm, or no alarm reading. **I've changed the filters**, confirmed |
| Control | Reported level, set speed, lower, raise, boost if configured, status line, details |
| Airflow temperatures | Outdoor, supply, extract, exhaust |
| Humidity and fans | Humidity, 24-hour average (built-in statistic card), fans, CO2 and VOC if fitted |
| Modes | Season threshold, winter mode, de-icing, bypass, after-heater while it heats |
| Filter and alarm | Days left, alarm, interval, early reset, explanations |
| Temperature history | 24 hours, with a link to the full history |

Rules:

- Alarm status 1 with the filter flag on is shown as the filter reminder. The text adds that
  something else is wrong if the alarm stays on afterwards, because status 1 can also mean
  another alarm.
- Status 1 without the flag says "Checking the alarm" for 90 seconds. The unit is read every
  60 seconds, and the two can change one reading apart.
- An unreadable alarm status is never shown as "OK".
- The gauge caption never derives the reported level from the run setting, or the other way
  round.
- The filter interval has - and + buttons. A tap changes it by one step and changes the days left at
  once, which the text below says. It has no slider, so a swipe can't move it.
- **Set speed**, **Season threshold** and the interval don't open Home Assistant's dialog. On a phone,
  the swipe that closes it also moves its slider.
- **Lower** asks first at speed 1, because it stops the unit. At speeds 2 to 4 it asks for the next
  speed by name: the unit takes a moment to answer, and a double tap would otherwise stop it. The
  price: if someone stopped the unit elsewhere within the last minute, **Lower** starts it again.
- Action tiles define their action once and set `icon_tap_action: none`. On **Set speed**, a tap
  on the icon would otherwise stop the unit.
- The timer tiles block the timer's own dialog, because it can pause the timer.
- The humidity colors show how the unit reacts. Blue: it slows down. Green: it runs as set. Red: it speeds
  up. Yellow: once faster, it stays faster until humidity is below this.
  - Blue is below 30 %, which Nilan documents as the factory setting.
  - Nilan doesn't document what counts as high. On the reference unit it is 10 points above the average of
    the last 24 hours, and it slows down again 5 points above that average or after 60 minutes. These rules
    explain 98 % of 49,000 minutes at speed 2 over five weeks.
  - The average comes from Home Assistant's statistics. Without them there is no yellow or red.
  - The page is generated again every hour to move the colors. Home Assistant only rebuilds it when a whole
    point has changed.
- Texts say only what Nilan documents or what the reference unit showed, and say which.
- Explanations are in cards without templates; otherwise an open one closes on every update.
- State conditions instead of templates where possible.

## Safety

- Names go into plain card fields, never into templates. The IDs in `boost` must match their
  domain and `[a-z0-9_]`.
- No network requests, no storage.
- The page calls only `fan.increase_speed`, `fan.decrease_speed` and `fan.set_percentage`, `button.press` on the reset
  button, `script.turn_on` on the configured script and `timer.cancel` on the configured timer. The speed and number
  tiles use Home Assistant's own controls.
- Anyone who can open the page can control the unit. The README says so.

## Tests

| What | How |
| --- | --- |
| Generated page: one and two units, renamed, every entity missing in turn, options, hostile names, loaded twice, syntax level | Node, no packages |
| Serving: loaded once for two units, new address per version, missing file or frontend function leaves the integration working | The existing Home Assistant tests |
| Real browser, simulated units: every state on 2026.12.3; normal, alarm and unreachable on 2026.12.2; admin and plain user; every control compared with what reached the unit | Playwright |
| Home Assistant changes | A weekly run on `stable` and `beta` that fails in red. It never blocks a release |

## Release

Version 0.3. A beta from the pull request first, tried on the reference unit, then the merge
publishes the stable version.

A push to `main` that changes nothing under `custom_components` publishes nothing.
