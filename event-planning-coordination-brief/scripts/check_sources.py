#!/usr/bin/env python3
"""Read-only source check. Requires Python 3.10+ and curl on PATH."""

import argparse
import csv
import hashlib
import io
import json
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

NOTION_URL = (
    "https://private-pecorino-70e.notion.site/"
    "Project-3-Event-Coordination-Event-Brief-3ba0b700541e81d0af55dc1a8f49f5af"
)
SHEETS = (
    ("Attendee Signals", "1IXAEAFsZM6Q9IZZ_9pGqbFQ7l2ikr-oThqrEKudHwIU", "signal_id"),
    ("Budget", "1Cxo7CvcgImz9HbT8PThZyvaTuyd44ug7w5rBA1z5qlM", "category"),
    ("Calendar Constraints", "1f_i6tUCHbJV-Ug_j6U3T4LEZ3yAr2ucdBnID-4C_-8s", "constraint_id"),
    ("Vendor Quotes", "1cULbGrOQS-vuj862nV2EWND4oe0H5kf-smJ85VZegko", "quote_id"),
)
DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


EXERCISE_DATE = "2026-08-26"
FIELDS = {
    "signal_id": "signal_id source segment signal value unit observed_at confidence",
    "category": "category planned_amount_twd approval_limit_twd committed_amount_twd owner record_version",
    "constraint_id": "constraint_id owner constraint_type start_at end_at priority notes record_version",
    "quote_id": "quote_id vendor category option quote_amount_twd capacity available_date valid_until status notes",
}


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def evidence_record(run_dir, role, url, locator, content_type):
    identifier = f"{run_dir.name}-{role}"
    return {
        "id": identifier, "source_role": role, "source_url": url, "locator": locator,
        "summary": locator, "evidence_ids": [identifier], "attempted_at": utc_now(),
        "retrieved_at": None, "retrieval_status": "unverified",
        "content_type": content_type, "version_metadata": None,
        "content_hash": None, "local_reference": None, "hash_verified": None,
        "observations": [],
    }


def save_content(record, target, data):
    digest = hashlib.sha256(data).hexdigest()
    target.write_bytes(data)
    verified = hashlib.sha256(target.read_bytes()).hexdigest() == digest
    record.update(local_reference=target.as_posix(), content_hash=f"sha256:{digest}",
                  hash_verified=verified)
    if not verified:
        raise ValueError("SHA-256 mismatch after writing evidence")
    record["retrieval_status"] = "retrieved"


def fetch(url):
    response = subprocess.run(
        ["curl", "--disable", "--fail", "--silent", "--show-error",
         "--location", "--proto", "=https", "--proto-redir", "=https",
         "--max-time", "20", url],
        capture_output=True,
        check=False,
    )
    if response.returncode:
        raise ValueError(response.stderr.decode(errors="replace").strip())
    return response.stdout


NOTION_SECTIONS = (
    ("Event brief", "event-brief", "EVENT-BRIEF"),
    ("Venue coordination record", "venue-coordination-record", "VEN"),
)


def check_notion(capture_path, evidence_dir):
    capture = {}
    capture_error = None
    capture_status = "invalid"
    capture_time = None
    try:
        if capture_path is None:
            capture_status = "unverified"
            raise ValueError("no live browser capture supplied")
        capture = json.loads(capture_path.read_text(encoding="utf-8"))
        if not isinstance(capture, dict) or capture.get("url") != NOTION_URL:
            raise ValueError("capture URL does not match the disclosed Notion page")
        retrieved_at = datetime.fromisoformat(capture["retrieved_at"].replace("Z", "+00:00"))
        capture_time = retrieved_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") if retrieved_at.tzinfo else None
        age = datetime.now(timezone.utc) - retrieved_at
        if not timedelta(seconds=-30) <= age <= timedelta(minutes=10):
            capture_status = "stale" if age > timedelta(minutes=10) else "invalid"
            raise ValueError("browser capture is outside the ten-minute handoff window")
        if not isinstance(capture.get("sections"), dict):
            raise ValueError("capture has no section results")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        capture_error = str(error)

    results = []
    for heading, slug, prefix in NOTION_SECTIONS:
        role = "event-brief" if slug == "event-brief" else "venue-page"
        record = evidence_record(evidence_dir, role, NOTION_URL, f"Heading: {heading}", "text/plain")
        record["retrieved_at"] = capture_time
        status = capture_status if capture_error else "invalid"
        try:
            if capture_error:
                raise ValueError(capture_error)
            section = capture["sections"].get(heading)
            if not isinstance(section, dict):
                status = "unverified"
                raise ValueError("heading or section result missing from the capture")
            if section.get("error"):
                status = "unavailable"
                raise ValueError(str(section["error"]))
            content = section.get("content", "").strip()
            version = re.search(rf"\b{prefix}-\d{{4}}-\d{{2}}-\d{{2}}\b", content)
            if not version or len(content.split()) < 20:
                raise ValueError("section lacks a record version or substantive body text")
            data = (content + "\n").encode("utf-8")
            record["version_metadata"] = {"record_version": version.group()}
            save_content(record, evidence_dir / f"{slug}.txt", data)
            print(f"PASS Notion / {heading} | {version.group()}", flush=True)
        except (OSError, ValueError, AttributeError) as error:
            record.update(retrieval_status=status, error=str(error))
            print(f"FAIL Notion / {heading} | {error}", flush=True)
        results.append(record)

    return results


def sheet_url(sheet_id):
    query = urlencode({"format": "csv", "gid": 0})
    return f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?{query}"


def check_sheet(data, identity, record):
    body = data.decode("utf-8-sig")
    reader = csv.reader(io.StringIO(body, newline=""), strict=True)
    headers = next(reader, [])
    if identity not in headers:
        raise ValueError(f"CSV export lacks the expected {identity!r} column")
    if len(headers) != len(set(headers)):
        raise ValueError("CSV export contains duplicate column names")

    rows = []
    for values in reader:
        if not any(value.strip() for value in values):
            continue
        if len(values) != len(headers):
            raise ValueError(f"CSV row {reader.line_num} has an unexpected field count")
        rows.append(dict(zip(headers, values)))

    metadata = []
    versions = {}
    for field in headers:
        if field not in FIELDS[identity].split():
            continue
        if "version" not in field and "date" not in field and not field.endswith("_at") and field != "valid_until":
            continue
        values = sorted({row[field].strip() for row in rows if row[field].strip()})
        if values and all(DATE.match(value) for value in values):
            dates = sorted({value[:10] for value in values})
            values = [dates[0]] if len(dates) == 1 else [f"{dates[0]} to {dates[-1]}"]
        if values:
            versions[field] = values
            metadata.append(f"{field}={', '.join(values)}")
    details = "; ".join(metadata) or "no version/date field populated"
    record["version_metadata"] = versions or None
    record["data_rows"] = len(rows)
    record["locator"] += f"; CSV rows 1–{reader.line_num}"

    permitted = [field for field in headers if field in FIELDS[identity].split()]
    if permitted != headers:
        extract = io.StringIO(newline="")
        writer = csv.DictWriter(extract, fieldnames=permitted, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
        data = extract.getvalue().encode("utf-8")
        rows = [{field: row[field] for field in permitted} for row in rows]
    return rows, f"{len(rows)} data rows; {details}", data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notion-capture", type=Path, help="fresh rendered browser capture JSON")
    parser.add_argument("--evidence-dir", type=Path, default=Path("deliverables/snapshots/evidence"))
    parser.add_argument("--baseline-draft", action="store_true")
    parser.add_argument("--scenario-headcount", type=int, help="test an alternate planning headcount")
    parser.add_argument("--snapshots", action="store_true", help="write and validate the nine current snapshots")
    args = parser.parse_args()
    if args.snapshots and (args.baseline_draft or args.scenario_headcount is not None):
        parser.error("--snapshots writes its own baseline comparison")
    if args.scenario_headcount is not None and (args.scenario_headcount < 1 or not args.baseline_draft):
        parser.error("--scenario-headcount requires a positive count and --baseline-draft")
    run_dir = args.evidence_dir / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run_dir.mkdir(parents=True)
    records = check_notion(args.notion_capture, run_dir)
    sheet_rows = {}
    roles = ("attendee-signals", "budget", "calendar", "vendor-record")
    for (tab, sheet_id, identity), role in zip(SHEETS, roles):
        url = sheet_url(sheet_id)
        record = evidence_record(run_dir, role, url, f"Tab: {tab} (gid=0)", "text/csv")
        records.append(record)
        try:
            data = fetch(url)
            record["retrieved_at"] = utc_now()
        except (ValueError, OSError) as error:
            record.update(retrieval_status="unavailable", error=str(error))
            print(f"FAIL Google Sheets / {tab} | {error}", flush=True)
            continue
        try:
            rows, details, content = check_sheet(data, identity, record)
            save_content(record, run_dir / f"{role}.csv", content)
            sheet_rows[identity] = rows
            print(f"PASS Google Sheets / {tab} | {details}", flush=True)
        except (ValueError, OSError, csv.Error) as error:
            record.update(retrieval_status="invalid", error=str(error))
            print(f"FAIL Google Sheets / {tab} | {error}", flush=True)

    floor_plan = evidence_record(
        run_dir, "floor-plan-or-image", None, "TICC 4F floor plan; exact locator unknown",
        "unknown",
    )
    floor_plan.update(
        referring_url=NOTION_URL,
        referring_locator="Heading: Venue coordination record",
        error="Venue note refers to a public floor plan but no official media URL was disclosed.",
    )
    records.append(floor_plan)
    manifest = run_dir / "evidence-manifest.json"
    manifest.write_text(json.dumps({
        "run_id": run_dir.name, "exercise_date": EXERCISE_DATE,
        "exercise_timezone": "Asia/Taipei", "sources": records,
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for record in records:
        print(f"{record['id']} | {record['retrieval_status']} | "
              f"{record['local_reference'] or record.get('error')} | "
              f"hash verified: {record['hash_verified']}", flush=True)
    print(f"Evidence manifest: {manifest}", flush=True)
    failures = sum(record["retrieval_status"] != "retrieved" for record in records)
    if args.snapshots:
        try:
            from write_snapshots import EXIT, dump, write_run

            return write_run(run_dir, records, sheet_rows)
        except ImportError as error:
            print(f"Snapshot validation unavailable: {error}")
            return 3
        except (OSError, ValueError) as error:
            dump(run_dir / "failure.json", {
                "run_id": run_dir.name, "observed_at": utc_now(), "error": str(error),
                "affected_stage": "snapshot generation or validation",
                "available_evidence": [record["id"] for record in records
                                       if record["retrieval_status"] == "retrieved"],
                "affected_artifacts": [], "next_owner": "Implementation owner",
                "recovery_action": "Correct the reported error and rerun with fresh evidence.",
            })
            print(f"Snapshot run failed: {error}")
            return EXIT["failed"]
    if args.baseline_draft:
        from baseline_comparison import write_comparison

        write_comparison(run_dir, sheet_rows, args.scenario_headcount)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
