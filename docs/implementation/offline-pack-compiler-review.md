# Offline pack compiler review

Claude Opus 5.5 (`claude-opus-5-5`) independently reviewed candidate `adc31da` without editing the
repository. The implementation is `dc210fc`, following the design at `9e8caeb`. The review found
no merge blockers or live security bypasses. The reviewer reproduced 59 compiler/profile tests and
audited the scope and verification rows in `decisions.tsv` against the implementation transcript.

[Full review](t3-thread://v2/915d6db7-1101-49e9-81d7-95a7cf696fd5/thread:delegated-task:command%3Amcp%3A03d6c1ba-1719-4636-b17a-7cb9a06126df%3Adelegate-task%3Aoffline-pack-compiler-review-20261109).

## Findings and root fixes

| Finding | Response |
|---|---|
| A date field accepted `max_length: 3`, making the format impossible to satisfy | Refuse length/bound overrides on formatted fields; clarify that JSON-schema compilation does not execute host Pydantic validators |
| Making a nullable field required still accepted null | Refuse required overrides on unions instead of silently changing their meaning |
| A capture timeout escaped as a traceback | Convert subprocess failures to a fixed error at the capture boundary; the CLI returns safe refusal JSON |
| Duplicate allowed actor roles appeared in the result | Refuse duplicate role entries |
| Privacy refusal test also contained an unrelated schema mismatch | Use the matching monitoring recipe and assert that privacy widening is the only diagnostic |

Four regression cases failed before the fixes: formatted/nullable restrictions, duplicate roles
and capture timeout. The corrected compiler then passed all 63 compiler/profile cases, including
both compatibility baselines and the actual CLI export/recompile/no-overwrite flow. Ruff passed.
The complete backend suite and final source scans are recorded in `decisions.tsv` after this check.
Small findings were fixed by the root; there was no second delegated review.

## Verification limits and next-phase work

- This is offline metadata. No runtime, release activation, strong customer identity, connection
  attestation or new business domain is implemented by these files.
- A collection-only or terminal-only recipe can finish without an effect. Missing declined/failed
  edges have no execution semantics yet. Both points are disclosed in the guide.
- Logical recipe IDs still need provider-compatible tool names before live use.
- Capture refuses socket connections, while DNS/UDP are not an OS sandbox. Only installed known
  application code is inspected; configured plugins are excluded.
- The source digest covers working-tree Python content and the lockfile, including untracked Python
  files if present. It is an offline staleness pin, not provenance or a historical executor binding.
- The salon reference preserves all raw role prompts, including disabled ones; its separate enabled
  role catalog supplies availability metadata. Live salon staff-route restrictions remain unchanged.
- The reviewer did not rerun the full Postgres suite or secret scans. Root verification supplies
  those results. Existing frontend and deployment code were unchanged and were not re-tested for
  this offline increment. Hosted CI and live providers remain unverified.

The review found the prior verification rows accurate in substance. Its wording note is that the
1,197-test run started before `dc210fc` was committed and tested content identical to that commit;
it did not run from a newly checked-out commit. No files changed during that run.
