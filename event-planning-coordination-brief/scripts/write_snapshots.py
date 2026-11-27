"""Build and validate the nine Challenge C snapshots for a local comparison run."""

import hashlib
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from jsonschema import Draft202012Validator, FormatChecker

from baseline_comparison import write_comparison
from check_sources import utc_now
from final_drafts import validate_drafts, write_drafts

ROOT = Path(__file__).resolve().parents[2]
STAGES = (
    "scope-and-approval-gates", "source-capture", "constraint-model",
    "planning-baseline", "option-generation", "feasibility-testing",
    "decision-and-approval", "draft-propagation", "publication-validation",
)
FILENAMES = tuple(f"{i:02}-{stage}.json" for i, stage in enumerate(STAGES, 1))
REQUIRED_DRAFTS = (
    "vendor-comparison.csv", "event-plan.md", "event-calendar.ics", "draft-communications.md",
)
EXIT = {"complete": 0, "partial": 1, "blocked": 2, "failed": 3}


def digest(path):
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def validate_snapshot(validator, snapshot):
    error = next(validator.iter_errors(snapshot), None)
    if error is not None:
        raise ValueError(f"{snapshot['snapshot_id']}: {error.json_path}: {error.message}")


def verify_chain(directory, validator):
    previous = None
    known_ids = set()
    run_id = None
    for sequence, name in enumerate(FILENAMES, 1):
        path = directory / name
        snap = json.loads(path.read_text(encoding="utf-8"))
        validate_snapshot(validator, snap)
        run_id = run_id or snap["run_id"]
        if snap["run_id"] != run_id or snap["snapshot_id"] != f"{run_id}-stage-{sequence:02}":
            raise ValueError(f"{name}: run or snapshot identity mismatch")
        if snap["sequence"] != sequence or snap["predecessor"] != previous:
            raise ValueError(f"{name}: sequence or predecessor mismatch")
        inputs, outputs = set(snap["consumed_record_ids"]), set(snap["produced_record_ids"])
        if inputs - known_ids or outputs & known_ids:
            raise ValueError(f"{name}: record lineage is unresolved or duplicated")
        known_ids.update(outputs)
        previous = {"path": name, "snapshot_id": snap["snapshot_id"], "sha256": digest(path)}


def write_run(run_dir, sources, sheets):
    schema = json.loads((ROOT / "snapshot.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    current = ROOT / "deliverables" / "snapshots"
    run_id = run_dir.name
    comparison = write_comparison(run_dir, sheets)
    by_role = {source["source_role"]: source for source in sources}

    def ref(*roles):
        return [by_role[role]["id"] for role in roles]

    def record(key, summary, evidence=(), **details):
        return {"id": f"{run_id}-{key}", "summary": summary,
                "evidence_ids": list(evidence), **details}

    def ids(records):
        return list(dict.fromkeys(item["id"] for item in records))

    retrieved = [source for source in sources if source["retrieval_status"] == "retrieved"]
    for source in retrieved:
        if digest(Path(source["local_reference"])) != source["content_hash"]:
            raise ValueError(f"evidence hash mismatch: {source['id']}")

    gaps = [record(
        f"gap-{source['source_role']}", source.get("error", "Source was not verified."),
        [source["id"]], status="unverified", owner="Operations",
    ) for source in sources if source["retrieval_status"] != "retrieved"]
    gaps.append(record("catering-fees", "Additional catering fees are unverified.",
                       ref("vendor-record"), status="unverified", owner="Operations"))
    floor_gap = next(item for item in gaps if item["id"].endswith("-gap-floor-plan-or-image"))
    scope = record("scope", "Compare two October 17 Demo Day packages for human review.")
    calendar = sheets.get("constraint_id", [])
    deadlines = [row["end_at"] for row in calendar if row.get("constraint_id") == "CAL-005"]
    if len(deadlines) != 1:
        raise ValueError("CAL-005 is required to establish the scope decision deadline")
    owners = sorted({row["owner"] for row in sheets.get("category", []) if row.get("owner")}
                    | {"Operations", "Learner Experience", "Programme"})
    spatial = record("spatial-check", "Official floor-plan locations and spatial observations are unverified.",
                     ref("floor-plan-or-image"), status="unverified", owner="Operations")
    constraints = [
        record("venue-constraints", "Exercise venue allocation and accessibility conditions.",
               ref("venue-page", "calendar")),
        record("service-constraints", "Meal coverage, service capacity, and approval ceilings.",
               ref("attendee-signals", "budget", "vendor-record")),
    ]
    preference = record("preferred-date", "October 17 preferred; October 24 has a keynote conflict.",
                        ref("event-brief", "calendar"), source_rows=["CAL-001", "CAL-002", "CAL-004"])
    assumption = record("companion-assumption", "Test companion seats as additional to the source baseline.",
                        ref("attendee-signals"), status="unverified", source_rows=["SIG-007"])
    headcount = record("headcount", "Source-derived planning and companion sensitivity counts.",
                       ref("attendee-signals"), source_rows=[f"SIG-{i:03}" for i in (1, 2, 3, 4, 5, 7)],
                       planning_people=comparison["headcount"],
                       companion_sensitivity=comparison["companion_sensitivity"])
    schedule = [record(row["constraint_id"], row.get("constraint_type", "Calendar constraint"),
                       ref("calendar"), source_row=row) for row in calendar]
    budget = record("budget-basis", "Category ceilings and communications and contingency allowances.",
                    ref("budget", "event-brief"), categories=sheets.get("category", []))
    accessibility = record("exercise-accessibility", "Exercise access and service evidence; official spatial evidence is outstanding.",
                           ref("venue-page", "attendee-signals", "floor-plan-or-image"))
    options = [record(f"option-{i}", option["name"], ref("vendor-record", "budget", "venue-page"),
                      **option) for i, option in enumerate(comparison["options"], 1)]
    results = []
    for i, option in enumerate(comparison["options"], 1):
        checks = option["checks"]
        feasibility = "infeasible" if any(c["result"] == "FAIL" for c in checks) else (
            "unverified" if not retrieved else "conditional"
        )
        results.append(record(f"feasibility-{i}", f"{option['name']} exercise feasibility.",
                              ref("vendor-record", "budget", "attendee-signals", "venue-page",
                                  "calendar", "event-brief", "floor-plan-or-image"),
                              feasibility=feasibility, checks=checks,
                              option_id=options[i - 1]["id"], spatial_status="unverified"))
    rejected = record("fallback-rejected", "October 24 does not meet the keynote constraint.",
                      ref("calendar"), source_rows=["CAL-002", "CAL-004"])
    venue_check = comparison["venue_check"]
    issues = []
    for option, result in zip(comparison["options"], results):
        for category in option["categories"]:
            margin = category["remaining_twd"]
            if margin is not None and margin < 0:
                issues.append(record(
                    f"overage-{result['id'].rsplit('-', 1)[-1]}-{category['category']}",
                    f"{option['name']} exceeds the {category['category']} approval limit by TWD {-margin:,}.",
                    ref("budget", "vendor-record"), option_id=result["option_id"],
                    category=category["category"], overage_twd=-margin,
                ))
        margin = option["budget_margin_twd"]
        if margin is not None and margin < 0:
            issues.append(record(
                f"overage-{result['id'].rsplit('-', 1)[-1]}-event",
                f"{option['name']} exceeds the event ceiling by TWD {-margin:,}.",
                ref("event-brief", "budget", "vendor-record"), option_id=result["option_id"],
                category="event", overage_twd=-margin,
            ))
    if venue_check["result"] != "PASS":
        issues.append(record("venue-window-gap", venue_check["detail"], ref("calendar", "venue-page"),
                             category="venue-window", status=venue_check["result"].lower()))
    statuses = [f"{option['name']}: {result['feasibility']}"
                for option, result in zip(comparison["options"], results)]
    reason = " ".join(item["summary"] for item in issues)
    decision = record(
        "defer", f"Defer final recommendation pending official floor-plan evidence. {reason}".strip(),
        ref("floor-plan-or-image", "vendor-record", "budget", "calendar", "venue-page"),
        rationale="; ".join(statuses), tradeoffs=statuses, issue_ids=ids(issues),
    )

    def request(key, summary, owner, relevant, evidence):
        basis = " ".join(item["summary"] for item in relevant)
        action = (
            f"{basis} Resolve the failed or unverified conditions and reevaluate before approval."
            if relevant else "Review the same-run evidence and keep approval pending until a human decision."
        )
        return record(key, summary, evidence, owner=owner, status="pending",
                      request=action, issue_ids=ids(relevant))

    approvals = [request("plan-approval", "Plan, date, and venue review.", "Operations", issues,
                         ref("event-brief", "venue-page", "calendar", "budget", "vendor-record"))]
    approvals += [
        request(f"approval-{row['category']}", f"{row['category']} spending review.", row["owner"],
                [item for item in issues if item["category"] in (
                    {"catering", "event"} if row["category"] == "catering"
                    else {"venue", "venue-window"} if row["category"] == "venue"
                    else {row["category"]}
                )], ref("budget", "vendor-record", "calendar"))
        for row in sheets.get("category", []) if row.get("owner")
    ]
    tradeoff = record("catering-tradeoff", "; ".join(statuses),
                      ref("vendor-record", "budget", "calendar"), option_ids=ids(options))

    status = "partial" if retrieved else "blocked"
    fees = next(item for item in gaps if item["id"].endswith("-catering-fees"))
    impacts = {
        "vendor-comparison.csv": ["Preserve failed checks and keep remaining spatial findings unverified.",
                                  "Treat listed costs as estimates before unconfirmed catering fees.",
                                  "Record approval status and named role owners."],
        "event-plan.md": ["Defer recommendation and withhold official spatial findings.",
                          "Keep fees outside the estimate and assign follow-up to Operations.",
                          "Label schedule tentative and route pending reviews."],
        "event-calendar.ics": ["Use a local tentative window when supported; omit unverified spatial details.",
                               "Exclude pricing and supplier commitments from the event.",
                               "Keep the event tentative pending plan, venue, and spending decisions."],
        "draft-communications.md": ["Ask Operations for the official floor plan; withhold access details.",
                                   "Draft a catering fee clarification for review.",
                                   "Keep messages unsent and record each send condition and owner."],
    }

    # The schema requires a date-time even for a failed or unattempted read.
    # Use the actual assessment/attempt time and label the basis explicitly.
    source_records = [
        {**source, "retrieved_at": source["retrieved_at"] or source["attempted_at"],
         "timestamp_basis": "retrieval" if source["retrieved_at"] else "attempt_or_gap_assessed"}
        for source in sources
    ]
    previous_run = None
    changes = []
    recovery = []
    recovery_log = run_dir / "output-recovery.json"
    first = current / FILENAMES[0]
    if first.exists():
        verify_chain(current, validator)
        previous_run = json.loads(first.read_text(encoding="utf-8"))["run_id"]
        history = ROOT / "deliverables" / "history" / previous_run
        history.mkdir(parents=True, exist_ok=True)
        earlier_sources = json.loads((current / FILENAMES[1]).read_text(encoding="utf-8"))["state"]["sources"]
        previous_by_role = {item["source_role"]: item for item in earlier_sources}
        for source in sources:
            previous = previous_by_role.get(source["source_role"], {})
            if all(previous.get(field) == source.get(field) for field in
                   ("content_hash", "retrieval_status", "source_url", "version_metadata")):
                continue
            changes.append({
                "source_role": source["source_role"], "previous_source_id": previous.get("id"),
                "current_source_id": source["id"],
                "previous_state": previous.get("retrieval_status"),
                "current_state": source["retrieval_status"],
                "previous_hash": previous.get("content_hash"), "current_hash": source["content_hash"],
            })
        prior = json.loads((current / FILENAMES[-1]).read_text(encoding="utf-8"))
        for artifact in prior["state"]["artifacts"]:
            path = ROOT / artifact["path"]
            if path.parent != current.parent or path.name not in REQUIRED_DRAFTS:
                continue
            actual = digest(path) if path.is_file() else None
            if actual == artifact["sha256"]:
                shutil.copy2(path, history / path.name)
                continue
            failure = record(
                f"failed-artifact-{path.stem}",
                "Missing output" if actual is None else "Output hash mismatch",
                path=artifact["path"], expected_sha256=artifact["sha256"],
                observed_sha256=actual, detected_at=utc_now(), outcome="incomplete",
            )
            if actual is not None:
                failed = history / "failed-artifacts" / run_id / path.name
                failed.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, failed)
                failure["preserved_path"] = failed.relative_to(ROOT).as_posix()
            recovery.append(failure)
            print(f"Detected {failure['summary'].lower()}: {artifact['path']}", flush=True)
        if recovery:
            dump(recovery_log, recovery)
        for name in FILENAMES:
            shutil.copy2(current / name, history / name)
    scope_state = {"objective": scope["summary"], "decision_deadline": deadlines[0],
                   "owners": owners, "approval_gates": ["Operations plan and venue", "Category spending"],
                   "records": [scope]}
    if previous_run:
        parts = [f"{change['source_role']} evidence changed "
                 f"({change['previous_state']} to {change['current_state']})" for change in changes]
        parts.extend(f"{item['summary']} at {item['path']}" for item in recovery)
        if changes:
            parts.extend(item["summary"] for item in issues)
        scope_state.update(
            supersedes_run_id=previous_run,
            supersession_reason="; ".join(parts) or "Fresh retrieval confirmed the same source content.",
            changed_source_ids=[change["current_source_id"] for change in changes],
            source_changes=changes,
            recovery_record_ids=ids(recovery),
        )

    with TemporaryDirectory(prefix=".staged-", dir=current) as temporary:
        staging = Path(temporary)
        predecessor = None

        def stage(index, state, consumed, produced, unresolved=(), decisions=()):
            nonlocal predecessor
            snapshot_id = f"{run_id}-stage-{index:02}"
            target = staging / FILENAMES[index - 1]
            snapshot = {
                "schema_version": "event-coordination-stage-snapshot/2",
                "snapshot_id": snapshot_id, "run_id": run_id, "stage": STAGES[index - 1],
                "sequence": index, "created_at": utc_now(), "status": status,
                "predecessor": predecessor, "state": state,
                "consumed_record_ids": ids(consumed), "produced_record_ids": ids(produced),
                "unresolved": list(unresolved), "decisions": list(decisions),
            }
            validate_snapshot(validator, snapshot)
            dump(target, snapshot)
            predecessor = {"snapshot_id": snapshot_id, "path": target.name, "sha256": digest(target)}

        stage(1, scope_state, [], [scope])
        stage(2, {"sources": source_records}, [scope], sources)
        stage(3, {"hard_constraints": [*constraints, spatial], "preferences": [preference],
                  "assumptions": [assumption], "unknowns": gaps, "conflicts": [preference]},
              sources, [*constraints, spatial, preference, assumption, *gaps], gaps)
        stage(4, {"headcount_basis": [headcount], "schedule_dependencies": schedule,
                  "budget_baseline": [budget], "accessibility_baseline": [accessibility]},
              [*sources, *constraints, spatial, preference, assumption],
              [headcount, *schedule, budget, accessibility], gaps)
        stage(5, {"options": options, "rejected_early": [rejected]},
              [headcount, budget, *schedule, by_role["vendor-record"]], [*options, rejected], gaps)
        stage(6, {"option_results": results, "unresolved_conditions": gaps, "blocking_findings": issues},
              [*options, spatial, accessibility, headcount, budget, *gaps, *schedule], [*results, *issues], gaps)
        stage(7, {"recommendation": None, "tradeoffs": [tradeoff], "learner_decisions": [],
                  "approval_requirements": approvals}, [*results, *issues, floor_gap],
              [decision, tradeoff, *approvals], gaps, [decision])
        paths, expected, slots, start, end = write_drafts(
            current.parent, run_id, comparison, results, approvals, gaps, schedule,
            sheets.get("category", []), sheets.get("quote_id", []), decision, issues,
        )
        # Stage 08 traces what was generated; stage 09 validates the bytes on disk.
        draft_records = []
        dependencies = []
        for name, path in paths.items():
            draft_id = f"{run_id}-draft-{path.stem}"
            draft_records.append({"id": draft_id, "path": path.relative_to(ROOT).as_posix(),
                                  "sha256": digest(path), "validation_status": "valid",
                                  "validation_phase": "written bytes hashed; format and content reviewed in stage 09"})
            dependencies.append(record(
                f"impact-{path.stem}", f"Propagate unresolved conditions into {name}.",
                ref("floor-plan-or-image", "vendor-record", "budget"),
                artifact_id=draft_id, inputs=[spatial["id"], floor_gap["id"], fees["id"],
                                              decision["id"], *ids(approvals)],
                material_findings=(
                    [item["summary"] for item in issues if item["category"] == "venue-window"]
                    if name == "event-calendar.ics" else [item["summary"] for item in issues]
                ),
                changed_option_costs_twd={
                    option["name"]: option["planning_cost_twd"]
                    for option, result in zip(comparison["options"], results)
                    if name != "event-calendar.ics" and any(
                        item.get("option_id") == result["option_id"] for item in issues
                    )
                },
                impacts=dict(zip(("floor_plan", "catering_fees", "pending_approvals"), impacts[name])),
            ))
        stage(8, {"artifact_drafts": draft_records, "affected_dependencies": dependencies,
                  "unresolved_items": gaps}, [spatial, decision, *approvals, *gaps, *results, *issues, *schedule],
              [*draft_records, *dependencies], gaps)

        checks = validate_drafts(paths, expected, slots, start, end)
        artifacts = []
        validations = []
        for (name, path), draft in zip(paths.items(), draft_records):
            passed, validation_scope = checks[name]
            actual_hash = digest(path)
            passed = passed and actual_hash == draft["sha256"]
            artifacts.append({
                "id": draft["id"], "path": draft["path"], "sha256": actual_hash,
                "validation_status": "valid" if passed else "invalid",
            })
            validations.append(record(
                f"validation-{path.stem}", validation_scope, artifact_id=draft["id"],
                status="pass" if passed else "fail", hash_verified=actual_hash == draft["sha256"],
            ))
        if any(item["status"] == "fail" for item in validations):
            raise ValueError("One or more written drafts failed validation")
        artifacts_by_path = {artifact["path"]: artifact for artifact in artifacts}
        repaired = [
            {**item, "outcome": "repaired", "replacement_sha256": artifacts_by_path[item["path"]]["sha256"]}
            for item in recovery
        ]
        stage(9, {"artifacts": artifacts, "validation_checks": validations,
                  "output_recovery": repaired,
                  "publication_status": "blocked"}, [*draft_records, *dependencies, *gaps],
              [*validations, *repaired], gaps)
        verify_chain(staging, validator)

        for name in FILENAMES:
            (staging / name).replace(current / name)

    verify_chain(current, validator)
    for artifact in artifacts:
        if digest(ROOT / artifact["path"]) != artifact["sha256"]:
            raise ValueError(f"Saved artifact no longer matches stage 09: {artifact['path']}")
    if recovery:
        dump(recovery_log, repaired)
        for item in repaired:
            print(f"Repaired and revalidated {item['path']}", flush=True)
    print(f"Run {run_id}: {status}; exit {EXIT[status]}")
    print("Validated 9/9 snapshots and 8/8 predecessor hashes.")
    print("Validated 4/4 required drafts and their hashes. Publication blocked by unresolved conditions.")
    return EXIT[status]
