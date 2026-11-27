"""Render and validate human-review drafts for the same evidence run."""

import csv
import json
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

TAIPEI = ZoneInfo("Asia/Taipei")
CSV_FIELDS = (
    "option_id", "quote_ids", "planning_people", "cost_twd", "currency",
    "feasibility", "availability_status", "evidence_ids", "tradeoffs", "unresolved",
    "approval_status", "approval_owners", "quote_details",
)


def programme(calendar):
    rows = {row["constraint_id"]: row for row in calendar}

    def window(key):
        row = rows[key]
        start, end = (datetime.fromisoformat(row[field]).astimezone(TAIPEI)
                      for field in ("start_at", "end_at"))
        if start >= end:
            raise ValueError(f"{key} is not a positive window")
        return start, end

    hold_start, hold_end = window("CAL-003")
    event_start, event_end = window("CAL-001")
    keynote_start, keynote_end = window("CAL-004")
    teardown_start, teardown_end = window("CAL-008")
    if not (hold_start < event_start <= keynote_start < keynote_end <= event_end
            <= teardown_start < teardown_end <= hold_end):
        raise ValueError("Event, keynote, or teardown falls outside its supported window")

    def on_event(hour, minute):
        return datetime.combine(event_start.date(), time(hour, minute), TAIPEI)

    # These are proposed reservations. Activity durations and demo counts still need review.
    slots = [
        (hold_start, event_start, "Setup and readiness checks", "Operations / suppliers", "CAL-003; CAL-001"),
        (event_start, on_event(9, 40), "Opening", "Programme", "CAL-001"),
        (on_event(9, 40), keynote_start, "Check-in and seating", "Operations", "Before keynote"),
        (keynote_start, keynote_end, "Keynote reservation", "Programme", "CAL-004"),
        (keynote_end, on_event(11, 15), "Morning break", "Operations / catering", "Catering package"),
        (on_event(11, 15), on_event(12, 15), "Fellow demos, block 1", "Programme", "After keynote"),
        (on_event(12, 15), on_event(13, 15), "Lunch", "Operations / catering", "Catering package"),
        (on_event(13, 15), on_event(14, 45), "Fellow demos, block 2", "Programme", "After lunch"),
        (on_event(14, 45), on_event(15, 0), "Afternoon break", "Operations / catering", "Catering package"),
        (on_event(15, 0), on_event(16, 45), "Fellow demos, block 3", "Programme", "After break"),
        (on_event(16, 45), event_end, "Wrap-up and close", "Programme", "CAL-001"),
        (teardown_start, teardown_end, "Teardown and vendor clearance", "Operations / suppliers", "CAL-008"),
    ]
    previous = hold_start
    for start, end, title, _, _ in slots:
        if not previous <= start < end <= hold_end:
            raise ValueError(f"Proposed slot overlaps or falls outside hall access: {title}")
        previous = end
    return event_start, event_end, slots


def write_drafts(directory, run_id, comparison, results, approvals, gaps, schedule, budget, quotes, decision, issues):
    paths = {name: directory / name for name in (
        "vendor-comparison.csv", "event-plan.md", "event-calendar.ics", "draft-communications.md",
    )}
    owners = {item["summary"]: item["owner"] for item in approvals}
    unresolved = [gap["summary"] for gap in gaps]
    quotes_by_id = {row["quote_id"]: row for row in quotes}
    records = []
    for option, result in zip(comparison["options"], results):
        availability = [check["result"] for check in option["checks"]
                        if "October 17" in check["check"]]
        availability_status = ("unavailable" if "FAIL" in availability else
                               "held-and-available" if availability and all(
                                   value == "PASS" for value in availability) else "unverified")
        records.append({
            "option_id": result["option_id"],
            "quote_ids": json.dumps(option["quote_ids"]),
            "planning_people": option["planning_people"],
            "cost_twd": option["planning_cost_twd"],
            "currency": "TWD",
            "feasibility": result["feasibility"],
            "availability_status": availability_status,
            "evidence_ids": json.dumps(result["evidence_ids"]),
            "tradeoffs": ("Lower quoted costs and less catering headroom." if option["name"] == "Green Table"
                          else "More catering headroom and a higher quoted cost."),
            "unresolved": json.dumps(
                unresolved
                + [item["summary"] for item in issues if item.get("option_id", result["option_id"]) == result["option_id"]]
                + ([] if option["planning_cost_twd"] is not None else ["Required pricing fields are unverified."])
            ),
            "approval_status": "pending",
            "approval_owners": json.dumps(owners, sort_keys=True),
            "quote_details": json.dumps([quotes_by_id[key] for key in option["quote_ids"]
                                         if key in quotes_by_id]),
        })
    with paths["vendor-comparison.csv"].open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(records)

    try:
        venue_check = comparison["venue_check"]
        if venue_check["result"] != "PASS":
            raise ValueError(venue_check["detail"])
        start, end, slots = programme([item["source_row"] for item in schedule])
        schedule_error = None
    except (ValueError, KeyError) as error:
        start = end = None
        slots = []
        schedule_error = str(error)

    plan = [
        "# Fellowship Demo Day — draft event plan", "", f"Run `{run_id}` · Asia/Taipei", "",
        "Objective: give fellows a forum to demonstrate their work, brief partners, and support accessible participation.",
        "",
        f"**Recommendation deferred.** {decision['summary']}",
        "Official spatial findings remain unverified. Venue, supplier, and spending decisions remain open.",
        "",
        f"Planning basis: **{comparison['headcount']} people** from SIG-001–SIG-005. "
        f"Test **{comparison['companion_sensitivity']}** if mobility companions (SIG-007) are additional. "
        "Confirm with Learner Experience. The 80% check-in target uses registered attendees.",
        "", "## Budget and options", "",
        "| Option | Listed quotes | Planning total | Left under event ceiling | Feasibility |",
        "|---|---:|---:|---:|---|",
    ]

    def money(amount):
        return f"TWD {amount:,}" if amount is not None else "Unverified"

    for option, result in zip(comparison["options"], results):
        plan.append(f"| {option['name']} | {money(option['listed_cost_twd'])} | "
                    f"{money(option['planning_cost_twd'])} | {money(option['budget_margin_twd'])} | "
                    f"{result['feasibility']} |")
    allowance_text = ", ".join(
        f"{row['category']} {money(int(row['planned_amount_twd']))}"
        for row in budget if row["category"] in {"communications", "contingency"}
        and row.get("planned_amount_twd", "").isdigit()
    )
    plan += ["", f"The planning totals include allowances for {allowance_text or 'unverified categories'}. "
             "Unconfirmed catering fees are excluded.",
             "", f"Option review: {decision['rationale']}.",
             *[f"- {item['summary']}" for item in issues],
             "", "## Programme — tentative reservations", "",
             "Setup, readiness, and teardown are planning windows. The keynote’s exact speaking duration "
             "and individual demo order, count, and durations remain open. Confirm fit with Programme. "
             "Opening check-in starts after readiness; Operations must confirm queue and registration staffing.", "",
             "| Time (Taipei) | Activity | Owner | Basis |", "|---|---|---|---|"]
    for slot_start, slot_end, title, owner, basis in slots:
        plan.append(f"| {slot_start:%H:%M}–{slot_end:%H:%M} | {title} | {owner} | {basis} |")
    if schedule_error:
        plan.append(f"| Open | Programme deferred | Operations | {schedule_error} |")
    plan += ["", "## Calendar dependencies", ""]
    for item in schedule:
        row = item["source_row"]
        plan.append(f"- {row['constraint_id']} ({row['owner']}): {row['start_at']} to "
                    f"{row['end_at']}. {row['notes']}.")
    plan += ["", "**October 24 fallback conflict:** the keynote speaker is unavailable (CAL-002 and CAL-004).",
             "", "## Risks, owners, and approval requests", "",
             "- **Operations:** obtain the official 4F floor plan, confirm the venue hold and any fees, "
             "and route the plan, venue and spending reviews before commitments.",
             "- **Learner Experience:** reconcile companion counts, access needs, and dietary confirmations "
             "with Operations. Use the accessibility walkthrough after venue confirmation (CAL-006).",
             "- **Programme:** confirm keynote timing and the number and duration of demo slots. "
             "Arrange the rehearsal or remote backup (CAL-007).",
             "- **Category owners:** review amounts against limits before spending. All approvals are pending.",
             "", "### Pending review requests", "",
             *[f"- **{approval['owner']}** · {approval['summary']} {approval['request']}"
               for approval in approvals],
             "", "## Evidence and detailed checks", ""]
    for option, result in zip(comparison["options"], results):
        plan += [f"### {option['name']}", "", f"Quotes: {', '.join(option['quote_ids'])}.",
                 f"Evidence IDs: {', '.join(result['evidence_ids'])}.", ""]
        plan.extend(
            f"- {item['result']}: {item['check']}. {item.get('detail', '')} {item['source']}"
            for item in option["checks"]
        )
        plan.append("")
    plan += ["## Category budget margins", ""]
    for option in comparison["options"]:
        plan += [f"### {option['name']}", "",
                 "| Category | Amount | Planned | vs plan | Limit | Remaining | Owner |",
                 "|---|---:|---:|---:|---:|---:|---|"]
        for row in option["categories"]:
            amounts = " | ".join(money(row[field]) for field in (
                "amount_twd", "planned_twd", "versus_plan_twd", "approval_limit_twd", "remaining_twd"
            ))
            plan.append(f"| {row['category']} | {amounts} | {row['owner']} |")
        plan.append("")
    paths["event-plan.md"].write_text("\n".join(plan), encoding="utf-8")

    calendar_lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Quillhaven//Challenge C//EN",
                      "METHOD:PUBLISH", "CALSCALE:GREGORIAN"]
    if start is None:
        calendar_lines.append("X-CHALLENGE-C-DEFERRAL:See event-plan.md for scheduling gap")
    else:
        calendar_lines.extend([
            "BEGIN:VTIMEZONE", "TZID:Asia/Taipei", "BEGIN:STANDARD",
            "DTSTART:19700101T000000", "TZOFFSETFROM:+0800", "TZOFFSETTO:+0800",
            "TZNAME:CST", "END:STANDARD", "END:VTIMEZONE",
            "BEGIN:VEVENT", "UID:fellowship-demo-day-20261017@quillhaven.example",
            f"DTSTAMP:{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}",
            f"DTSTART;TZID=Asia/Taipei:{start:%Y%m%dT%H%M%S}",
            f"DTEND;TZID=Asia/Taipei:{end:%Y%m%dT%H%M%S}",
            "STATUS:TENTATIVE", "SUMMARY:Fellowship Demo Day (draft)", "END:VEVENT",
        ])
    calendar_lines.append("END:VCALENDAR")
    paths["event-calendar.ics"].write_bytes(("\r\n".join(calendar_lines) + "\r\n").encode("ascii"))

    operations = approvals[0]["request"]
    current_totals = "; ".join(
        f"{option['name']}: {money(option['planning_cost_twd'])}"
        for option in comparison["options"]
    )
    catering_request = next((approval["request"] for approval in approvals
                             if approval["summary"] == "catering spending review."),
                            "Confirm the applicable category approval limit and spending owner.")
    attendee_body = (
        "The schedule is deferred. Please wait for an approved date, times, and access details."
        if start is None else
        "We are planning Demo Day for October 17, Taipei time. Please wait for confirmed venue, "
        "check-in and access details before making arrangements."
    )
    messages = [
        "# Fellowship Demo Day — draft communications", "", f"Run `{run_id}`", "",
        "## UNSENT DRAFT — Operations review", "",
        "- Audience: Operations.",
        "- Purpose: Review both packages and resolve the official floor-plan gap.",
        "- Conditions for sending: Operations clears this internal review request for circulation.",
        "- Approval owner: Operations.", "",
        f"Please review the October 17 options. {decision['rationale']}. "
        f"Current planning totals before unconfirmed fees: {current_totals}. {operations} "
        "Please confirm the official 4F evidence route and resolve availability and venue conditions.", "",
        "## UNSENT DRAFT — Catering clarification", "",
        "- Audience: Green Table and City Pantry, in separate messages.",
        "- Purpose: Confirm the applicable price and any fees, as well as meal and dietary coverage.",
        "- Conditions for sending: Operations clears the wording, approved contact route, and aggregate headcount.",
        "- Approval owner: Operations.", "",
        f"Please confirm the listed package for {comparison['headcount']} people, any fees, "
        "and the response to aggregate dietary requirements. This is a clarification request.", "",
        f"Internal review note for Operations: {catering_request}", "",
        "## UNSENT DRAFT — Attendee notice", "",
        "- Audience: Fellows, partners, speakers, and staff.",
        "- Purpose: Share the approved date, programme and access arrangements when available.",
        "- Conditions for sending: Plan, venue, and applicable spending approvals are recorded; "
        "Operations has verified access details and cleared the announcement.",
        "- Approval owner: Operations.", "",
        attendee_body, "",
    ]
    paths["draft-communications.md"].write_text("\n".join(messages), encoding="utf-8")
    return paths, records, slots, start, end


def validate_drafts(paths, expected, slots, start, end):
    results = {}
    with paths["vendor-comparison.csv"].open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream)
        rows = list(reader)
    matches = len(rows) == len(expected) and all(
        actual == {key: "" if value is None else str(value) for key, value in desired.items()}
        for actual, desired in zip(rows, expected)
    )
    results["vendor-comparison.csv"] = (
        reader.fieldnames == list(CSV_FIELDS) and matches,
        "CSV headers, both option records, and source-derived costs and IDs",
    )
    plan = paths["event-plan.md"].read_text(encoding="utf-8")
    programme_matches = all(f"| {begin:%H:%M}–{finish:%H:%M} | {title} |" in plan
                            for begin, finish, title, _, _ in slots)
    results["event-plan.md"] = (
        programme_matches and all(value in plan for value in
                                  ("Recommendation deferred", "October 24", "tentative", "Risks, owners")),
        "Programme and calendar dependencies, with non-overlap for proposed slots or explicit deferral",
    )
    calendar = paths["event-calendar.ics"].read_bytes()
    required = (b"VERSION:2.0", b"METHOD:PUBLISH")
    event_valid = (
        calendar.count(b"BEGIN:VEVENT\r\n") == calendar.count(b"END:VEVENT\r\n") == 1
        and all(value in calendar for value in (
            b"UID:fellowship-demo-day-20261017@quillhaven.example",
            b"STATUS:TENTATIVE", b"TZID:Asia/Taipei", b"DTSTAMP:",
            f"DTSTART;TZID=Asia/Taipei:{start:%Y%m%dT%H%M%S}".encode(),
            f"DTEND;TZID=Asia/Taipei:{end:%Y%m%dT%H%M%S}".encode(),
        ))
    ) if start is not None else (b"BEGIN:VEVENT" not in calendar and b"DEFERRAL" in calendar)
    results["event-calendar.ics"] = (
        event_valid and calendar.startswith(b"BEGIN:VCALENDAR\r\n")
        and calendar.endswith(b"END:VCALENDAR\r\n") and all(value in calendar for value in required)
        and b"ATTENDEE" not in calendar,
        "VCALENDAR structure, draft method, and tentative Taipei event or documented empty calendar",
    )
    messages = paths["draft-communications.md"].read_text(encoding="utf-8").split("\n## ")[1:]
    results["draft-communications.md"] = (
        len(messages) == 3 and all(message.startswith("UNSENT DRAFT") and all(
            f"- {label}:" in message for label in ("Audience", "Purpose", "Conditions for sending", "Approval owner")
        ) for message in messages),
        "Every message labeled UNSENT DRAFT with audience, purpose, condition, and owner",
    )
    return results
