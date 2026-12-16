# Production Forensics & Incident Investigation

Playbook to diagnose a job incident (lost file, "link scaduto in anticipo", missing folder) **going straight to the point**. Production server is Bash/systemd.

## Topology (verified, not the documented defaults)

- **Host: `80.211.137.33` (`MiniLinux2`), 4 vCPU / 8 GB RAM / 80 GB disk / 4 GB swap.** Production moved here on 23/08/2026; the old server `80.211.136.211` (`MiniLinux`) proxied traffic until 28/08/2026 and is being decommissioned. Its logs, backups and test environment are archived on this host in `/opt/archive-oldserver/` (syslog to 23/08, nginx logs, `audiobook-maker-test`, nightly backups, plus a manifest of its final state).
- Service: `audiobook-maker.service` (single process — Werkzeug dev server, **no gunicorn/multi-worker**). WorkingDirectory + code: `/opt/audiobook-maker`. **The test environment no longer runs anywhere**: `audiobook-maker-test.service` stayed on the old server, masked; `test.audiobook-maker.com` resolves here, where no vhost claims it — it lands on the production vhost with a certificate error.
- **No trusted proxy in front of this origin** (removed 28/08/2026 along with the old server's): nginx has no `set_real_ip_from`/`real_ip_header`, so `$remote_addr` in the access log is always the real peer. An `X-Forwarded-For` in the log is client-declared and worth nothing.
- **`ABM_DATA_DIR = /opt/audiobook-maker/data`** (NOT `/var/lib/...`). Job dir = `data/<job_id>/output_<epoch>/...`.
- Env vars live in the systemd unit/EnvironmentFile, **not** visible via `grep ABM_ ...service`. Read the *actual* runtime env from `/proc/$(pgrep -f audiobook_app.py | head -1)/environ` (`tr '\0' '\n'`).
- **Cold storage is ENABLED**: Cloudflare R2 (`ABM_S3_*`, bucket `audiobook-maker`). boto3 is installed → can list/serve cold directly.
- **Sandbox (drop-in `hardening.conf`, installed 2026-08-24, in effect from the next service restart)**: `NoNewPrivileges`, `PrivateTmp`, `ProtectHome`, `ProtectSystem=full`, plus `LimitNOFILE=65536` (the inherited soft limit was 1024, ~200 fds in use at 38 concurrent generations — an fd exhaustion shows up as a burst of failed generations, not as a slowdown). Two consequences when investigating:
  - The synthesis scratch dirs (`abmtts_*`) and FFmpeg `.err` files are **no longer in `/tmp`** but in `/tmp/systemd-private-*-audiobook-maker.service-*/tmp/`, and are **wiped on every service stop**. No job payload lives there (persistent chunks are in the job dir), but a leaked `abmtts_*` is no longer evidence you can find after a restart.
  - `/root` and `/home` are invisible to the process, and `/usr` `/boot` `/etc` are read-only for it. `/opt` (code + data dir) is untouched.

## Log sources — ranked by retention (use in this order)

1. **`activity_YYYY-MM.log` in `ABM_ACTIVITY_LOG_DIR`** — `/opt/audiobook-maker/data/logs/` in prod (verified 25/10/2026; not the data dir root); before it (and whenever the variable is unset) the APP dir `/opt/audiobook-maker/` (= `SCRIPT_DIR`). Check `/proc/<pid>/environ` for `ABM_ACTIVITY_LOG_DIR`; old months may still sit in the app dir. With `ABM_ACTIVITY_DB=dual|db` the same rows are in `activity.db` next to the files: `sqlite3 -readonly /opt/audiobook-maker/data/logs/activity.db "SELECT ts, op, op_arg, filename, client_id, ip, voice, detail, lang FROM events WHERE job_id='<jid>' ORDER BY id"` (`op_arg` = the `:suffix`, `detail` = payload of `M4B_*`/`ADMIN_VOUCHER_*`/`VOUCHER_ATTEMPT*`/`PAYMENT_*`/`VOICE_CLONE_*`/`ACCOUNT_*`). The files stay the complete record until phase 4. Persistent per-month business log, never rotated aggressively. Format: `job_id # ts # "file" # OPERATION # client_id # ip # voice # lang`. Ops: `ANALYZE, PAYMENT_CAPTURED, OPTIMIZE, EMAIL_REGISTERED, OPT_COMPLETE, GENERATE, COMPLETE, EMAIL_SENT, DOWNLOAD_*`. → gives the clean lifecycle.
2. **`/var/log/syslog*` (rsyslog)** — **the long forensic source (~3–4 weeks, daily-rotated, `.gz`)**. rsyslog duplicates the app stdout. Use `zgrep -h <jid> /var/log/syslog* | sort`. This is the authoritative trace of every `print()` (progress, completion, **cleanup/eviction**).
3. **journald** (`journalctl -u audiobook-maker`) — **SHORT & unreliable**: was ~1 day; raised 2026-06-02 to `4G / 14day / persistent` via `/etc/systemd/journald.conf.d/retention.conf`. Also **rate-limited** (drops bursts → "Suppressed N messages"). Do NOT rely on it for events >a few days old.

## Persistent state files (in data dir)

`_download_tokens.json` (token→{job_id, created_at, downloaded_at, is_gemini, output_m4b, optimized_abm_path, …}), `_pending_jobs.json` (batch-recovery descriptors; may be absent), `_vouchers.json`, `_payments.json`, `_client_emails.json`. Job-dir markers: `.email_sent` (`<ts>|<window>` or `pending`), `.forensic_retain.json`, `.cloud_uploaded` (cold-upload timestamp).

`abm.db` (SQLite, WAL: `abm.db-wal`/`abm.db-shm` accanto; `abm.db.bak` = ultima copia coerente della manutenzione, copie giornaliere su R2 `accounts/abm-YYYY-MM-DD.db`). Query rapide, senza fermare l'app: `sqlite3 -readonly /opt/audiobook-maker/data/abm.db "SELECT job_id,status,download_token,datetime(created_at,'unixepoch') FROM account_jobs WHERE job_id='<jid>'"`; account di un job: `"SELECT a.id,a.email_hash,a.plan FROM account_jobs j JOIN accounts a ON a.id=j.account_id WHERE j.job_id='<jid>'"`; sessioni attive: `"SELECT count(*) FROM sessions WHERE revoked_at IS NULL AND expires_at>strftime('%s','now')"`. L'email in chiaro sta in `accounts.email`: non incollarla nei ticket, usare `email_hash`. Log: `ACCOUNT_*` nell'activity log con sid `acct-<hash8>` = primi 8 hex di `sha256(email)`.

## Deletion log strings (ALL contain the job_id → grep by job_id is decisive)

`[cleanup] <jid> removed (<reason>)`, `[cleanup] Orphan dir removed: <jid> (age: Ns)`, `[cleanup] Token-orphan dir removed: <jid>`, `[cleanup] Orphan output dir removed: <path>`, `[cleanup] Cold objects removed for job <jid>`, `[hot-evict] Local removed (cold copy ok): <path>`. **Absence of any of these in syslog for a job_id ⇒ the app did NOT delete it** (suspect manual `rm`, restore, cron, or out-of-band action). `check_disk_space.sh` only emails (never deletes); `deploy.yml` does `git reset --hard` on code only (untracked `data/` untouched).

## Fast diagnostic sequence

1. `grep -h <jid> /opt/audiobook-maker/data/logs/activity_*.log /opt/audiobook-maker/activity_*.log 2>/dev/null` → lifecycle + whether ever downloaded.
2. `zgrep -h <jid> /var/log/syslog* | sort | tail -30` → last logged action + any deletion line.
3. `ls -la data/<jid>/`; `cat data/<jid>/.email_sent`; check `.forensic_retain.json` / `.cloud_uploaded`.
4. Parse the token in `_download_tokens.json` (created_at vs now, `downloaded_at`, `is_gemini`).
5. Process restarts: PID changes in syslog + `ps -o pid,lstart,etime -p <pid>` (a restart wipes in-memory `jobs{}` → `/dl` returns 410).
6. Cold check: boto3 `list_objects_v2(Prefix="<jid>/")` using env from `/proc/<pid>/environ` → confirms if the file survives in R2.

## `AccessDenied` on a presigned R2 URL (incident 2026-08-25, resolved)

**Root cause, already paid for once: Client IP Address Filtering on the R2 API token**, narrowed to the server's IP (set during the 24/08 migration/hardening). A presigned URL carries the token's credentials but is executed **from the end user's IP**, so the filter kills it; every header-SigV4 call from the server keeps working. Result: `_try_cold_serve` → `object_exists()` (head_object, from the server) returns True, the app emits the 302, and the user hits a guaranteed 403. Fixed from the Cloudflare dashboard by removing the filter — no deploy.

Decisive test, first thing: `curl` the presigned URL **from the server itself** — follow the real path with `curl -sS -o /dev/null -w '%{redirect_url}' https://audiobook-maker.com/dl/<token>/m4b`, then `curl -r 0-63` the redirect. **206 from the server + 403 for the user ⇒ IP filter on the token.** Stop there.

Four facts, so nobody re-derives them:
- A **302 is itself proof** that object and credentials were valid at that instant: `object_exists` re-raises on 403 (`storage_backend.py:74-83`), so without its True the redirect is never emitted. "Retention deleted it" and "GetObject permission lost" are both excluded by the code.
- R2 returns a **byte-identical 110-byte `AccessDenied`** for a tampered signature, a nonexistent key and a denied IP. The body carries zero diagnostic signal, and a signature error never surfaces as AWS's `SignatureDoesNotMatch`.
- The **public-bucket setting does not apply to the S3 API endpoint** (`<acct>.r2.cloudflarestorage.com`) — only to `pub-*.r2.dev` or a custom domain. Making the bucket public does not work around a signing problem without changing the URL-building code.
- botocore is self-consistent on keys containing commas/spaces and on `ResponseContentDisposition` (canonical URI = the URL path). Don't burn time on encoding theories.

Rule: never put an IP restriction on the R2 token used for presigning — scope it by bucket and permissions instead.

Gaps still open after the incident: (1) **no alert** — every cold download was failing for every user with no detection; it surfaced only through two customer emails; (2) the 302 is fire-and-forget, so an unusable presign shows the user Cloudflare's raw XML instead of our error. Proposed: a cached presign health-check with fallback to direct serving (degrade into slowness, not into 403).

Env note when checking cold objects with boto3: read the env from `/proc/<pid>/environ`; the vars are `ABM_S3_ACCESS_KEY` / `ABM_S3_SECRET_KEY` (not the AWS-style `*_ACCESS_KEY_ID` / `*_SECRET_ACCESS_KEY`).

## Retention model (don't re-derive)

User-facing availability = base, **independent of cold storage**: EMAIL `ABM_JOB_RETENTION_SEC` (prod 86400=24h), Gemini `ABM_GEMINI_JOB_RETENTION_SEC` (172800=48h). Cold S3 only decides **where** the file is served (local during the hot window `ABM_HOT_WINDOW_SEC`/`ABM_HOT_WINDOW_GEMINI_SEC`, presigned URL after) — it does NOT extend the window. (Historical note: a blanket `COLD_RETENTION_MULTIPLIER=2` was removed 2026-06; pre-fix, S3-on jobs lived 2× longer.) The **only** extension is **×2 for PREMIUM/Gemini never-downloaded** (`GEMINI_NO_DOWNLOAD_RETENTION_MULTIPLIER`) ⇒ such a job lives **96h** (48h×2); standard and already-downloaded PREMIUM are never extended. Orphan-dir cleanup fires at **2h** (`CLEANUP_ORPHAN_DIR_AGE_SEC`). Orphan/token-orphan/orphan-output branches **respect** the `.email_sent` + `.forensic_retain.json` markers; **`_cleanup_job` (status error/cancel/done-retention) does NOT check the email marker** and calls `_delete_cold_for_job` (purges both tiers).

## nginx rate limiting (and the reload trap)

The vhost applies `limit_req` on `/` (`app_limit_v2`, 10r/s burst 20) and on `/api/analyze` (`upload_limit_v2`, 3r/m burst 5); over the limit nginx answers **503** — a burst of 503s in the access log with `limiting requests ... zone` in `error.log` is rate limiting, not the app being down. The key goes through `geo $abm_ratelimit_exempt` → `map $abm_limit_key`: the operator's fixed IP (`176.107.155.86`) and the vulnerability scanner `nexscan.nextsw.it` (`80.211.91.62`, added 16/12/2026) map to an **empty key**, which `limit_req` does not count (28/08/2026 — a vulnerability scan was aborting after ~2.5k 503s). The geo block lives in `/etc/nginx/sites-enabled/audiobook-maker`. fail2ban ignores the same two IPs via `ignoreip` in `/etc/fail2ban/jail.local`, inherited by every jail (`sshd`, `nginx-badbots`, `abm-admin-auth`): on 13/12/2026 `nginx-badbots` had banned the scanner for 24 h on its first run. If a scan is blocked again, first check whether the scanner now egresses from a different IP.

**The trap:** nginx cannot change the key of an existing shared-memory zone on a reload. `nginx -t` passes (it runs in a separate process with no zones created), `systemctl reload nginx` returns 0, and `error.log` records `[emerg] limit_req "<zone>" uses the "$X" key while previously it used the "$Y" key` — **the old configuration stays live**. Symptom: the change has no effect and no worker is respawned. Check `ps -o pid,lstart -C nginx` (new workers = reload taken) and the tail of `error.log`, never the exit status. Fix without downtime: **rename the zone** (`app_limit` → `app_limit_v2`); a restart would also work but drops the in-flight SSE/download connections.

## Ops terminal caveat (the SSH terminal mangles multi-line pastes)

It hard-wraps long lines (breaking string literals / `python3 -c`) and auto-indents (breaking Python heredocs → `IndentationError`; an indented heredoc terminator hangs at `>`). **Reliable pattern**: base64-encode the whole script locally, then on the server:
`echo '<BASE64>' | tr -cd 'A-Za-z0-9+/=' | base64 -d > /tmp/x.sh && bash /tmp/x.sh`
(`tr` strips paste-inserted spaces; `base64 -d` ignores newlines). For config files use single-line `echo 'line' >> file` appends. When generating the base64 from Windows PowerShell, write the script to a temp file first and encode via `[IO.File]::ReadAllText()` — inline here-strings containing path-like tokens (`/`, `/3600`) can trip a host safety hook.
