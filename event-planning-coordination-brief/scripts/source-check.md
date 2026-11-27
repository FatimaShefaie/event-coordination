# Read-only source check

Use Python 3.10 or newer with IANA timezone data, HTTPS-capable `curl` on
PATH, and the approved browser with access to the disclosed URLs.

## Fresh checkout setup

From the repository root, create an isolated Python environment and install
the Draft 2020-12 schema validator. The environment can live outside the
checkout so its files stay out of the submission.

```bash
skill_env=$(mktemp -d)
python3 -m venv "$skill_env"
"$skill_env/bin/python" -m pip install 'jsonschema==4.26.0'
```

## Approved live browser handoff

1. Open the disclosed Notion page through the approved browser. After the page renders, take a fresh UTC timestamp and copy substantive rendered text under **Event brief** and **Venue coordination record**, including their version lines. Use extracts that exclude any personal details. Bound each extract by its heading.
2. Put the following structure in a temporary JSON file, replacing placeholders with the capture values. For any section that fails to load, give it an `error` field instead of `content` and describe what happened.

```json
{
  "url": "https://private-pecorino-70e.notion.site/Project-3-Event-Coordination-Event-Brief-3ba0b700541e81d0af55dc1a8f49f5af",
  "retrieved_at": "UTC timestamp in ISO 8601 format",
  "sections": {
    "Event brief": {"content": "Rendered version line and body text"},
    "Venue coordination record": {"content": "Rendered version line and body text"}
  }
}
```

Set `capture_json` to the temporary JSON file path. For an end-to-end run,
continue to [Nine-stage snapshot run](#nine-stage-snapshot-run) within ten
minutes of capture. To run the source check alone:

```bash
"$skill_env/bin/python" -B event-planning-coordination-brief/scripts/check_sources.py --notion-capture "$capture_json"
```

Each run writes `evidence-manifest.json`, the Notion extracts, and the published Sheet CSVs or permitted column extracts to a new run directory under `deliverables/snapshots/evidence/`. The manifest records every attempt, including failures, and separates the August 26 exercise date from the observed UTC timestamps. The checker verifies the hash of each saved file by reading it back. An undetermined floor-plan route is recorded as unverified with the referring page and no media hash. The Python command checks the capture URL, timestamp, versions, and content. The browser operator performs the live read and transfers the rendered extracts. The command always attempts the four Sheets and exits with status 1 if any source fails or remains unverified. Keep credentials, cookies, and session tokens out of the handoff file.

## Baseline comparison

Add `--baseline-draft` to write `baseline-comparison.md` in the same run directory. For this mode, include the planning-ceiling paragraph from **Event brief** and the case clock, room allocation, accessibility, and dietary-coordination paragraphs from **Venue coordination record**. The comparison uses the records retrieved during that invocation. It uses the expected numbers from the test notes only for the verification table.

## 261-person test scenario

Repeat the live Notion capture steps, then run:

```bash
"$skill_env/bin/python" -B event-planning-coordination-brief/scripts/check_sources.py \
  --notion-capture "$capture_json" --baseline-draft --scenario-headcount 261
```

The four Sheets are fetched again. The command saves `test-scenario-261.md` in a new run directory and preserves the baseline draft. The input is the total scenario headcount. Listed costs are references while scenario catering pricing is unverified.

## Nine-stage snapshot run

Include the planning-ceiling paragraph, case clock, room allocation,
accessibility, and dietary-coordination paragraphs in the live extract.
From the repository root, run the complete workflow:

```bash
"$skill_env/bin/python" -B event-planning-coordination-brief/scripts/check_sources.py \
  --notion-capture "$capture_json" --snapshots
```

The command reads the Sheets live and writes the current nine files under
`deliverables/snapshots/`. Predecessor paths are relative to the snapshot
directory. Evidence and artifact paths are relative to the repository root.
All snapshots share the evidence manifest's run ID. A previously validated
current chain is copied into `deliverables/history/<run_id>/` on replacement.

Exit codes for snapshot mode are **0 complete**, **1 partial**, **2 blocked**,
and **3 failed**. The run writes `vendor-comparison.csv`, `event-plan.md`,
`event-calendar.ics`, and `draft-communications.md` in `deliverables/`.
List-valued CSV cells and the approval-owner mapping are JSON. The CSV's
`cost_twd` is the planning total with allowances, before unconfirmed fees.
The plan uses tentative programme blocks. The calendar carries the supported
event window rather than individual activities, or a documented deferral
when that window fails the schedule check. Stage 08 traces how open items
affect the drafts. Stage 09 verifies the saved files and their hashes.

A missing official floor plan keeps spatial findings unverified. Its source
record labels the actual gap-assessment timestamp separately from retrieval.
