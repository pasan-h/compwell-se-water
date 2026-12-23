"""Derive current entities and source-dated statistics without network access."""

from calendar import monthrange
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from itertools import groupby
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Stockholm")


def scheduled_after(last_success, refresh_time):
    """Next Stockholm day. Use the first occurrence of an ambiguous time.

    A nonexistent spring time moves forward by the DST gap.
    """
    tomorrow = datetime.fromtimestamp(last_success, ZONE).date() + timedelta(days=1)
    return datetime.combine(
        tomorrow, time.fromisoformat(refresh_time), ZONE
    ).timestamp()


def cost(litres, rate):
    if litres is None or rate is None:
        return None
    cubic = (Decimal(str(litres)) / 1000).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return float((cubic * Decimal(str(rate))).quantize(Decimal("0.01"), ROUND_HALF_UP))


def values(cache, today):
    water = cache["water"]
    temp = cache["temperature"]
    yesterday = (today - timedelta(days=1)).isoformat()
    result = {}
    for key, series in (("water_date", water), ("temperature_date", temp)):
        dates = [d for d in series if d <= yesterday]
        result[key] = date.fromisoformat(max(dates)) if dates else None
    result["temperature"] = temp.get(yesterday, [None])[0]
    month = today.isoformat()[:7]
    for i, key in enumerate(("cold", "hot")):
        rate = cache.get("rates", [None, None])[i]
        result[key + "_rate"] = rate
        result[key + "_yesterday"] = water.get(yesterday, [None, None])[i]
        for suffix, prefix in (("_total", ""), ("_month", month)):
            readings = [
                row[i]
                for d, row in water.items()
                if d <= yesterday and d.startswith(prefix)
            ]
            result[key + suffix] = sum(readings) if readings else None
        result[key + "_cost"] = cost(result[key + "_month"], rate)
    for suffix in ("_yesterday", "_month", "_total", "_cost"):
        a, b = result["cold" + suffix], result["hot" + suffix]
        result["water" + suffix] = None if a is None or b is None else round(a + b, 2)
    return result


def daily_costs(cache, today):
    """Return daily SEK increments, rounding cumulative amounts only once."""
    result = {}
    current = today.replace(day=1).isoformat()
    readings = sorted(
        (d, row) for d, row in cache.get("water", {}).items() if d < today.isoformat()
    )
    for month, group in groupby(readings, key=lambda item: item[0][:7] + "-01"):
        days = list(group)
        rates = cache.get("monthly_rates", {}).get(month, [None, None])
        if month == cache.get("rates_month", current):
            rates = cache.get("rates", rates)
        # A summary captured during the month may still be provisional.
        summary = (
            cache.get("history", {}).get(month)
            if month < min(current, cache.get("rates_month", current))
            else None
        )
        first = date.fromisoformat(month)
        complete = len(days) == monthrange(first.year, first.month)[1]
        for i, rate in enumerate(rates):
            total = sum(int(row[i]) for _, row in days)
            if not total:
                for stamp, _ in days:
                    result.setdefault(stamp, [None, None])[i] = Decimal(0)
                continue
            billed = None
            if (
                complete
                and summary
                and summary[i] is not None
                and abs(Decimal(str(summary[i])) * 1000 - total) <= 5
                and summary[i + 2] is not None
                and summary[i + 2] >= 0
            ):
                billed = Decimal(str(summary[i + 2]))
            if billed is None and (rate is None or rate < 0):
                continue
            litres = 0
            previous = Decimal(0)
            for stamp, row in days:
                litres += int(row[i])
                if billed is not None:
                    amount = (billed * litres / total).quantize(
                        Decimal("0.01"), ROUND_HALF_UP
                    )
                else:
                    amount = Decimal(str(cost(litres, rate)))
                result.setdefault(stamp, [None, None])[i] = amount - previous
                previous = amount
    return result


def monthly_fill(cache, today):
    """Return monthly totals for completed months that have no daily readings."""
    current = today.replace(day=1).isoformat()
    # A summary captured during a month may still be provisional for that month.
    limit = min(current, cache.get("rates_month", current))
    covered = {stamp[:7] for stamp in cache.get("water", {})}
    result = {key: {} for key in ("cold", "hot", "water", "cold_cost", "hot_cost")}
    for stamp, row in cache.get("history", {}).items():
        if stamp >= limit or stamp[:7] in covered:
            continue
        first = date.fromisoformat(stamp)
        end = first.replace(day=monthrange(first.year, first.month)[1]).isoformat()
        amounts = [None if v is None or v < 0 else Decimal(str(v)) for v in row[:4]]
        for i, key in enumerate(("cold", "hot")):
            if amounts[i] is not None:
                result[key][end] = amounts[i] * 1000
            if amounts[i + 2] is not None:
                result[key + "_cost"][end] = amounts[i + 2]
        if amounts[0] is not None and amounts[1] is not None:
            result["water"][end] = (amounts[0] + amounts[1]) * 1000
    return result


def series(cache, today):
    """Separate daily and monthly series. One observation per reported period.

    Months without daily readings appear in the daily water and cost series as
    one month-end observation.
    """
    filled = monthly_fill(cache, today)
    cache = {**cache, "daily_costs": daily_costs(cache, today)}
    for source, keys in (
        ("water", ("cold", "hot", "water")),
        ("daily_costs", ("cold_cost", "hot_cost")),
        ("temperature", ("temperature",)),
        (
            "history",
            (
                "monthly_cold",
                "monthly_hot",
                "monthly_cold_cost",
                "monthly_hot_cost",
                "monthly_temperature",
            ),
        ),
    ):
        for index, key in enumerate(keys):
            points = []
            extra = filled.get(key, {})
            running = Decimal(0)
            readings = {
                stamp: sum(row) if key == "water" else row[index]
                for stamp, row in cache.get(source, {}).items()
            }
            first_daily = min(
                (stamp for stamp, value in readings.items() if value is not None),
                default=None,
            )
            for stamp, value in sorted({**readings, **extra}.items()):
                day = date.fromisoformat(stamp)
                if source == "history":
                    day = day.replace(day=monthrange(day.year, day.month)[1])
                if day >= today:
                    continue
                if value is None:
                    continue
                start = datetime.combine(day, time(23), ZONE)
                if key.endswith("temperature"):
                    points.append(dict(start=start, mean=value, mean_weight=1.0))
                else:
                    # Also rewrite the reference before the first daily reading,
                    # which was recorded as zero before earlier months existed.
                    if not points or (extra and stamp == first_daily):
                        total = float(running)
                        points.append(
                            dict(
                                start=start - timedelta(hours=1), state=total, sum=total
                            )
                        )
                    running += Decimal(str(value))
                    points.append(
                        dict(start=start, state=float(running), sum=float(running))
                    )
            if points:
                yield key, points
