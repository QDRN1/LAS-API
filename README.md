# LAS-API — SIM Usage History Collector

Collects usage history for ~50,000 SIM cards from the Cisco Control Center
(Jasper) REST API at monthly / billing-cycle granularity, while staying safely
under a hard 2 transactions-per-second API limit (default pace: 1.8 TPS).

Data lands in a single SQLite file that doubles as the checkpoint store, so
multi-hour runs are fully resumable: kill the job at any point and rerun the
same command to continue exactly where it stopped.

## Install

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/):

```bash
uv sync
uv run las-usage --help
```

## Configure

Copy `.env.example` to `.env` and fill in your Control Center credentials:

```bash
cp .env.example .env
```

- `LAS_API_BASE_URL` — tenant-specific, e.g. `https://restapi5.jasper.com/rws/api/v1`
  (find yours in the Control Center Knowledge Base for your instance).
- `LAS_API_USERNAME` / `LAS_API_KEY` — API user + key (HTTP Basic auth).
- `LAS_CYCLE_START_DAY` — day of month your billing cycle starts (default 1).
  This is only a default; the cycle dates reported by the API are stored with
  every row and are authoritative.
- `LAS_TPS_LIMIT` — defaults to 1.8 to keep a safety margin under the 2 TPS cap.

## Runbook

```bash
# 1. Enumerate all SIMs (~1,000 calls for 50K SIMs, ~9 min at 1.8 TPS)
uv run las-usage sync-devices

# 2. Discover how many closed cycles your instance actually serves (see caveat below)
uv run las-usage probe-history

# 3. Smoke test: one cycle, a couple dozen calls — validates auth, endpoints, parsing
uv run las-usage backfill --months 1 --limit 25

# 4. Full backfill (bulk strategy: ~12,000 calls for 12 cycles, ~2 h at 1.8 TPS)
uv run las-usage backfill --months 12

# 5. Check progress / coverage at any time (safe while a job is running)
uv run las-usage status

# 6. Export
uv run las-usage export --totals --out usage_totals.csv
```

### Recurring refresh

Run shortly after each billing-cycle close to capture the newly closed cycle
(and re-fetch the previous one, since carrier usage records can trickle in
after close):

```cron
# day 2 of each month at 02:00 — adjust to your cycle start day
0 2 2 * * cd /path/to/LAS-API && uv run las-usage refresh >> refresh.log 2>&1
```

Add `--with-ctd` to also snapshot current cycle-to-date usage — note that is
one call per SIM (~7.7 h for 50K SIMs at 1.8 TPS), so it's off by default.

## Important caveat: historical depth

Control Center's REST API is not guaranteed to serve 12 months of history:

- The per-device history endpoint (`usageInZone`) is documented to reach back
  only the current + 2 preceding cycles.
- The bulk endpoint (`GET /usages`, ~50 devices per call — the default
  strategy) has no documented depth limit, which is why `probe-history`
  empirically walks backward and records how far your instance actually goes.
  The backfill automatically clamps itself to the probed depth.

If your instance serves less than 12 months, the guaranteed path to a full
year of history is: backfill whatever the API serves now, then let the
scheduled `refresh` capture every new cycle going forward. For an immediate
12-month seed, ask your Control Center operator for billing/usage reports
(UI/SFTP export) — the schema reserves `source_endpoint='report'` for
loading those.

## Call-volume / runtime reference (at 1.8 TPS)

| Job | Calls | Time |
|---|---|---|
| `sync-devices` (50K SIMs, 50/page) | ~1,000 | ~9 min |
| `backfill` bulk, 12 cycles | ~12,000 | ~1.9 h |
| `backfill --strategy per-device`, 12 cycles | ~600,000 | ~3.9 days |
| `refresh` (1–2 cycles, bulk) | ~1,000–2,000 | ~10–20 min |
| `refresh --with-ctd` extra | +50,000 | +7.7 h |

## How the rate limit is enforced

A single async worker sends every request through one token bucket
(`capacity=1`, refill 1.8/s), so calls are evenly spaced ≥ ~0.55 s apart with
no bursts — this also satisfies Cisco's "one active call at a time" guidance.
Retries (429/5xx/timeouts, with exponential backoff + jitter, honoring
`Retry-After`) go through the same bucket, so the cap holds even during error
storms. Parallel workers would gain nothing: the limiter, not I/O, is the
bottleneck.

## Development

```bash
uv sync
uv run pytest
```

Tests cover the rate limiter's spacing guarantees, retry/backoff behavior,
billing-cycle date math, upsert idempotency, and a full backfill
crash/resume cycle against a mocked API (respx) — no real API calls.
