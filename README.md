# BTC / USDT positioning review

Read-only Python 3.11+ shadow monitor. Binance BTCUSDT spot and one OKX BTC-USDT-SWAP proxy. No account connection, alerts or execution. No proven trading edge. Review only planned spot orders and existing inventory. Independent risk limits take precedence.

## Windows PowerShell

Extract the ZIP and open its project directory. Run one writer at a time.

```powershell
py -3.11 -B -m unittest -v
py -3.11 -B verdict.py
py -3.11 -m http.server 8000 --bind 127.0.0.1 --directory docs
```

Open http://127.0.0.1:8000/ and choose **Copy Data Packet**. Stop the server with Ctrl+C. Substitute python for py -3.11 on Linux or macOS. Only the standard library is required. First run needs HTTPS and may take several minutes. Rerun after each UTC four-hour close. Exit 2 means no current verdict. Exit 1 indicates a build failure. Ensure the system clock is synchronized. Serve only docs, never the working directory.

* Use `python verdict.py --json` to collect and print the same object saved in output/verdict.json and docs/verdict.json.
* Use `python verdict.py --demo` offline, serving demo/docs instead. All inputs are synthetic.
* Use `python verdict.py --replay 2026-12-25T00:00:00Z` with an existing local archive, serving reconstructed/docs. Historical replay assumes availability at close plus 15 minutes. It cannot prove actual publication time. Only select closes within the archive.
* Optional browser QA after a successful live run uses Playwright Python 1.60+ and a local Chromium executable set via CHROME. Run python browser_check.py from the project root. Browser QA writes screenshots outside this folder.

## Time and coverage

Pack #1 starts at the first cutoff recorded in the series ledger. A new public collector must start with its own ledger. Preserve pack_epoch across restarts. Skipped slots leave gaps. Blocked and recovered runs for the same close share a number. Generation time and run ID distinguish revisions. Copy time comes from the browser. The dashboard suppresses expired live evidence and disables copy on failed refresh or clock mismatch. A current blocked record can be copied for diagnostics only. The proposed runs are minutes 3, 7 and 15. No schedule is enabled here.

Raw pages in private/*.jsonl retain receipt time, instrument, request parameters and rows. Never commit this directory publicly. 4H OI represents the last value of a start-labelled bucket, converted to end by adding 4h. Skip the forming bucket. Use BTC field 2 and verify 0.01 BTC per contract. Spot uses inclusive close plus one millisecond. Swap requires confirmation. Funding uses only realized settlements at verified eight-hour intervals. Schedule metadata checks the next two deadlines only. An interval change requires independent verification and adapter review. A missing settlement never becomes an inferred longer interval.

Ledger preserves first timestamps, normalized input digest and state. Full replay checks the incremental continuation on every live restart. Preserve all five streams, ledger and audit together. Conflicts block until manual reconciliation in a separate reviewed archive. Never delete history to clear an error. Audit times use Unix seconds. Reconstructed occupancy measures available rule states, not historical service uptime. The prior state before the first computed bar is unknown. A new installation can have different warm-up dates. Funding history usually limits coverage. No alternate archive was stitched in.

## Deployment plan (inactive)

Use a public source repository with an initially empty gh-pages branch containing only index.html and verdict.json. Use branch Pages from its root or the optional templates/pages.yml Actions deployment, not both. Never use a public repository for the collector. Put a reviewed copy of the engine, tests, HTML and templates/collector.yml under a separate private repository with its workflow in .github/workflows. Protect main, restrict Actions to trusted maintainers and use a write deploy key scoped only to the public site as PAGES_DEPLOY_KEY. No exchange credentials. Keep the private repo private permanently. Start the collector with a clean private archive to establish its public epoch. Do not copy the whole working directory. The template persists observations before publishing, with serialization and explicit path lists. Test manual dispatch from the intended region before uncommenting cron and setting BTC_SCHEDULE to enabled together. Check access, latest close, source clocks, output and persistence again on a second dispatch. Scheduled starts can lag or skip. Keep independent private backups and rotate to private object storage before Git file limits. No GitHub setup has been activated.
