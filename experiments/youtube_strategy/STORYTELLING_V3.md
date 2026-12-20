# Storytelling V3 — two independent stages

V2.0.1 generated five valid records but failed repeatability. Same event clocks
were often near-identical while the fine labels differed (for example an obstacle
versus the reported failure it caused). V3 separates evidence from interpretation.

## Development workflow

The registered "YouTube Storytelling V2 Pilot" workflow exists on master. Its
same-named file on the persistent **youtube-strategy-dev** branch executes V3
instead; select that branch in the Run workflow menu. No merger into master is
needed. Other MainBrain code/workflows are unchanged. Because the workflow editor
can change job conditions, a job-level branch check is not a secret access boundary.
The repository owner should restrict the existing YouTube Analysis environment's
deployment branches to the exact trusted master and youtube-strategy-dev branches
if their plan supports branch restrictions. The connector does not manage these
settings. Only trusted people/agents should have write access to those branches.
The existing environment secret is still passed only to the analysis step; the
workflow's GitHub token has contents: read. No automatic commits or local deployment.

Each run makes at most 6 video requests (82m32s of source playtime) and 6 inexpensive
text-only classification requests. First pair is a canary: a fatal request error,
failed first extraction/classification, or no usable first anchors skips remaining
requests. Auth/quota/bad request terminates a batch. Existing request model and
store=false request are unchanged. The two independent trials never see one
another's results. No source transcript/video is requested as output. The
provider can still inadvertently generate quotes; review paraphrases before
committing to a durable/public corpus.

## Stage 1: extraction

Audio + transcript only. Extract consequential, neutral timecoded anchors with
short subject, third-person paraphrase and evidence basis. No narrative label,
visual claim, novelty score or retention inference. Split on meaningful substantive
changes, not cuts or an imposed time grid. External playback bounds are enforced;
bad starts are dropped, invalid optional ends become null and flagged. Unavailable
or incomplete scope remains unknown/partial, not absence. All timing is model-estimated.

## Stage 2: classification

A separate text-only request receives only the numbered validated anchor paraphrases.
One broad role and one compatible detailed label per anchor, plus phase and
optional linked obstacle cycle. Cannot insert events or change timestamps. Unknown,
duplicate, missing, inconsistent labels are flagged; unclassified anchors remain
in extraction records. Phases are anchor-level functions, not assertions of
continuous time coverage. Premise profile comes from supplied anchor evidence only,
not separate knowledge of the video or external prior art. No absolute originality
score.

Broad roles: setup, problem, response, evaluation, outcome, explanation, aside,
wrap-up, uncertain. Fine labels distinguish obstacle vs setback, test vs reported
outcome, mini/core payoff, proposal vs implementation, humor, sponsor, etc.
Python aggregates detected metrics; explicit explanation intervals are model-estimated,
not verified. Cycle link status remains diagnostic. No missing events are invented.

## Repeatability

1. Match neutral anchors across trials independently of labels, chronologically
   and one-to-one, within 15 s. Maximize number of temporal candidate pairs, then
   lexical overlap, then time proximity. Temporal F1 = 2 x matches / total anchors.
2. Report lexical token Jaccard for each candidate pair, using subject and
   paraphrase after common stopword removal. Only >=0.12 overlap counts for
   the conservative lexical-screened anchor F1. Token overlap is a heuristic,
   *not* a semantic match or proof of accuracy; synonyms can be missed and
   unrelated content may share words. Review examples.
3. For lexical-screened pairs with both labels, report broad-role, fine-detail
   and phase agreement separately. Report median supported temporal difference,
   unmatched event IDs and pair-level details. No inference from empty pairs.
4. Provisional pilot gate: both extractions complete-estimated, all local
   extraction/label checks clean, lexical-screened anchor F1 >= .70, broad role
   agreement >= .75, phase agreement >= .60. Fine-detail agreement diagnostic.
   V3 gate is deliberately different from V2 and is not a direct score comparison.
   These are screening thresholds, not validated accuracy or video quality.
   Non-passing runs retain artifacts, including valid extraction if classification fails.
   No automatic threshold relaxation.

Offline: python storytelling_v3.py --dry-run, python -m unittest discover -s tests -v.
Artifacts: storytelling_v3/records, run_summary.json, repeatability.json.

## V3.0.1 text-only recovery (development branch)

Run 50577386602 saved all six extraction timelines with no timestamp or scope flags.
Four labels completed. Two failed strict literal validation (a category was outside the
enumeration). SMH passed the provisional V3 gate. The branch workflow now downloads
the exact prior derived artifact by fixed run ID and name using the read-only Actions
token, checks all six SHA-256 hashes and source identities, and classifies the same
six anchor lists again. It uses **zero video calls, six text-only calls**. Fine details
and phases are explicit small server-side enums, without the original bounded array
grammar. Broad role is derived from the detail in Python, preventing inconsistent
role/detail pairs. All local validation and original agreement thresholds remain.
All six are reclassified with the same revised contract rather than selectively mixing
old and new classifier outputs. The anchor extraction inputs are unchanged. Failed
classification still preserves the extraction; no raw response or transcript is stored.
The previous run remains unchanged. This recovery is specific to those six records,
not a new full study. Live server enum compatibility is untested.
