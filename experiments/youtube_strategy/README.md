# YouTube Strategy pilot (v0.2)

A self-contained experiment for the MDV repository. It uses the public-video URL input of Gemini's Interactions API, not downloaded YouTube videos. No MainBrain service, dependency, or deployment is modified.

## First run on a computer
1. Get a Gemini API key from https://aistudio.google.com/app/apikey. Use a free-tier project without billing if you want to avoid charges. Never commit the key.
2. From this directory, create a Python 3.12 virtual environment and activate it.
3. Run `python -m pip install -r requirements.txt`, then `python -m unittest discover -s tests -v`.
4. Run `python characterize.py --dry-run` to review the sample.
5. Set GEMINI_API_KEY as an environment variable locally, then execute `python characterize.py --limit 1 --fps 1`. PowerShell: `$env:GEMINI_API_KEY = Read-Host "Gemini API key"` (use a trusted local terminal; unset the variable when finished). Do not paste the key into chat.
6. Inspect the output and compare the MrDadVs timeline with the actual video. If useful, verify the comparator runtimes from YouTube playback or another authorized metadata source, record their integer seconds and source in the manifest, then repeat with `--limit 3`. The batch fails before any Gemini requests if a selected runtime is missing. Already validated identical results are skipped. A changed model, prompt, schema version, verified runtime, or FPS creates a separate characterization.

## GitHub Actions (manual activation only)
- First review existing MDV workflows so adding this experiment cannot trigger unintended production work. Keep this on a separate branch initially.
- Review the manually triggered workflow at `.github/workflows/youtube-strategy-pilot.yml`. It is on the pilot branch only at first. The workflow must be present on the default branch for normal workflow_dispatch availability; do not merge without reviewing all existing CI/deployment triggers. The default branch remains unchanged until an explicit merge.
- Create a GitHub Actions environment called `YouTube Analysis`, restrict it to approved branch(es), and add MDV_GEMINI_API as an **environment** secret (the workflow maps it to the runtime variable GEMINI_API_KEY). If required reviewers are enabled, approve the run explicitly. Avoid broad repo secrets for a shared production repository.
- Open Actions > YouTube Strategy Pilot > Run workflow. The current default selection is `batch:mdv-smh-early-01` (six new videos; 99:30 of source video); leave fps=1. To rerun a single approved video, set selection to its exact ID, for example FDYqlQKaD1w. Future named batches are defined by matching study_batch values in the manifest. Only approved manifest entries can run. The legacy --limit and --video-id CLI flags remain available. No schedule or push trigger is included.
- The workflow has read-only repository permissions. It uploads validated JSON and a run summary as an artifact. After inspecting, commit the result files to a dedicated research branch; no automatic writes to the MDV repository.
- Confirm available GitHub Actions minutes and Gemini model quotas first. The free-tier API limit is not a guarantee of throughput. No model fallback or paid upgrade is attempted.

## What is recorded
- Known provenance: URL, creator/title as listed in the input manifest, externally verified duration and duration source, model, requested visual FPS, actual per-video prompt SHA, timestamp, usage when exposed by SDK.
- Estimated, model-derived observations: non-overlapping narrative beats, notable timestamped events, story promise, hook and payoff, technical exposition, editing and audio.
- No private retention/CTR metrics or guessed performance classification. No raw media or verbatim transcripts. Video metadata in the manifest is for calibration only.

MainBrain is a public repository: branches, commits, CI logs, and artifacts may be visible to others with repository read access. The pilot uses public video URLs only; do not add private analytics, unpublished footage, credentials, or private business research. Use private storage or a separate private repository for results that should not be public.

The JSON files are the reusable database. Join separate verified performance snapshots later, matching the video ID, upload age and content type; do not infer that storytelling caused view differences. Do not aggregate YouTube API Data in violation of API policies. Use authorized metadata sources and honor their storage/usage rules.

## Named study batch: MDV vs. early Stuff Made Here

The first expanded group adds 2 MrDadVs titles and 4 Stuff Made Here titles (6 new requests, 99:30 source runtime at 1 FPS). Earlier valid chalk and Moving Hoop artifacts can be reviewed alongside these six; no need to pay quota for those two again. Keep exactly the v0.2 analysis prompt, model, schema and visual sampling rate to compare methodology.

A selected group must have verified runtime metadata for every entry, and is capped at 12 videos and 3 hours of source footage per invocation. These are local safeguards, not a guarantee of Gemini allowance; the workflow still stops on authorization and quota errors. Processing is sequential; the run summary is checkpointed after each item, and results that pass validation are retained even if other items fail. The characterization step has a separate 40-minute timeout so GitHub can attempt artifact upload before the 50-minute job timeout. A batch with any failed or skipped item reports failure while preserving partial success.

`python characterize.py --selection=batch:mdv-smh-early-01 --dry-run` lists the complete selection and total runtime without using Gemini.

## Calibration

**v0.2 duration regression:** The first run of FDYqlQKaD1w incorrectly reported 22:19; the channel owner verified 13:19 (799 seconds) from YouTube playback. Do not use the v0.1 timeline for research. v0.2 supplies that external duration in the prompt, requests MM:SS timecodes, parses those to integer seconds in code, and preserves the original timecode strings. Returns beyond the supplied duration, malformed timecodes, overlapping beats, and gaps/endpoints inconsistent with complete coverage are rejected without writing a characterization. Partial/uncertain coverage may have gaps but must still be bounded. No timestamps are silently rescaled. The input manifest requires a trusted duration before sending a request.

The channel owner spot-checked the v0.2 chalk video: prototype reveal, drawing setback, and fluid experimentation were broadly accurate. At 13:12 the model mislabeled a humorous callback/end scene as a CTA/phase-two teaser. Treat the event classification as provisional; do not count it as a confirmed CTA. Preserve the original characterization as model output, with this separate review note.

The Stuff Made Here comparator is selected for high lifetime views, not proven relative first-week or first-month performance. Two independent public channel listings report 13:43 (823 seconds); a third differs by one second. Verify runtime against playback when possible. For direct comparability, this run keeps v0.2's prompt, schema, model, and 1 FPS unchanged.

Timestamp range validation is not semantic alignment verification. Even a successful v0.2 run must be spot-checked against playback (e.g. the start of the first major build, a setback, and the final reveal). Do not interpret schema validation or a high model confidence label as measured timestamp accuracy. Artifacts are provisional until reviewed.

MrDadVs is first because Ryan can check the observed evidence firsthand. The other two are comparators, not designated outliers. Record time errors and missed beats. If the model omits significant sections or its timestamps are unreliable, adjust the prompt, or try a different FPS/model after reviewing quotas. Sampling does not establish exact cut counts, audio levels, or frame-accurate timing.

## Documentation
- https://aistudio.google.com/docs/video-understanding
- https://aistudio.google.com/docs/get-started
- https://aistudio.google.com/docs/pricing
- https://docs.github.com/en/actions/concepts/security/secrets

Live API behavior requires a real key; the local tests mock the API and do not incur charges. The public URL feature is preview and may change.
