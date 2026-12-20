# Narrative characterization prototype (V2)

Purpose: compare the storytelling of maker videos without pretending that a shot count,
word count, or model rating is a measure of retention. The prototype is separate from
the existing characterization and transcript pipelines; nothing is deployed to MainBrain.

## Run

After review and merge, manually dispatch **YouTube Storytelling V2 Pilot** on the
default branch. No inputs to select. It uses the existing YouTube Analysis environment
and MDV_GEMINI_API secret. Six sequential Gemini calls (82m32s of source playback total,
not wall time), two independent, identical requests per video:

| Video | Runtime | Purpose |
|---|---:|---|
| MrDadVs original chalk robot | 13:19 | Owner-reviewed anchor |
| MrDadVs Kirby robots | 14:14 | Different project and story |
| Stuff Made Here moving hoop | 13:43 | High-view comparator (external sources differ by 1s) |

Run locally without any API key with `python storytelling_v2.py --dry-run`.
The real run uses the existing configured Gemini model, canonical YouTube URLs, and
requests audio + transcript only, no frames. Each trial is a fresh interaction with
store=false requested; no conversation state or previous trial is passed. This is not
a promise about provider-side caching, policies or input fidelity. An auth/quota or bad-request error stops the batch. The first request is a canary:
if it fails for any reason, the remaining five are skipped. Provider error messages
are classified into fixed, safe diagnostic categories, never logged raw. Results are Actions artifacts (not automatic commits to the repository).
Workflow secrets are passed only to the analysis step, with read-only repository
permissions. No raw media or full transcript is intentionally saved. Evidence is requested
as short paraphrases and limited by schema; a model could still produce inadvertent quotes.
Review derived outputs before adding them to a durable/public database.

## V2.0.1 transport repair

The initial live V2 run returned six provider BadRequestError responses and no records.
Exact cause was not retained. Gemini documents rejection of over-complex constrained
output schemas; the bounded arrays and numerous enum alternatives are a plausible
cause, not a confirmed diagnosis. The wire schema now has just structural types and
required keys; full label, length, and count constraints remain enforced strictly by
local Pydantic validation and requested in the prompt. A successful first request
continues as trial 1, so the total budget remains six. No changes to the source videos,
metrics, model, secret or repeatability thresholds.

## What is measured

* Premise: goal, motivation, mechanism, surprising combination, promised payoff,
  relatability, demonstrability, replicability, execution distinction, speaker's own
  originality claims, evidence. Null where unknown. No absolute originality score.
* Macro arcs: flexible, non-overlapping narrative-purpose phases with source-clock
  start/end and paraphrased evidence. Unmarked gaps remain unmarked.
* Story beats: consequential narrative events (premise, stakes, challenges, proposed
  solutions, attempts, tests, setbacks, discoveries, payoffs, reflection, humor and
  interaction, etc.). Multiple distinct beats can share a time. IDs link related
  obstacles and their associated actions/results. Each beat has evidence basis and
  model-estimated confidence. A narrated attempt is not an observed physical attempt;
  these are publication-order events, not engineering chronology.
* Derived metrics: first detected events, elapsed time from challenge to first narrated
  attempt/test, intervals between detected mini-payoffs, first teaser to first
  subsequent detected final payoff (not always the same promise), contiguous explicit
  technical-explanation intervals, and detected event density. Counts are not exhaustive,
  absent markers are not proof of absent events, and partial records are not directly
  comparable. No claim of measured audience response, cuts, shot lengths, or visual reveals.

Timestamps are model-estimated against externally recorded playback duration; bounds
are validated, not independently synchronized to speech. Out-of-range beats/arcs,
overlapping macro arcs, unresolved links and malformed intervals are excluded or flagged.
Valid starts are retained when only an optional end is invalid. No missing ends are
invented. A complete-estimated scope is the model's self-report, not an input coverage guarantee.

## Calibration and quality gate

`records/<video_id>-trial-<n>.json` gives each independent characterization;
`run_summary.json` records success/skip/failure; `repeatability.json` aligns the same
beat type across trials using one-to-one chronological matching within 15 seconds,
maximizing matches then minimizing timing differences. F1 is 2 × matched / total
detected across the two runs; both-empty is unknown. It also reports individual event IDs,
unmatched markers, median timing error, per-type counts, and challenge-linked cycle statuses
(independent trial IDs are not assumed equivalent). Macro agreement is same-label
intersection divided by union of covered macro intervals, excluding shared gaps.
Cycle status agreement is diagnostic, not part of the gate.

Provisional screens: both trials complete-estimated and free of quality flags,
major-beat F1 >= .75, all-beat F1 >= .70, macro-label agreement >= .60.
These thresholds are pilot decisions, not empirical accuracy standards. A failed
screen marks the job failed but preserves any valid derived artifacts for review;
it is not evidence that a video has bad storytelling. A pass is only evidence of
model consistency, never proof that the labels or times are correct.

Next: review the matched and unmatched beats against the actual videos with the
owner. Spot-check silent demonstrations with visual analysis only where needed,
then adjust taxonomy and tolerances before expanding to regular/outlier samples.
Compare premise characteristics against an independently researched corpus before
attempting relative originality rankings. Separate story and premise from video age,
channel size, thumbnail/title and actual audience-retention evidence. Do not convert
repeatability into a story-quality score.
