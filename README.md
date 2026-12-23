# CompWell.se Water & Temperature

Track daily hot and cold water use, costs and indoor temperature from CompWell.se in Home Assistant, with Energy dashboard support.

This unofficial, read-only integration uses the Swedish resident portal. It requires Home Assistant Core 2026.10.4 or later and Recorder. Readings are daily and can lag by a day or more.

![Daily hot and cold water use on the Home Assistant Energy dashboard](https://raw.githubusercontent.com/pasan-h/compwell-se-water/main/docs/images/energy-water.jpg)

*Screenshots show test data.*

## Install with Marketplace (Core 2026.11 and later)

1. Open **Settings → Marketplace** and select **Add from link**.
2. Paste `https://github.com/pasan-h/compwell-se-water` and select **Add**. Connect GitHub if prompted.
3. Install the integration and restart Home Assistant if requested.
4. Open **Settings → Devices & services → Add integration** and search for **CompWell.se**.

## Manual installation

Copy `custom_components/compwell` to the Home Assistant configuration directory under `custom_components/`, restart and follow step 4.

## Sign in

Enter these three values in Home Assistant. No YAML configuration is required.

| Step | Field | What to enter |
| --- | --- | --- |
| 1 | Fastighet | The property name used on CompWell.se |
| 2 | Username | Apartment number and door number joined by a hyphen |
| 2 | Password | Your separate portal password |

Authentication happens during the first refresh. Home Assistant stores these values in the config entry. Protect the configuration directory and its backups. The integration keeps cookies in memory and stores readings and cooldown times separately in Home Assistant storage.

<img src="https://raw.githubusercontent.com/pasan-h/compwell-se-water/main/docs/images/setup-property.jpg" alt="Setup step 1: property name" width="420">
<img src="https://raw.githubusercontent.com/pasan-h/compwell-se-water/main/docs/images/setup-sign-in.jpg" alt="Setup step 2: apartment username and password" width="420">

If sign-in fails, automatic logins stop. Use the reauthentication prompt to correct the password. For an incorrect property or apartment, remove the entry and add it again. Removing an entry deletes its local reading cache. Recorder history has its own lifecycle.

## What gets measured

- Cold, hot and combined water in litres. Each has a cumulative counter, month-to-date consumption, yesterday's consumption and an estimated monthly cost in SEK. Cumulative counters start with the earliest downloaded daily readings. They are not physical meter registers.
- Two prices in SEK/m³ from the monthly report. Estimated costs round each volume to 0.01 m³ before applying the latest available rate. Billing adjustments or tariff changes can cause differences.
- Yesterday's Room 1 temperature in °C and the last reported dates for water and temperature. Missing daily observations stay unavailable. A real zero is retained. There is no live or outdoor sensor.
- Current-month values include only days reported so far. A gap can reduce totals until CompWell publishes the missing rows.

<img src="https://raw.githubusercontent.com/pasan-h/compwell-se-water/main/docs/images/sensors.jpg" alt="Water, cost, price and temperature sensors on the CompWell device" width="355">

## History and dashboard

The integration imports daily water and indoor temperature from the current and previous calendar months. It separately imports completed months from the monthly summary, when available. Monthly history includes hot and cold volumes, their reported costs and indoor temperature. Recovery after longer outages is limited to the periods CompWell still offers.

Recorder statistics use the prefix compwell: followed by the entry ID and measurement. Each daily observation is assigned to 23:00 Europe/Stockholm on its source date. Monthly observations use the last day of the month. That timestamp represents the reporting period. Actual usage times are unknown. Water and cost series use running sums with an initial zero reference. Temperature points use the reported value. Repeated imports replace the same timestamps.

### Energy dashboard setup and upgrade from 0.1.0

After updating and restarting Home Assistant, open **Settings → Energy → Water**. Replace any previous CompWell sources with these two pairs. For each supply, select **Use an entity tracking the total costs** and choose the matching daily statistic.

| Water consumption | Total costs |
| --- | --- |
| CompWell cold | CompWell cold cost |
| CompWell hot | CompWell hot cost |

These are Recorder statistics with IDs starting with `compwell:`. Leave out the combined water source to avoid double counting. The monthly cost statistics only contain completed months. Existing Energy settings are unchanged during an upgrade.

Version 0.2.0 builds daily costs from cached readings on startup. The current month's estimate uses the change in rounded month-to-date cost. For a complete past month whose daily litres match the reported volume within 5 L, the integration distributes the reported cost in proportion to usage and rounds cumulative amounts to the nearest öre. Daily amounts are estimates. For incomplete or mismatched months it uses a tariff saved for that month when available. Without a matching tariff or usable summary, unpriced usage is left out of cost history. Months with only a monthly summary have no daily breakdown.

Since version 0.3.1, each completed month that has a monthly summary but no daily readings also appears in the daily water and cost statistics, as one value on the last day of the month with the reported volume and cost. The Energy dashboard's year views therefore show earlier months and longer outages. Viewing such a month shows a single bar. Months with any daily readings are left as they are. Adding earlier months raises the cumulative sums of later readings. Their daily amounts stay the same.

For tracking from installation onward, you can instead pair Cold water total with Cold water price and Hot water total with Hot water price. Energy converts litres to cubic metres for pricing. Wait for Recorder's first statistics cycle before selecting the sensors.

## Daily refresh and diagnostics (0.3.0)

The default refresh time is **08:00 Europe/Stockholm**. To change it, go to **Settings → Devices & services → CompWell.se Water & Temperature → Configure**. The time follows Swedish daylight saving time regardless of Home Assistant's time zone. A skipped 02:30 runs at 03:30 in spring. A repeated 02:30 runs once at the first occurrence in autumn.

First setup fetches immediately. After a successful sync, the next scheduled day is the following Stockholm calendar day. When Home Assistant starts after a missed refresh it catches up once. Changing the time recalculates the next scheduled refresh, including an immediate catch-up if overdue. Pending retries keep their deadlines. Upgrades derive the last successful sync from the existing cache. Energy settings and statistic IDs stay unchanged.

The CompWell device includes four diagnostic sensors. Home Assistant displays timestamps in your selected time zone.

| Sensor | Meaning |
| --- | --- |
| Last successful sync | When the last successful report refresh finished. The reading dates can be earlier. |
| Next refresh | Scheduled refresh or pending retry time |
| Connection status | Last refresh result. `connected` indicates success, `retry_pending` a temporary failure, `rate_limited` a server cooldown and `authentication_required` a rejected login. No separate connection probes are sent. |
| Consecutive failures | Failed refresh attempts since the last success. Local cache checks do not increment the count. |

## Network behavior

| When | Report requests |
| --- | --- |
| First setup and new calendar month | Two current reports, two previous-month form submissions and one monthly summary |
| Normal successful daily update | Two current reports |
| Restart before the scheduled refresh or retry | None |

The coordinator checks the local cache hourly or sooner when a refresh is due. Login normally adds one GET and two form submissions plus any redirects. Expired sessions can also require a redirected request. Requests are serialized and spaced at least two seconds apart. No previous-day, chart or outdoor requests are made.

Transient failures back off for 6, 12 and then 24 hours. Cached readings remain available where applicable during retries. HTTP 403, 429 and 503 pause updates for at least 24 hours, respecting longer numeric Retry-After values. A malformed monthly summary leaves the daily readings usable and postpones the next summary attempt for a week.

## Local checks

Run from the project root using Python 3.14 and uv.

    uv run --with beautifulsoup4==4.15.0 --with aiohttp==3.13.3 --with tzdata==2025.3 python -B -m unittest discover -s tests -v
    uvx ruff@0.14.10 check .

The tests use synthetic HTML, mocked transport and an in-memory coordinator harness. No resident credentials or network calls are required by the tests themselves.

## Home Assistant runtime test

Run `./tests/run-ha.ps1` from PowerShell with local Docker, or pass `-DockerHost <SSH-alias>` to use a trusted Linux Docker host. Docker downloads the pinned image if missing. The disposable container has no external network, no published ports and no host mounts. It receives the component and two test modules over standard input. The Docker image remains cached.

The test exercises the config and options flows, 21 sensor states, a cached upgrade from nine to eleven statistics, daily water and cost changes, four Energy configurations, timeout recovery and rate limiting across reloads. It uses the actual Energy preferences manager and validator. It does not automate the dashboard UI. The test limits discovery to loopback, supplies synthetic HTTP responses and triggers Recorder's statistics cycle directly.

## Privacy

Never include your property, apartment number, password, cookies, raw reports or Home Assistant storage files in issues. Use synthetic values when reporting a problem.
