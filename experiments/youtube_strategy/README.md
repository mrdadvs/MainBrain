# YouTube Strategy pilot (v0.1)

A self-contained experiment for the MDV repository. It uses the public-video URL input of Gemini's Interactions API, not downloaded YouTube videos. No MainBrain service, dependency, or deployment is modified.

## First run on a computer
1. Get a Gemini API key from https://aistudio.google.com/app/apikey. Use a free-tier project without billing if you want to avoid charges. Never commit the key.
2. From this directory, create a Python 3.12 virtual environment and activate it.
3. Run `python -m pip install -r requirements.txt`, then `python -m unittest discover -s tests -v`.
4. Run `python characterize.py --dry-run` to review the sample.
5. Set GEMINI_API_KEY as an environment variable locally, then execute `python characterize.py --limit 1 --fps 1`. PowerShell: `$env:GEMINI_API_KEY = Read-Host "Gemini API key"` (use a trusted local terminal; unset the variable when finished). Do not paste the key into chat.
6. Inspect the output and compare the MrDadVs timeline with the actual video. If useful, repeat with `--limit 3`. Already validated identical results are skipped. A changed model, prompt, schema version, or FPS creates a separate characterization.

## GitHub Actions (manual activation only)
- First review existing MDV workflows so adding this experiment cannot trigger unintended production work. Keep this on a separate branch initially.
- Review the manually triggered workflow at `.github/workflows/youtube-strategy-pilot.yml`. It is on the pilot branch only at first. The workflow must be present on the default branch for normal workflow_dispatch availability; do not merge without reviewing all existing CI/deployment triggers. The default branch remains unchanged until an explicit merge.
- Create a GitHub Actions environment called `YouTube Analysis`, restrict it to approved branch(es), and add MDV_GEMINI_API as an **environment** secret (the workflow maps it to the runtime variable GEMINI_API_KEY). If required reviewers are enabled, approve the run explicitly. Avoid broad repo secrets for a shared production repository.
- Open Actions > YouTube Strategy Pilot > Run workflow. Start with limit=1 and fps=1. No schedule or push trigger is included.
- The workflow has read-only repository permissions. It uploads validated JSON and a run summary as an artifact. After inspecting, commit the result files to a dedicated research branch; no automatic writes to the MDV repository.
- Confirm available GitHub Actions minutes and Gemini model quotas first. The free-tier API limit is not a guarantee of throughput. No model fallback or paid upgrade is attempted.

## What is recorded
- Known provenance: URL, creator/title as listed in the input manifest, model, requested visual FPS, prompt SHA, timestamp, usage when exposed by SDK.
- Estimated, model-derived observations: non-overlapping narrative beats, notable timestamped events, story promise, hook and payoff, technical exposition, editing and audio.
- No private retention/CTR metrics or guessed performance classification. No raw media or verbatim transcripts. Video metadata in the manifest is for calibration only.

MainBrain is a public repository: branches, commits, CI logs, and artifacts may be visible to others with repository read access. The pilot uses public video URLs only; do not add private analytics, unpublished footage, credentials, or private business research. Use private storage or a separate private repository for results that should not be public.

The JSON files are the reusable database. Join separate verified performance snapshots later, matching the video ID, upload age and content type; do not infer that storytelling caused view differences. Do not aggregate YouTube API Data in violation of API policies. Use authorized metadata sources and honor their storage/usage rules.

## Calibration
MrDadVs is first because Ryan can check the observed evidence firsthand. The other two are comparators, not designated outliers. Record time errors and missed beats. If the model omits significant sections or its timestamps are unreliable, adjust the prompt, or try a different FPS/model after reviewing quotas. Sampling does not establish exact cut counts, audio levels, or frame-accurate timing.

## Documentation
- https://aistudio.google.com/docs/video-understanding
- https://aistudio.google.com/docs/get-started
- https://aistudio.google.com/docs/pricing
- https://docs.github.com/en/actions/concepts/security/secrets

Live API behavior requires a real key; the local tests mock the API and do not incur charges. The public URL feature is preview and may change.
