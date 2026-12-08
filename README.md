# MedSupply Intelligence

A predictive medicine supply intelligence platform combining seasonal time-series forecasting, deterministic supply-chain optimisation, and an optional Gemini explanation layer that **predicts stockouts, flags expiring stock, proposes redistribution between healthcare facilities, and recommends purchases**, so shortages are prevented before they happen.

It runs entirely on **simulated data**, uses **only the Python standard library** (no installs; works fully offline without API keys, with optional `GEMINI_API_KEY` support for rewriting explanations), and ships with a CLI and an accessible web dashboard.

- **Live Demo (Render):** https://medsupply-intelligence.onrender.com
- **Challenge Scenario (A / B / C):** https://medsupply-intelligence.onrender.com/?scenario=challenge

## Chosen vertical

**Healthcare supply-chain planning.** The persona is a regional supply coordinator who needs to see, ahead of time, which facility is about to run out of which medicine, where surplus is sitting unused, and what to do about it. Every recommendation comes with a plain-language explanation, and any stock movement is a **proposal that authorised personnel must approve**.

## Quick start

Requires Python 3.9 or newer (developed and tested on Python 3.13). Nothing to install.

```bash
python -m medsupply                 # CLI summary
python -m medsupply --json          # full report as JSON
python -m medsupply.server          # dashboard at http://127.0.0.1:8000
python -m unittest discover -s tests -v   # run the tests
```

## How each core feature is implemented

| Challenge feature | What it does | Code |
|---|---|---|
| Predictive stockout intelligence | Forecasts daily demand per medicine per facility and computes days of cover and the predicted stockout date | `medsupply/forecast.py`, `medsupply/engine.py` |
| Medicine expiry intelligence | Consumes each batch first-expiry-first-out at the forecast rate and flags units that will expire unused | `medsupply/expiry.py` |
| Smart resource redistribution | Matches surplus donors to predicted shortages under shelf-life, transport and donor-buffer constraints | `medsupply/redistribution.py` |
| Intelligent procurement planning | Reorder point and order quantity from demand, stock, incoming transfers and lead time | `medsupply/procurement.py` |
| AI decision intelligence | Explains why a shortage may occur, who is affected and which action reduces the risk | `medsupply/explain.py`, `medsupply/llm.py` |

## Where is the AI?

1. **Seasonal time-series forecasting (`medsupply/forecast.py`):** Demand is predicted by default using Holt-Winters seasonal exponential smoothing over level, damped trend, and a 7-day weekday pattern (`forecast_seasonal`), automatically falling back to a 14-day linearly weighted moving average (`forecast_wma`) for short or non-positive histories.
2. **Optional LLM explanation layer (`medsupply/llm.py` + `medsupply/explain.py`):** When `GEMINI_API_KEY` is set in the environment, the platform calls the Gemini API over Python's standard-library `urllib.request` (using the `x-goog-api-key` header and a 10-second timeout) to rewrite computed fact summaries into clearer plain language. A strict numeric guardrail (`numbers_preserved`) rejects any response that alters, adds, or drops numbers, and any missing key, failure, or timeout falls back seamlessly to deterministic templates.

To enable optional Gemini rewriting locally without committing any key:

```bash
export GEMINI_API_KEY="your-key-here"
python3 -m medsupply.server
```

## Approach and logic

**1. Forecasting.** Demand per day defaults to Holt-Winters seasonal exponential smoothing (level, damped trend, and 7-day weekday pattern), falling back to a 14-day linearly weighted moving average with a damped trend ratio when fewer than two weeks of valid history are available.

**2. Stockout prediction.** `days of cover = usable stock / forecast daily demand`. An alert is raised when cover is shorter than the medicine's replenishment lead time plus 7 days. It is **Critical** when cover is shorter than the lead time (ordering alone cannot help), otherwise **Warning**. Expired stock is never counted as usable.

**3. Expiry.** Batches are consumed earliest-expiry-first. Whatever cannot be used before a batch's expiry date is projected waste, with a recommended action: remove expired stock, transfer or return urgently (14 days or fewer), or prioritise use or transfer.

**4. Redistribution.**
- A facility is a *receiver* if its cover is below lead time + 7 days. Its need is the quantity that tops it up to lead time + 14 days of demand.
- A facility is a *donor* only for stock above `demand x (lead time + 7 days)`, so a donor is never drained below its own safety buffer.
- A batch qualifies only if it will still have at least 30 days of shelf life on arrival and the receiver can realistically consume the quantity before it expires.
- Transit time comes from distance at roughly 320 km per day. The proposal states whether it arrives before the predicted stockout.
- Donors with projected expiry waste are preferred (using stock that would otherwise be lost), then nearest first. Neediest receivers are served first.
- Every proposal starts as `PENDING_APPROVAL`.

**5. Procurement.** `reorder point = demand x (lead time + 5 days)`. If stock position (stock plus proposed incoming transfers) is at or below it, recommend `demand x (lead time + 30 days) - stock position`, with urgency Critical, High or Routine.

**6. Explanations.** Deterministic templates capture all computed facts offline, and `medsupply/llm.py` optionally rewrites them with Gemini when `GEMINI_API_KEY` is set without ever changing any numbers.

## Worked example (from the challenge)

Medicine X across three facilities: A holds 5 units, B holds 100, C holds 20.

- Facility A uses about 1.25 units/day, so it has about **4 days** of cover and is flagged Critical.
- Facility B uses about 2 units/day; with its batch expiring in 40 days, about **20 units** would expire unused.
- The platform proposes a **19-unit transfer from B to A** (1 day transit, arrives before the stockout), leaving B above its own safety buffer. The proposal waits for approval.

This scenario is covered by `tests/test_core.py` (`test_challenge_example`).

## Dashboard

`python -m medsupply.server` serves a single-page dashboard with a whitelisted `?scenario=` switcher (`network` default or `challenge` A/B/C example with isolated per-scenario state), linked KPI summary cards and a Facility × Medicine stock matrix (showing quantities and Critical/Warning/Healthy/Surplus status words across 5 facilities and 12 medicines, both updating live as transfers are approved), predicted stockouts (with days-of-cover `<meter>` bars, `"Why?"` explanations, and `"Covered by approved transfer (+N units inbound)"` badges once approved), proposed transfers (with `"Why?"` explanations and an approval form), expiry risks, and the procurement plan (showing `"All clear"` when incoming transfers cover all reorder points). `/api/report` returns the same report as JSON and `/healthz` returns `200 ok`.

## Deploy on Render

Live deployment: https://medsupply-intelligence.onrender.com

`medsupply/server.py` uses only the Python standard library and reads `HOST` and `PORT` from the environment (`127.0.0.1:8000` locally, or `--host 0.0.0.0` with Render's injected `PORT`).

- **Build command:** *(none required, or `python3 -m unittest discover -s tests`)*
- **Start command:** `python3 -m medsupply.server --host 0.0.0.0`
- **Health check path:** `/healthz`

To enable optional Gemini rewriting on Render, set the `GEMINI_API_KEY` environment variable in your service settings.

## Security

- Dashboard binds to `127.0.0.1` by default locally (configurable via `--host` / `HOST` for hosted environments such as Render).
- All dynamic values are HTML-escaped; a strict Content-Security-Policy (`default-src 'none'`), `nosniff`, `no-referrer` and `no-store` headers are sent.
- The approval form uses a per-session CSRF token; request bodies are size-limited; inputs are length-limited and validated.
- Input data is validated (unknown references, negative quantities, duplicates).
- No secrets or API keys are committed anywhere in the project; `.env` files are git-ignored. When `GEMINI_API_KEY` is set in the environment, it is sent only via the `x-goog-api-key` header; otherwise zero external network calls are made.
- Human-in-the-loop: no transfer becomes `APPROVED` without a named approver. Note that the approver name is self-declared in this demo; a real deployment would put this behind proper authentication and an audit log.

## Accessibility

Semantic HTML (`lang`, landmarks, headings, skip link, table captions, `scope` headers), fully keyboard operable, visible focus outlines, labelled form fields, severity shown as **text as well as colour**, status and error messages announced via `role="status"` / `role="alert"`, scrollable tables are focusable regions, light and dark themes with high-contrast colours, responsive layout, and `prefers-reduced-motion` respected.

## Testing

44 unit tests covering seasonal forecasting and WMA fallback, expiry, redistribution (including the challenge example, shelf-life blocking and donor buffer), procurement, approval rules, mocked Gemini LLM rewriting with 10-second timeout and fallback guardrails, data validation, indexed dataset caching, reproducibility, calmer default simulation, report generation, and the dashboard (escaping, accessibility structure, CSRF, approval flow, live matrix/KPI updates, KPI-to-table count consistency, 12-medicine rendering, `"All clear"` empty states, transfer explanations, scenario whitelisting/isolation, stock matrix, cover meter, approved coverage tags, `/healthz`, `HOST`/`PORT` env config, and CSS/KPI checks).

```bash
python -m unittest discover -s tests -v
```

## Efficiency

Pure standard-library Python with simple linear-time passes over facilities x medicines x batches; the full analysis of 5 facilities, 12 medicines and 90 days of history runs in milliseconds, and the whole repository is tiny.

## Assumptions

- Data is simulated: 5 facilities (with x/y coordinates in km), 12 medicines, 90 days of daily consumption, and batch-level inventory with expiry dates. A fixed seed (42) makes results reproducible; "today" is fixed at 2026-12-06.
- Demand patterns are stable enough for seasonal exponential smoothing / short-horizon forecasting to be useful; no seasonality beyond a weekday effect in the simulation.
- Transport is approximated by straight-line distance at about 320 km/day.
- Facilities will accept transfers of medicines with at least 30 days of shelf life remaining.
- Lead times are fixed per medicine. Real systems would track supplier variability.
- Output is decision support for authorised personnel and is **not for clinical use**.

## Project structure

```
medsupply/
  data.py          data model, validation, reproducible simulation
  forecast.py      demand forecast and days of cover
  expiry.py        batch expiry projection
  redistribution.py  transfer matching and approval
  procurement.py   reorder point and order quantity
  explain.py       plain-language explanations
  llm.py           optional Gemini explanation rewriter (stdlib only)
  engine.py        orchestrates the analysis into one report
  server.py        accessible dashboard (stdlib http.server)
  static/style.css dashboard styles
  __main__.py      command line interface
tests/
  test_core.py     engine and forecaster tests
  test_llm.py      mocked LLM and fallback guardrail tests
  test_server.py   dashboard tests
```

## Limitations and future work

- The forecaster uses classical seasonal exponential smoothing (with WMA fallback); with real data it could be benchmarked against SARIMA or ML models.
- Dashboard state is in memory and resets on restart; a real system would persist approvals with an audit trail.
- Transfers use straight-line distance rather than real road networks and cold-chain constraints.
