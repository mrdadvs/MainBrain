# Measurement and hook validation pilot

The previous quantitative study asked a general-purpose model for numerical word and speech duration estimates. Repeats differed by ~20% in total estimated word count. This new workflow separates deterministic arithmetic, upstream transcription reliability, and semantic analysis. Old study files and workflows are unchanged.

## URL-first calibration

Open **Actions → YouTube Measurement & Hook Pilot → Run workflow** on the default branch. Keep the initial defaults (two original calibration videos, both profiles, two transcript trials). This sends six independent requests. The transcript request uses the documented timestamped transcript-only content layer and asks the model to align text to a fixed 30-second grid. The hook request asks for the opening 180 seconds using audio and sampled frames. Direct public YouTube URL support for these exact request settings must still be validated live.

The script counts returned words using the existing caption tokenizer; it never asks the model for numerical counts. It never writes or logs raw transcript text, stores only derived metrics and short original hook evidence paraphrases, and requests stateless API interactions. It validates time windows and distinguishes missing content from explicit no-speech. The provider's own policies still apply.

Two trials provide a **repeatability screen**, symmetric total count difference <=5%. This provisional engineering threshold is not an accuracy guarantee. Agreement may reflect the same underlying transcript or consistent omissions. Timing accuracy and word recognition need independent ground truth. Do not treat the result as a measured count of actual speech until compared against independently available captions or a verified transcript. Do not infer true speech-active WPM from caption timing or model estimates.

If the pilot is usable, rerun with selection `batch:quantitative-expansion` for the other six or `batch:quantitative-study01` for all eight; `profile` may select transcript or hook only, and `repeat` can be 1 if repeatability has been established. The API queue is limited to approved URLs and verified runtimes; no automatic retries or writes to the repository. The workflow uploads derived JSON even after partial failures. A successful step can include partial coverage, so inspect each record and repeatability screen before interpreting data.

## Hook characterization

Events have model-estimated playback timestamps, modality and short paraphrased evidence: project goal, visual proof, motivation, engineering challenge, stakes, first hands-on action, payoff anticipation and distinct open questions. Missing events are null, not zero. The opening's title alignment is characterized, not scored. Real audience retention is required to measure effectiveness. Model timestamps remain estimates, with one-second frame sampling and potentially missed brief content.

## Local media metrics (authorized files only)

For source video/audio you own or otherwise have permission to process, install FFmpeg/FFprobe and optional WebRTC VAD:

    python -m pip install webrtcvad-wheels
    python local_media_metrics.py /path/to/your_video.mp4 --srt /path/to/matching_captions.srt

Use `--skip-vad` or `--skip-scenes` if only one direct measurement is needed. It decodes PCM and runs WebRTC VAD on 30 ms frames, and uses FFmpeg scene threshold on adjacent decoded frames (scaled to 320 px). VAD can mistake noise/music for speech; threshold-based scene candidates are not exact editorial cuts. Output contains measurements, never the media or verbatim subtitle text. If using captions, ensure they match the edit; counts are exact for parsed non-rolling SRT text under its tokenizer, not inherently exact acoustic truth.

We have no access to raw audio or frame arrays via the existing URL-to-Gemini runner, so the direct local-media algorithms cannot run on those YouTube URLs. Do not use a downloader to bypass platform restrictions. Use source files, authorized exports, or legitimately obtained captions. For true timestamped ASR on an authorized audio file, a dedicated transcription engine is another next step. Gemini's audio transcription API is documented at https://ai.google.dev/gemini-api/docs/speech-to-text (audio-file inputs, not assumed to support YouTube URLs).

## Testing and documentation

    python -m unittest discover -s tests -v
    python measurement.py --dry-run

The default dry run requests two transcript trials and one hook analysis per video, 3,604 seconds of requested video spans. Actual provider billing and quotas may differ. Google API behavior: https://ai.google.dev/gemini-api/docs/video-understanding and https://ai.google.dev/gemini-api/docs/interactions.

Offline validation checks word counting, partial/missing bins, duplicate text, repeatability, no raw transcript artifacts, hook time bounds, safe request selection and VAD frame aggregation on mocked classifications. A local two-color synthetic media test confirmed one scene-change candidate at the exact generated 1-second transition. Actual WebRTC classification and live URL calls have not been exercised in the offline environment.

## Cue-first revision (0.2)

The live calibration returned identical word counts in the first 26 chalk-video bins, but 144 vs 596 words in the last 19 seconds; the hoop's last 13 seconds contained 528 words. Both full-video results are invalid as aligned measurements. This is evidence of tail alignment failure, not evidence of an accurate transcript.

The same manual workflow now runs `measurement_cues.py`, which no longer sends a target runtime or window grid in the transcript request. It asks the model to return the original timestamped cue labels and their associated text. Python preserves timing diagnostics, parses explicit source-clock formats, checks ordering, duplicate cues, overlaps and runtime bounds, then allocates words by cue start (or uniform word midpoints if the source includes an end). No word-level timing is claimed. An unexpectedly dense window (>350 WPM, with a 12-word minimum allowance for very short end windows) fails the plausibility screen. The code saves counts and diagnostics, never transcript text; it suppresses full-video and opening WPM when quality flags exist. Agreement alone is not transcription accuracy. Zero allocated words does not establish silence, and the provider's completeness claim remains unverified. Repeat trials require both runs to pass plausibility and agree within 5% total count and 10% first-90s count (provisional thresholds).

Hook events now use MM:SS clocks. Out-of-scope/invalid events are omitted and counted in diagnostics, retaining valid events but marking the result partial and the workflow non-passing. The prior pilot implementation and its results are preserved; the workflow outputs to a separate measurement_cues directory.

Run locally: `python measurement_cues.py --dry-run`. The default calibration remains the same two videos, both profiles, two transcript trials. Compare against a matching independently acquired caption export before relying on exact word counts.

## Targeted start-only retest (0.2.1)

The cue-first expansion produced two repeatable raw transcript totals for every video, but the pool stick, unpickable lock and automatic hoop videos failed one or both interval quality screens. The isolated **YouTube Transcript Retest** manual workflow runs exactly these three videos, two start-only transcript trials each (six requests, 6,138 seconds of requested video span). It does not rerun hooks or other videos and has no configurable inputs.

The requested response schema now excludes end timestamps altogether. The runner uses the existing source-time parser and validation, checks ordering, duplicates, playback bounds, implausible density and repeatability, and allocates the words in each cue to its source-start bin. Unlike interval-based allocation, no cue end or individual word times can be inferred. Start-only first-90-second density is therefore approximate and may shift around bin boundaries relative to the previous protocol. Preserve both protocols and treat comparisons as exploratory until independently validated against actual timed captions. Passing these checks is NOT verification of the model's transcription accuracy.

Local dry run: `python measurement_cues.py --selection=batch:cue-retest --profile=transcript --repeat=2 --start-only --dry-run`.

Outputs are isolated under data/measurement_starts; only derived JSON is uploaded, including rejected measurements for diagnosis. No API requests or raw transcript storage occur during offline tests. The existing Measurement & Hook Pilot workflow retains its original behavior.
