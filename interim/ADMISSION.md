# Admission

Each incident's Sim Hours Admission result and the date it passed. The package (`world.yaml` plus
`scenarios/<id>/`) was uploaded on the project page (Upload package (zip) → Check → Save drafts), then
each scenario was put through the project's Check, which runs Admission. Sim Hours stores every id
with the author's handle in front; the plain ids are below. Fewer than three admitted incidents caps
the interim at the floor.

## World

`software/copperline-agent-platform` @0.1.0, saved 2026-12-09. Project checklist on 2026-12-09:

| Item | Result |
|---|---|
| The world compiles | passed |
| The world is in the target domain | passed (software) |
| The world has observability | passed (change-log, request-log) |
| Enough components | passed (8 of 6) |

## Incidents

| ID | Incident | Sim Hours id and version | Admission result | Date passed |
|---|---|---|---|---|
| S1 | Six sessions overrun the shared key's rate limit | `shared-key-429s` @1.0.3 | admitted (1.0.1 failed `clean_world_shows_symptom`; 1.0.2 graded 60 in submission 1) | 2026-12-09 |
| S2 | A sub-task prompt prefix keeps the cache cold | `subtask-prefix-cold-cache` @1.0.2 | admitted (1.0.0 failed `clean_world_shows_symptom`; 1.0.1 graded 60 in submission 1) | 2026-12-09 |
| S3 | A provider failure is scored as a failed task | `provider-failure-scored` @1.0.3 | admitted (1.0.1 failed `clean_world_shows_symptom`; 1.0.2 graded 60 in submission 1) | 2026-12-09 |
| S4 | Two cost readings disagree because usage fields differ | `usage-fields-differ` @1.0.1 | admitted (1.0.0 graded 60 in submission 1) | 2026-12-09 |

Submissions: 1 (2026-12-09 15:08 UTC, the versions noted above as graded) got 60/100; 2 (2026-12-09, the versions in the table) also got 60/100 from the AI grader. No submissions left.
