# YouTube Strategy automatic job requests (development only)

The separate **YouTube Strategy Auto** workflow listens for changes to
`experiments/youtube_strategy/run_request.json` on the exact branch
`youtube-strategy-dev`. It does not run for an ordinary code commit and does not
modify master or the registered manual workflow. Commit implementation changes
first, inspect/test, then commit a new unique request ID as the final commit.

Request version 1 has exactly three keys:
```json
{"version": 1, "request_id": "smoke-0001", "mode": "smoke"}
```

The mode is a strict allowlist; no arbitrary command, source URL, model, branch,
or API key can be specified.

| Mode | Maximum video calls | Maximum text calls |
|---|---:|---:|
| smoke | 0 | 0 |
| storytelling-calibration | 6 (three approved videos x two trials) | 6 |
| reclassify-saved | 0 | 6 (six existing hash-verified anchors) |

Fresh calibration uses the V3 extraction and revised V3.0.1 classifier from the
previous manual study. Reclassification is fixed to the exact saved extraction
artifact and SHA-256 hashes; it does not use arbitrary prior run IDs.

The smoke job has no Gemini secret or environment access. The guard has
repository contents/actions read only and checks the push branch, attempt number,
actual job-request file change (single commit or before SHA available), and rolling
24-hour number of *all* push runs of this exact workflow from the GitHub API. If
the guard can't verify the run identity/total, it fails closed. There are at most
four automatic requests accepted per rolling 24h by this guard, including smoke,
failed or cancelled requests; manual workflows and other repositories are NOT
counted. This is a local project guard, not an account-wide Gemini budget.
A run cannot be automatically re-executed at a higher attempt number; issue a new
unique request for an intentional retry, subject to the cap. No workflow commits
code or launches subsequent workflows. The shared concurrency group prevents
simultaneous auto/manual YouTube Strategy analysis. GitHub job and step timeouts
and the analysis quota/auth early-stop logic remain in place. Results stay in
read-only-token workflow artifacts; no MainBrain access or deployment.

Live analysis uses the existing YouTube Analysis environment only. The previously
recommended environment deployment branch allowlist remains important: workflow
code/branch conditions can be changed by a trusted editor, so those conditions
are not an independent secret boundary. Repository owner must retain final
review of master/production changes. Do not add unrestricted secrets to the
request file. Run cap and source duration caps are not a promise that Gemini's
free tier cannot be exceeded; monitor provider usage separately.

The initial launch is a smoke test. Connector-authenticated commits may or may
not emit the required push event; verify the actual GitHub run and smoke receipt.
Automatic dispatch only removes the manual launch during an active agent turn;
it is not an always-running agent, continuous background loop, or scheduler.
