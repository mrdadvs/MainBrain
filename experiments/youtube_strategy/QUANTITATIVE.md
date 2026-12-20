# Quantitative audiovisual study (v0.1)

This is an independent experiment alongside the v0.2 narrative-characterization pipeline. It does not regenerate or change existing narrative JSON. Use the **YouTube Quantitative Pilot** manual workflow.

## Selection

- `batch:quantitative-pilot` (default): FDYqlQKaD1w and myO8fxhDRW0. Two matched-duration calibration videos, two independent profiles each = at most four requests.
- `batch:quantitative-expansion`: six remaining Study 01 videos, including the automatic hoop that did not pass narrative event validation.
- `batch:quantitative-study01`: all eight approved study videos, useful when intentionally rerunning the whole study.
- An exact approved manifest video ID selects a single video.

Profile `both` is default. Use `audio` or `visual` to rerun just a missing/failed profile, not both. All selected entries must have external runtime metadata. The original 12-video/3-hour source-duration caps still apply; selecting both profiles means up to two requests per video, not a guarantee of daily Gemini allowance. Calls are sequential and stop on API quota or authorization errors. Results are independent and atomically saved; the run summary is checkpointed after each profile. No raw videos or full transcripts are downloaded or stored. No automatic Git commits.

## What is measured

Audio requests static content layers audio and transcript. Visual requests static frames only, at 1 FPS. The Google documentation describes these layer selectors: https://aistudio.google.com/docs/video-understanding#video-content-layers. Exact support for public YouTube URLs and the selected model must be verified on the live pilot. If a layer combination is unavailable, do not silently fall back or report counts as transcript-based.

Both profiles receive a server-generated 30-second grid derived from the approved runtime, with a shorter final window where needed. They return numerical estimates keyed by grid index, not self-estimated timecodes. Duplicate, invalid, or out-of-range indices and impossible time allocations are rejected. Missing windows stay unavailable and are not interpolated.

### Audio

- Estimated intelligible spoken words, speech seconds, music-without-speech seconds and quiet seconds for each window. Other non-speech audio is the remaining time.
- Computed words per full-video minute (only when every window is observed), words per observed video minute, words per speaking minute, and speech and analysis coverage.
- Per-window WPM and confidence.
- The word count basis is a model report; a model-returned count is **not** a directly measured count of words, even when a transcript layer was requested. Derived rates are deterministic arithmetic over estimated counts and durations.

### Visual

- Estimated seconds primarily depicting presenter to camera, hands-on build, prototype testing/demonstration, technical diagrams/CAD/code, graphics/text or other visuals.
- Successful proof/demo duration is a subset of prototype/demo time, not an additional primary category.
- Coarse estimated visual changes between adjacent sampled frames inside individual windows; not a verified shot count or cuts per minute. At 1 FPS short cuts can be missed and movement may be confused with a transition.
- Shares use observed windows only and do not silently rescale missing data to the full video.

## Deterministic calibration from a caption file

If the channel owner supplies an SRT matching the published edit, use:

`python caption_metrics.py owned-video.srt --duration-seconds 799`

This counts parsed caption words directly under a documented tokenizer, excludes bracketed sound cues and markup, and emits numerical statistics only. Non-overlapping, non-rolling cues are required. The total count is exact for the supplied caption text, not necessarily verbatim spoken words. Word allocation into 30-second bins assumes uniform word timing inside individual cues; cue display duration is not speaking duration. Do not commit the caption input or source dialogue. Use this to check the Gemini estimate on an owned video before treating comparative WPM as reliable.

## Verification

`python -m unittest discover -s tests -v`

`python quantitative.py --selection=batch:quantitative-pilot --profile=both --dry-run`

`python quantitative.py --selection=batch:quantitative-expansion --profile=both --dry-run`

The v0.1 output schema and prompt provenance are recorded separately for each numerical profile. Store results in GitHub artifacts, then spot-check several bins (particularly the opening and a montage) before treating them as research data. Do not confuse a schema validation pass with accuracy of model estimates.

Once the pilot passes, run the remaining batch without additional source code changes. The quantitative workflow uses the same existing read-only GitHub Actions permissions, protected secret environment, concurrency group, and manually triggered execution as the narrative workflow.
