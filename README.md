# CompWell.se Water & Temperature

Track daily hot and cold water use, costs and indoor temperature from CompWell.se in Home Assistant, with Energy dashboard support.

This unofficial, read-only integration uses the Swedish resident portal. It requires Home Assistant Core 2026.10.4 or later and Recorder. Readings are daily and can lag by a day or more.

## Install with Marketplace (Core 2026.11 and later)

1. Open **Settings → Marketplace** and select **Add from link**.
2. Paste `https://github.com/pasan-h/compwell-se-water` and select **Add**. Connect GitHub if prompted.
3. Install the integration and restart Home Assistant if requested.
4. Open **Settings → Devices & services → Add integration** and search for **CompWell.se**.

## Install with standalone HACS (Core 2026.10.4)

1. Open HACS and select **Custom repositories** from the menu.
2. Add `https://github.com/pasan-h/compwell-se-water` with type **Integration**.
3. Find **CompWell.se Water & Temperature**, select **Download** and restart Home Assistant.
4. Open **Settings → Devices & services → Add integration** and search for **CompWell.se**.

For manual installation, copy `custom_components/compwell` to the Home Assistant configuration directory under `custom_components/`, restart and follow step 4.

## Sign in

Enter these three values in Home Assistant. No YAML configuration is required.

| Step | Field | What to enter |
| --- | --- | --- |
| 1 | Fastighet | The property name used on CompWell.se |
| 2 | Username | Apartment number and door number joined by a hyphen |
| 2 | Password | Your separate portal password |

Authentication happens during the first refresh. Home Assistant stores these values in the config entry. Protect the configuration directory and its backups. The integration keeps cookies in memory and stores readings and cooldown times separately in Home Assistant storage.

If sign-in fails, automatic logins stop. Use the reauthentication prompt to correct the password. For an incorrect property or apartment, remove the entry and add it again. Removing an entry deletes its local reading cache. Recorder history has its own lifecycle.

## What gets measured

- Cold, hot and combined water in litres. Each has a cumulative counter, month-to-date consumption, yesterday's consumption and an estimated monthly cost in SEK. Cumulative counters start with the earliest downloaded daily readings. They are not physical meter registers.
- Two prices in SEK/m³ from the monthly report. Estimated costs round each volume to 0.01 m³ before applying the latest available rate. Billing adjustments or tariff changes can cause differences.
- Yesterday's Room 1 temperature in °C and the last reported dates for water and temperature. Missing daily observations stay unavailable. A real zero is retained. There is no live or outdoor sensor.
- Current-month values include only days reported so far. A gap can reduce totals until CompWell publishes the missing rows.

## History and dashboard

The integration imports daily water and indoor temperature from the current and previous calendar months. It separately imports completed months from the monthly summary, when available. Monthly history includes hot and cold volumes, their reported costs and indoor temperature. Recovery after longer outages is limited to the periods CompWell still offers.

Recorder statistics use the prefix compwell: followed by the entry ID and measurement. Each daily observation is assigned to 23:00 Europe/Stockholm on its source date. Monthly observations use the last day of the month. That timestamp represents the reporting period. Actual usage times are unknown. Water and cost series use running sums with an initial zero reference. Temperature points use the reported value. Repeated imports replace the same timestamps.

For the Energy dashboard, use the daily water statistics for source-dated history or the total water sensor for consumption recorded from setup onward. Choose either combined water or the two individual supplies. Adding both, or adding monthly statistics alongside daily statistics, counts consumption twice.

## Network behavior

| When | Report requests |
| --- | --- |
| First setup and new calendar month | Two current reports, two previous-month form submissions and one monthly summary |
| Normal successful daily update | Two current reports |
| Restart during a successful 24-hour cache window | None |

The coordinator checks the local cache hourly. Each successful fetch starts a 24-hour cooldown. Login normally adds one GET and two form submissions plus any redirects. Expired sessions can also require a redirected request. Requests are serialized and spaced at least two seconds apart. No previous-day, chart or outdoor requests are made.

Transient failures back off for 6, 12 and then 24 hours. HTTP 403, 429 and 503 pause updates for at least 24 hours, respecting longer numeric Retry-After values. A malformed monthly summary leaves the daily readings usable and postpones the next summary attempt for a week.

## Local checks

Run from the project root using Python 3.14 and uv.

    uv run --with beautifulsoup4==4.15.0 --with aiohttp==3.13.3 --with tzdata==2025.3 python -B -m unittest discover -s tests -v
    uvx ruff@0.14.10 check .

The tests use synthetic HTML, mocked transport and an in-memory coordinator harness. No resident credentials or network calls are required by the tests themselves.

## Home Assistant runtime test

Run `./tests/run-ha.ps1` from PowerShell with local Docker, or pass `-DockerHost <SSH-alias>` to use a trusted Linux Docker host. Docker downloads the pinned image if missing. The disposable container has no external network, no published ports and no host mounts. It receives the component and two test modules over standard input. The Docker image remains cached.

The test exercises the config flow, 17 sensor states, nine imported statistics, daily water changes, four Energy configurations and a cached integration reload. It uses the actual Energy preferences manager and validator. It does not automate the dashboard UI. The test limits discovery to loopback, supplies synthetic HTTP responses and triggers Recorder's statistics cycle directly.

For ongoing cost tracking, configure two water sources. Pair Cold water total with Cold water price and Hot water total with Hot water price. Energy converts litres to cubic metres for pricing. Wait for Recorder's first statistics cycle before selecting the sensors. The imported daily water series are an alternative for source-dated history. External statistics cannot use the same live price entity option.

## Privacy

Never include your property, apartment number, password, cookies, raw reports or Home Assistant storage files in issues. Use synthetic values when reporting a problem.
