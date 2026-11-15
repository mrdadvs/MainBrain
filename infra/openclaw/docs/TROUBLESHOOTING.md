# MainBrain OpenClaw Troubleshooting (Verified Fixes)

Focused on issues we actually hit and the working resolution.

## 1) `.env.local` vs running container environment

**Symptom**
Config dry-run fails with missing env secret refs (for new Discord account token).

**Cause**
`openclaw-gateway` only sees environment injected at container start (compose env/`env_file`), not host-only edits in `.env.local` unless wired and restarted.

**Verified fix**
Use OpenClaw secret store for additional bot tokens:

```bash
docker exec -i openclaw-gateway \
  openclaw secrets store set DISCORD_<AGENT_KEY>_BOT_TOKEN \
  --kind secret --value-file -
```

Then reference token as:

```json5
token: { source: "store", provider: "default", id: "DISCORD_<AGENT_KEY>_BOT_TOKEN" }
```

---

## 2) Wrong config file edited

**Symptom**
Edits in repo template do not change live behavior.

**Cause**
Live gateway reads mounted runtime config, not template file.

**Verified fix**

```bash
docker exec openclaw-gateway openclaw config file
# /home/node/.openclaw/openclaw.json
```

Host path is `data/openclaw/state/openclaw.json` via bind mount.

---

## 3) MCP transport mismatch (stdio vs HTTP)

**Symptom**
Custom HTTP wrapper path was unreliable; tool usage unstable.

**Cause**
Non-minimal custom transport layer added failure surface.

**Verified fix**
Use official MCP Streamable HTTP transport in `mcp_server_http.py`, reusing existing `mcp_server.py` tool handlers, with:
- health endpoint
- DB check at startup
- `mcp.servers.videodb.transport = "streamable-http"`
- URL `http://videodb-mcp:9001/mcp`

---

## 4) Docker networking / DB hostname

**Symptom**
MCP container cannot reach PostgreSQL.

**Cause**
Network path or hostname mismatch.

**Verified fix**
- Keep gateway on `openclaw_openclaw-network`.
- Attach `videodb-mcp` to both:
  - `openclaw_openclaw-network` (for gateway -> MCP)
  - `postgres_default` (for MCP -> DB)
- Use DB host reachable on `postgres_default` (`mainbrain-postgres`).

---

## 5) Tools registered but not actually called

**Symptom**
Agent replies in text without invoking MCP tool.

**Cause**
Tool catalog presence alone is insufficient; model may still choose no tool.

**Verified checks**
- Confirm per-agent allowlist in config.
- Confirm runtime trace includes actual `tool.call`.

```bash
docker exec openclaw-gateway openclaw sessions tail --agent <agent-id> --tail 80
```

Look for:
- `tool.call ... <expected_tool>`
- `tool.result ... ok`

---

## 6) Tool permissions and runaway subagents

**Symptom**
Agent loops/delegates unexpectedly (session explosion).

**Cause**
Over-broad tool surface (e.g. `sessions_spawn`/generic messaging tools) for a narrowly scoped agent.

**Verified fix**
- Restrict tools to required MCP tools only.
- Remove unrelated control/delegation tools for that agent.
- Keep explicit account binding for deterministic routing.

---

## 7) Provider rate limits during churn

**Symptom**
Slow/failing runs, repeated retries, unstable behavior.

**Cause**
High run churn from recursive/delegated behavior.

**Verified fix**
- Cancel only active runaway parent/children.
- Re-test with one clean session and strict timeout.
- Do not run parallel retries during diagnosis.

---

## 8) Model behavior differences

**Symptom**
`gpt-4o-mini` returned text without tool call in this workload.

**Verified result**
- Same agent/tool config with `openai/gpt-6-luna` successfully called `videodb__search_transcripts` and returned expected VideoDB result.

**Operational guidance**
- Treat model selection as part of tool reliability testing.
- Validate with real `tool.call` trace, not only final text.

---

## 9) Discord allowlists / mention gating / account routing

**Symptom**
Bot connected but not responding in intended channel or responding in wrong scope.

**Cause**
Missing/incorrect guild channel allowlist, mention policy, or account->agent binding.

**Verified fix**
- For each account under `channels.discord.accounts.<id>`:
  - `groupPolicy: "allowlist"`
  - `guilds.<guildId>.channels.<channelId>.enabled: true`
  - `users` allowlist (if required)
  - `requireMention: true`
- Add binding:
  - `match.channel = "discord"`
  - `match.accountId = "<account-id>"`
  - `agentId = "<agent-id>"`
- Validate:

```bash
docker exec openclaw-gateway openclaw channels status --json --probe
docker exec openclaw-gateway openclaw config get bindings --json
```

---

## 10) GoPro SD remount not visible in `videodb-mcp`

**Symptom**
- Host can read `/mnt/gopro/DCIM`.
- `docker exec videodb-mcp ls /mnt/gopro/DCIM` returns `Input/output error` after card removal/reinsert.

**Cause**
- Binding `/mnt/gopro` directly can pin the container to a stale mount instance after unmount/remount cycles.

**Persistent fix**
- Bind the shared parent `/mnt` into `videodb-mcp` as read-only with `rslave` propagation.
- Keep `/mnt/nas` as a dedicated read-write bind for imports.

In [docker-compose.yml](/home/mdv/mainbrain/infra/openclaw/docker-compose.yml):
- `source: /mnt` -> `target: /mnt`, `propagation: rslave`, `read_only: true`
- remove direct `/mnt/gopro` bind

This survives reboot because the Compose config is persistent and the service uses `restart: unless-stopped`.

**Safe rollout (job-aware)**
1. Verify no active import/characterization jobs:
   ```bash
   docker exec videodb-mcp sh -lc 'python - <<\"PY\"
   from sqlalchemy import create_engine, text
   from db import DATABASE_URL

   engine = create_engine(DATABASE_URL)
   with engine.connect() as conn:
       p = conn.execute(text(\"SELECT status, COUNT(*) FROM processing_jobs WHERE status IN ('pending','running') GROUP BY status ORDER BY status\")).fetchall()
       i = conn.execute(text(\"SELECT status, COUNT(*) FROM import_jobs WHERE status IN ('pending','running') GROUP BY status ORDER BY status\")).fetchall()
   print(\"processing_active\", p)
   print(\"import_active\", i)
   PY'
   ```
2. Recreate only `videodb-mcp`:
   ```bash
   docker compose -f infra/openclaw/docker-compose.yml up -d --no-deps --force-recreate videodb-mcp
   ```

**Verification**
```bash
# Container sees current card
docker exec videodb-mcp ls /mnt/gopro/DCIM

# Librarian MCP source discovery
docker exec videodb-mcp sh -lc 'python - <<\"PY\"
from mcp_server import list_import_sources_impl
res = list_import_sources_impl()
print(res.content[0].text)
PY'
```

For hot-plug validation, unmount/remount the card on host, then rerun the two verification commands above without restarting `videodb-mcp`.

---

## 11) Characterization fails with read-only `/mnt/mainbrain_media`

**Symptom**
- Import succeeds.
- Processing job fails during thumbnails/proxy generation with:
  - `Read-only file system: '/mnt/mainbrain_media/derived/...`

**Cause**
- `videodb-mcp` had `/mnt` mounted read-only for removable-media safety but did not have an explicit writable bind for `/mnt/mainbrain_media`.
- Derived-media pipeline writes local-first assets to `/mnt/mainbrain_media/derived/...` before verified NAS copies.

**Fix**
- Keep `/mnt` read-only bind for removable media behavior.
- Add writable bind:
  - `source: /mnt/mainbrain_media`
  - `target: /mnt/mainbrain_media`
  - `propagation: rslave`
- Keep `/mnt/nas` writable bind unchanged.

**Verify mount and writeability**
```bash
docker exec videodb-mcp python - <<'PY'
from derived_media import validate_local_media_mount, LOCAL_MEDIA_MOUNT, LOCAL_THUMBS_ROOT, LOCAL_PROXIES_ROOT
validate_local_media_mount()
print("local_mount", LOCAL_MEDIA_MOUNT)
print("thumbs_root", LOCAL_THUMBS_ROOT)
print("proxies_root", LOCAL_PROXIES_ROOT)
PY
```

**Safety checks**
- SD/removable mounts remain read-only in container:
  - `docker exec videodb-mcp sh -lc 'touch /mnt/gopro/.rw_test'` should fail.
- Discovery remains functional:
  - `list_import_sources` still lists removable devices.
