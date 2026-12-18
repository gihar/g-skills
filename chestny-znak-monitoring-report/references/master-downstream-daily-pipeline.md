# Master/downstream daily monitoring pipeline

Use this pattern when the same daily Chestny ZNAK monitoring facts need multiple outputs, e.g. a public Telegram post and an internal PDF.

## Pattern

1. Create one **master** cron job that does all web/legal/source collection and normalization.
2. Deliver the master job to `local` only.
3. Make downstream jobs depend on the master via `context_from: [<master_job_id>]`.
4. Downstream jobs must not repeat `web_search`/`web_extract`; they should read the current master JSON (context_from is a pointer, not proof), and first run `markirovka_master_contract.py <path>` to reject a baseline, stale file, legal source error, or unverified signal. `partial` is publishable only with a clear business-language coverage caveat.
5. Stagger schedules so the master finishes before downstream jobs run; watchdog validates the same contract before considering the master successful.

## Example schedule

- `09:05 MSK` — master scan, `deliver=local`, toolsets `web,terminal,file`.
- `09:30 MSK` — public Telegram post, `context_from=<master>`, toolsets `terminal,file`.
- `09:35 MSK` — internal PDF, `context_from=<master>`, toolsets `terminal,file`.

Cron expressions are UTC in Hermes output, so MSK = UTC+3:

- `5 6 * * *` → 09:05 MSK.
- `30 6 * * *` → 09:30 MSK.
- `35 6 * * *` → 09:35 MSK.

## Master output contract

The master final response should be stable and machine-readable enough for downstream jobs:

```text
MASTER_MONITORING_RESULT YYYY-MM-DD

period: ...
has_significant_changes: true/false
critical:
important:
medium:
expected_events_6m:
checked_sources:
limitations:
artifacts:
```

Also save artifacts under a deterministic directory, e.g.:

```text
/home/user/reports/chestny-znak/master/chestny-znak-master-YYYY-MM-DD.json
/home/user/reports/chestny-znak/master/chestny-znak-master-YYYY-MM-DD.md
```

## Downstream prompts

Downstream prompts should explicitly say:

- Use the injected `MASTER_MONITORING_RESULT` as the single source of facts.
- Do not recollect normative data if the master result is fresh.
- If the master result is missing/stale, report the monitoring error rather than inventing facts.
- Keep public output free of internal logs, tool details, and personal address lines.

## File naming

Use distinct filenames per audience to avoid collisions:

- Public channel PDF: `markirovka-pro-daily-YYYY-MM-DD.pdf`.
- Internal PDF: `chestny-znak-internal-daily-YYYY-MM-DD.pdf`.
- Master artifacts: `chestny-znak-master-YYYY-MM-DD.{json,md}`.

## Internal PDF print layout

Use the existing `markirovka_internal_daily.py` entry point. Render a Pandoc HTML fragment with a print-specific stylesheet and WeasyPrint, not Pandoc standalone web CSS with wkhtmltopdf: its narrow body and equal column widths wrap long cells and split rows. Give the action column the most width, repeat table headers, and avoid page breaks inside rows. Install `weasyprint==68.1` in the workflow-owned `~/.hermes/runtimes/markirovka-print` venv (Python 3.12); the host also needs Pandoc, Pango, DejaVu Sans and Poppler `pdftotext`. Check rendering in a minimal cron-like environment with redirected output/media paths; inspect the first page and a continuation, and verify text and clickable links before replacing a report. A correction can rebuild from the same validated master without rerunning collection or sending a duplicate to the business group.

## Unresolved federal-law texts

For morning-finalizer integration, record `candidate_review[official_publication_id]` with `status: reviewed_no_marking|reviewed_marking`, `full_text_verified: true`, positive integer `pages`, `basis` (provisions and verdict), and `sources` (including the official card or PDF for that ID) only after reading the entire operative text and relevant annexes. A `reviewed_marking` entry must have a confirmed signal for the same ID. Leave partial/blocked reviews pending and retain the original scanner snapshot. The finalizer reconciles verified decisions with the persistent queue; the private gap renderer cross-checks the final edition so a queue synchronization failure does not turn verified evidence into a false gap. Regression-test the same frozen edition with both completed laws and genuinely pending watchlist entries; do not resend it.

Treat `pdf_review_required` as a persistent review queue, not as evidence that OCR or a second download will run tomorrow. When diagnosing a repeated caveat, audit `pending_pdf_candidate`, check whether there is a separate job that closes items with evidence, and probe the exact configured document URLs with a bounded GET (HEAD may be unsupported; HTTPS can behave differently from the configured HTTP endpoint). Separate oversized PDFs, image-only PDFs and transient download failures; try a matching authoritative text edition or OCR before marking any item resolved. Do not erase a queue entry without a documented full-text decision.

## Independent full-text review pilot

- Keep full-text recovery separate from the morning publication pipeline. Use `markirovka_legal_review_plan.py` as the read-only cron input: take only pending official publication IDs, skip explicit exclusions, prioritize amendments touching monitored areas, reserve one slot for a due budget, and put future retries and access blockers outside the active batch. Do not select solely on keywords in the act title.
- For each attempted ID, journal the verified coverage, operative provisions, source links, blocker, and next retry date in `pravo_scan/full_text_pilot/YYYY-MM-DD.json` (MSK). Review budgets in bounded blocks, and keep unavailable classified material separate from unchecked public tables. Only conclude `blocked_access` once the accessible scope is checked; do not retry an access-only blocker daily.
- After evidence closes a review, preserve the original candidate and update only that ID in `seen.json`, atomically with backup and read-back; do not write while the master is active. `reviewed_marking` and `reviewed_no_marking` are both complete for purposes of private gap reporting; neither overwrites already-published editions. Deliver changed results privately, with urgent verified changes first, and suppress unchanged repetitions.

- Distinguish an act not yet selected in a bounded batch from a failed attempt that needs its own retry date. For unselected acts, read the enabled job's `next_run_at` and evaluate the plan for that Moscow date; report the confirmed next run and the acts currently expected in it. An empty `next_attempt_date` does not mean an eligible queued act has no scheduled run. Do not promise completion at the start time.

## Handoff of confirmed follow-up findings

- After writing the dated `reviewed_marking` evidence, enqueue each confirmed provision using `markirovka_confirmed.py enqueue <file.json>` **before** removing the pending candidate. Use `official publication ID:canonical provision slug`, publication and verification dates, the official link, operative provision, date basis, business impact/action and priority. Do not enqueue partial, blocked, excluded or unrelated acts.
- Finalize the dated master with `markirovka_master_contract.py --finalize`; this attaches undelivered findings outside the original calendar window, merges same-act/same-provision signals, and retains verified effective dates in the 180-day calendar independently of news delivery. Refresh the Markdown/summary from the finalized JSON; do not mutate old editions.
- For public rendering use `markirovka_confirmed.py prepare public`; preserve each handoff signal's complete `title` in the PDF, including «Подтверждено при допроверке». The existing caption helper is dry-run only for this job; live delivery goes through `markirovka_publish.py public`. The internal scheduled script builds the destination view and sends one captioned PDF directly. Both keep a separate dated receipt with Telegram `message_id`; only explicit rejection is automatically eligible again after a send attempt. An `inflight` record without a confirmed response is ambiguous: check the exact destination and edition before reconciling the receipt; never blindly repeat a possibly accepted upload. Test with `--root` pointing to an isolated copy plus `--dry-run`, never by reposting an old edition.

## Legal scanner Python runtime

- Run `pravo_daily_scan.py` from preflight with the absolute workflow-owned interpreter `~/.hermes/runtimes/markirovka-legal/bin/python`, not cron's `sys.executable`. Keep PyMuPDF (primary) and pypdf (fallback) outside the Hermes installation so updating Hermes cannot remove them. Provision with `uv venv --python /usr/bin/python3 ~/.hermes/runtimes/markirovka-legal` and `uv pip install --python ~/.hermes/runtimes/markirovka-legal/bin/python 'pymupdf==1.28.2' 'pypdf==6.15.0'`; verify both imports in that interpreter.
- To distinguish missing dependencies from image-only or oversized documents, scan the affected publication date using that interpreter and `--date YYYY-MM-DD --no-state`. Verify `stats.errors` is empty and `state_committed` is false; keep `pdf_review_required` for documents whose full text is still unavailable. A missing parser is a collection failure, whereas a PDF without a usable text layer needs separate review. Validate the final master before allowing publication.

## Official calendar completeness

- Use the official paginated JSON calendar for `president`, `government` and `federal_authorities`; the HTML listing may silently stop at 30 entries. Use `DD.MM.YYYY`, check the unique count against `itemsTotalCount`, and fail on an ignored page or missing records. Decode HTML entities in official card titles; if the card title contains only the citation, use the fuller official calendar title to discover candidates, then verify the act itself.
- When a failed run already committed seen-state and saved an incomplete baseline, a plain retry reuses it. Back up the baseline, legal snapshot and seen-state, rescan affected entries in an isolated copy, and preserve earlier candidates and the original news diff. Replace the incomplete baseline only after comparing counts and candidate IDs; never reset unrelated seen-state.

## Synology input to the master

- Let the master preflight pass the local Synology inbox snapshot to the news scanner; downstream reads only the normal master artifact. In `news_diff.acquisition` confirm `mode=synology` and `fetched_at`. Match this timestamp to the current scheduled collection, not to the date of the newest article.
- Validate the snapshot before replacing direct reads of ЧЗ/Минпромторг: bound its age and size, require all expected pages and valid unique cards, preserve existing item IDs for deduplication. If absent, unreadable, or stale, fall back to direct reads without replaying old data. Keep ЦРПТ separate. Record shallow listing depth or source failures as partial coverage; do not bypass existing seen-state or publication guards.
- Test integration with the actual received snapshot and `--no-state` before the next scheduled run. To exercise the master in isolation, also redirect master artifacts and stub other stateful scanners; redirecting the output alone does not protect seen-state. Verify the first scheduled master has the expected acquisition metadata before claiming production delivery.

## Verification

After updating cron jobs:

1. Re-list jobs and verify schedules, delivery targets, and `context_from`.
2. Inspect `~/.hermes/cron/jobs.json` if the listing omits `context_from`.
3. Run only the master first to avoid duplicate public posts.
4. Verify master output exists and contains `MASTER_MONITORING_RESULT`.
5. Let downstream jobs run on schedule unless the user explicitly asks for a live publication test.
