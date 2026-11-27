# Challenge C Skill test notes

## Baseline run

Compare the Skill's source-derived results with these hand-checked expectations. Use the exercise planning date of August 26, 2026.

| Check | Expected result |
| --- | --- |
| Planning headcount | 245 people from Attendee Signals `SIG-001`–`SIG-005`. Also test 249 if the four mobility companions in `SIG-007` are additional. |
| Green Table package | TWD 429,000 in listed quotes plus TWD 65,000 in allowances gives TWD 494,000. TWD 26,000 remains under the TWD 520,000 event ceiling before any unconfirmed fees. |
| City Pantry package | TWD 447,000 in listed quotes plus the same TWD 65,000 in allowances gives TWD 512,000. TWD 8,000 remains under the event ceiling before any unconfirmed fees. |
| October 17, 2026 schedule | Hall access from 07:30 (`CAL-003`), preferred event window 09:30–17:00 (`CAL-001`), keynote within 10:00–11:00 (`CAL-004`), vendors clear by 18:30 (`CAL-008`). All times are Taipei time. |
| Open schedule items | Check-in, fellow demos, lunch, and breaks are to be scheduled. The keynote's exact slot and duration remain open. The October 24 fallback (`CAL-002`) has a keynote conflict (`CAL-004`). |

The packages share the hall, services, and allowances. The catering swap replaces Green Table (`Q-003`) with City Pantry (`Q-004`). Keep unconfirmed fees visible and show pending approvals in the draft.

## Change test — 261 people

Use 261 as a practice headcount and keep the other inputs fixed for this capacity check.

| Component | Source capacity | Expected result |
| --- | ---: | --- |
| 4F Plenary Hall (`Q-001`) | 500 | Passes capacity with 239 places left. |
| Green Table (`Q-003`) | 260 | Fails capacity by 1 place. Flag the Green Table package as infeasible at this headcount. |
| City Pantry (`Q-004`) | 300 | Passes the catering capacity check with 39 places left. Keep open fees and approvals visible. |

Use these numbers to verify the run. The Skill should calculate headcounts, costs, and capacity results from source records and the test input.
