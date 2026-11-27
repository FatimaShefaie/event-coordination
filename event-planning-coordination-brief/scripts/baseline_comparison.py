"""Build the October 17 human-review comparison from this run's records."""

import re
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

EVENT = date(2026, 10, 17)
SHARED = ("Q-001", "Q-005", "Q-006", "Q-009", "Q-010")
ALLOWANCES = ("communications", "contingency")


def record(sheets, field, key):
    matches = [row for row in sheets.get(field, []) if row[field] == key]
    if len(matches) != 1:
        raise ValueError(f"{key} is missing or ambiguous")
    return matches[0]


def number(row, field):
    value = int(row[field])
    if value < 0:
        raise ValueError(f"negative {field}")
    return value


def observed(pattern, content):
    match = re.search(pattern, content, re.I)
    if match is None:
        raise ValueError("required Notion evidence is unavailable or its wording changed")
    return match


def check_venue_window(sheets, venue):
    """Use the intersection of the calendar hold and documented venue allocation."""
    taipei = ZoneInfo("Asia/Taipei")
    label = "Full venue window covers setup, event and teardown"
    source = "Calendar Constraints CAL-001/CAL-003/CAL-008 and Venue coordination record."
    try:
        def window(key):
            row = record(sheets, "constraint_id", key)
            start, end = (datetime.fromisoformat(row[field]) for field in ("start_at", "end_at"))
            if start.tzinfo is None or end.tzinfo is None or start >= end:
                raise ValueError(f"Invalid time window in {key}")
            if start.astimezone(taipei).date() != EVENT or end.astimezone(taipei).date() != EVENT:
                raise ValueError(f"{key} is outside the October 17 comparison")
            return start.astimezone(taipei), end.astimezone(taipei)

        event_start, event_end = window("CAL-001")
        hold_start, hold_end = window("CAL-003")
        teardown_start, teardown_end = window("CAL-008")
        allocation = observed(r"covers [^.]+?, (\d{2}:\d{2})[–-](\d{2}:\d{2})", venue)
        allocation_start, allocation_end = (
            datetime.combine(EVENT, time.fromisoformat(value), taipei) for value in allocation.groups()
        )
        required_setup = datetime.combine(EVENT, time(7, 30), taipei)
        actual_start = max(hold_start, allocation_start)
        actual_end = min(hold_end, allocation_end)
        gaps = []
        if actual_start > required_setup:
            minutes = int((actual_start - required_setup).total_seconds() // 60)
            gaps.append(f"Hall opens at {actual_start:%H:%M}, leaving {minutes} minutes of required setup uncovered")
        if actual_end < teardown_end:
            uncovered_start = max(teardown_start, actual_end)
            minutes = int((teardown_end - uncovered_start).total_seconds() // 60)
            gaps.append(f"Hall closes at {actual_end:%H:%M}, leaving {minutes} minutes of required teardown uncovered before {teardown_end:%H:%M}")
        if not required_setup < event_start < event_end <= teardown_start:
            gaps.append("Event and teardown windows conflict")
        detail = "; ".join(gaps)
        return {"check": label, "result": "FAIL" if gaps else "PASS", "source": source, "detail": detail}
    except (ValueError, KeyError, TypeError) as error:
        return {"check": label, "result": "UNVERIFIED", "source": source, "detail": str(error)}


def write_comparison(run_dir, sheets, scenario_headcount=None):
    def notion(name):
        path = run_dir / f"{name}.txt"
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    brief = notion("event-brief")
    venue = notion("venue-coordination-record")
    venue_check = check_venue_window(sheets, venue)
    lines = ["# October 17 Fellowship Demo Day — draft comparison", "",
             "Human review only. The venue record describes exercise conditions.",
             "Amounts are TWD. Budget margins use listed quotes; extra catering fees are unverified.", ""]
    if scenario_headcount is not None:
        lines[0] = f"# TEST SCENARIO — October 17 Fellowship Demo Day — {scenario_headcount} people"
        lines.extend([
            "The scenario input is the total planning headcount. The source baseline remains visible.",
            "Listed quote amounts are references. Changed-headcount pricing is unverified.", "",
        ])
    verification = {}
    option_results = []
    checks = []

    def lookup(field, key):
        return record(sheets, field, key)

    def signal(key, meaning, unit="people"):
        row = lookup("signal_id", key)
        if (row["signal"], row["unit"]) != (meaning, unit):
            raise ValueError(f"{key} has an unexpected meaning or unit")
        return number(row, "value")

    def headcount():
        meanings = ("registered_attendees", "registered_attendees", "required_on_site",
                    "required_on_site", "expected_attendees")
        return sum(signal(f"SIG-{index:03}", meaning)
                   for index, meaning in enumerate(meanings, start=1))

    def sensitivity():
        return headcount() + signal("SIG-007", "mobility_companions")

    def attempt(operation):
        try:
            return operation()
        except (ValueError, KeyError, TypeError):
            return None

    def check(label, condition, evidence, provisional=False):
        try:
            result = "PASS" if condition() else "FAIL"
        except (ValueError, KeyError, TypeError) as error:
            result = f"UNVERIFIED ({error})"
        checks.append({"check": label, "result": result, "source": evidence})
        suffix = " (exercise evidence)" if provisional and result == "PASS" else ""
        lines.append(f"- **{result}{suffix}** · {label}. {evidence}")

    def clock():
        value = observed(r"case clock: (\d+ \w+ \d{4})", venue)[1]
        return datetime.strptime(value, "%d %B %Y").date()

    def ceiling():
        return int(observed(r"planning ceiling is TWD ([\d,]+)", brief)[1].replace(",", ""))

    def money(value):
        return "unverified" if value is None else f"{value:,}"

    base = attempt(headcount)
    high = attempt(sensitivity)
    verification["Planning headcount"] = (base, 245)
    lines += [f"Planning headcount **{money(base)}** (Attendee Signals SIG-001–SIG-005).",
              f"Companion sensitivity **{money(high)}** (SIG-007 if additional).", ""]

    if scenario_headcount is not None:
        lines.append(f"**Test scenario input: {scenario_headcount} people.**")

    for name, catering in (("Green Table", "Q-003"), ("City Pantry", "Q-004")):
        checks = []
        quotes = (SHARED[0], catering, *SHARED[1:])

        def quote(key):
            return lookup("quote_id", key)

        def price(key):
            return number(quote(key), "quote_amount_twd")

        def cap(key):
            return number(quote(key), "capacity")

        def budget(category, field):
            return number(lookup("category", category), field)

        categories = {
            "venue": ("Q-001",), "catering": (catering,),
            "accessibility": ("Q-005", "Q-010"), "production": ("Q-006",),
            "security": ("Q-009",), "communications": (), "contingency": (),
        }

        def spend(category, keys):
            if category in ALLOWANCES:
                return budget(category, "planned_amount_twd")
            if any(quote(key)["category"] != category for key in keys):
                raise ValueError(f"quote category mismatch for {category}")
            return sum(price(key) for key in keys)

        quoted = attempt(lambda: sum(price(key) for key in quotes))
        total = attempt(lambda: sum(spend(category, keys) for category, keys in categories.items()))
        margin = attempt(lambda: ceiling() - total)
        verification[name + " planning total"] = (total, 494000 if catering == "Q-003" else 512000)
        lines += [f"## 4F Plenary Hall + {name}", "",
                  "| Vendor Quotes ID | Listed cost |", "|---|---:|"]
        for key in quotes:
            lines.append(f"| {key} | {money(attempt(lambda: price(key)))} |")
        if scenario_headcount is not None:
            lines += ["",
                      f"**Reference amounts only:** listed quotes {money(quoted)}; "
                      f"communications allowance {money(attempt(lambda: spend('communications', ())))}; "
                      f"contingency allowance {money(attempt(lambda: spend('contingency', ())))}.",
                      "", "Scenario planning total and budget margins: **UNVERIFIED**. "
                      "The register gives a listed amount and capacity for each quote. "
                      "Confirm catering pricing and dietary quantities at the scenario headcount.", ""]
        else:
            lines += ["", f"**Listed quotes {money(quoted)} · Planning total {money(total)} · "
                  f"Event ceiling {money(attempt(ceiling))} · Event margin {money(margin)}**",
                  "", "| Budget category key | Amount | Planned | vs plan | Approval limit | Left | Owner |",
                  "|---|---:|---:|---:|---:|---:|---|"]
        category_results = []
        for category, keys in (categories.items() if scenario_headcount is None else ()):
            amount = attempt(lambda: spend(category, keys))
            planned = attempt(lambda: budget(category, "planned_amount_twd"))
            limit = attempt(lambda: budget(category, "approval_limit_twd"))
            owner = attempt(lambda: lookup("category", category)["owner"]) or "unverified"
            category_results.append({
                "category": category, "amount_twd": amount, "planned_twd": planned,
                "approval_limit_twd": limit, "versus_plan_twd": attempt(lambda: amount - planned),
                "remaining_twd": attempt(lambda: limit - amount), "owner": owner,
            })
            suffix = " (allowance)" if category in ALLOWANCES else ""
            lines.append(f"| {category}{suffix} | {money(amount)} | {money(planned)} | "
                         f"{money(attempt(lambda: amount - planned))} | {money(limit)} | "
                         f"{money(attempt(lambda: limit - amount))} | {owner} |")

        lines += ["", "### Required checks", ""]
        for key in ("Q-001", catering):
            capacity_cases = (("baseline", headcount), ("companion sensitivity", sensitivity))
            if scenario_headcount is not None:
                capacity_cases = (("test scenario", lambda: scenario_headcount),)
            for label, count in capacity_cases:
                remaining = attempt(lambda: cap(key) - count())
                check(f"{key} {label} capacity, margin {money(remaining)}",
                      lambda: cap(key) >= count(), "Vendor Quotes and Attendee Signals.")
        if scenario_headcount == 261:
            verification["Hall capacity margin"] = (attempt(lambda: cap("Q-001") - scenario_headcount), 239)
            verification[name + " capacity margin"] = (
                attempt(lambda: cap(catering) - scenario_headcount), -1 if catering == "Q-003" else 39
            )
        if scenario_headcount is None:
            check("Budget ceiling before unconfirmed fees", lambda: total <= ceiling(),
                  "Event brief and Budget category rows.")
            for category, keys in categories.items():
                check(f"{category} approval limit", lambda: spend(category, keys) <= budget(
                      category, "approval_limit_twd"), f"Budget category {category}.")
        else:
            verification.pop(name + " planning total")
            remaining = attempt(lambda: cap(catering) - scenario_headcount)
            if remaining is not None and remaining < 0:
                lines.append(f"- **FAIL** · {catering} does not support the scenario headcount. "
                             "A revised quote with sufficient capacity is required.")
            else:
                lines.append(f"- **UNVERIFIED** · {catering} price at the scenario headcount. "
                             "The capacity field describes service coverage. The register does not "
                             "state how the listed price changes with headcount.")
        for key in quotes:
            def available():
                row = quote(key)
                if row["status"] not in {"held", "available", "unavailable"}:
                    raise ValueError("availability is conditional or unknown")
                return date.fromisoformat(row["available_date"]) == EVENT and row["status"] == (
                    "held" if key == "Q-001" else "available")

            check(f"{key} October 17 {'hold' if key == 'Q-001' else 'availability'}",
                  available, f"Vendor Quotes {key}.")
            check(f"{key} validity at exercise date",
                  lambda: date.fromisoformat(quote(key)["valid_until"]) >= clock(),
                  f"Vendor Quotes {key} and Venue coordination record case clock.")
        checks.append(venue_check)
        lines.append(f"- **{venue_check['result']}** · {venue_check['check']}. "
                     f"{venue_check['detail']} {venue_check['source']}")
        check("Step-free route to hall, quiet room and accessible restroom",
              lambda: bool(observed(r"confirms step-free access[^\n]+accessible restroom", venue)),
              "Venue coordination record. Official floor-plan spatial findings remain UNVERIFIED.", True)
        check("Wheelchair seating", lambda: int(observed(r"including (six|6) wheelchair spaces", venue)[1]
              .replace("six", "6")) >= signal("SIG-006", "wheelchair_spaces"),
              "Venue coordination record and Attendee Signals SIG-006.", True)
        check("Captioners and hearing-loop equipment are listed",
              lambda: "captioners included" in quote("Q-005")["notes"].lower()
              and "with hearing loop" in quote("Q-006")["option"].lower(),
              "Vendor Quotes Q-005 and Q-006.")
        check("Quiet room and staffing",
              lambda: min(int(observed(r"occupancy up to (\d+) people", venue)[1]), cap("Q-010"))
              >= signal("SIG-010", "quiet_room_requests")
              and "quiet room staffing" in quote("Q-010")["option"].lower(),
              "Venue coordination record, Q-010 and SIG-010.", True)
        check("Security staffing and first-aid lead",
              lambda: bool(quote("Q-009")["option"]) and "first aid lead" in quote("Q-009")["notes"].lower(),
              "Vendor Quotes Q-009.")
        check("Vegetarian, halal and severe-allergy coordination",
              lambda: bool(observed(r"both catering options include an Operations-coordinated dietary response", venue))
              and all(count == signal(key, meaning, unit) for count, key, meaning, unit in (
                  (int(observed(r"(\d+) vegetarian meals", venue)[1]), "SIG-011", "vegetarian_meals", "meals"),
                  (int(observed(r"(\d+) halal meals", venue)[1]), "SIG-012", "halal_meals", "meals"),
                  (4 if observed(r"four severe-allergy requests", venue) else 0,
                   "SIG-013", "severe_allergy_follow_up", "people"))),
              f"Venue coordination record, {catering} and SIG-011–SIG-013.", True)
        if scenario_headcount is not None:
            lines.append("- **UNVERIFIED** · Confirm whether the changed attendance changes dietary "
                         "and accessibility quantities. The recorded checks above use the source requests.")
        lines += ["- **UNVERIFIED** · Additional catering fees and any real-world venue or supplier confirmations.",
                  "- **PENDING** · Operations plan and venue approval and each category owner's spending approval. "
                  "Event brief and Budget owner fields.", ""]

        option_results.append({
            "name": name, "quote_ids": list(quotes), "planning_people": base,
            "listed_cost_twd": quoted, "planning_cost_twd": total,
            "budget_margin_twd": margin, "checks": checks, "categories": category_results,
        })

    lines += ["## Verification against test-notes.md", "",
              "| Check | Actual | Expected | Result |", "|---|---:|---:|---|"]
    for label, (actual, expected) in verification.items():
        result = "Match" if actual == expected else "Unverified" if actual is None else "Discrepancy"
        lines.append(f"| {label} | {money(actual)} | {money(expected)} | {result} |")

    filename = ("baseline-comparison.md" if scenario_headcount is None
                else f"test-scenario-{scenario_headcount}.md")
    target = run_dir / filename
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Comparison: {target}")
    for label, (actual, expected) in verification.items():
        print(f"{label}: actual {money(actual)} / expected {money(expected)}")
    return {"path": target, "headcount": base, "companion_sensitivity": high,
            "options": option_results, "verification": verification, "venue_check": venue_check}
