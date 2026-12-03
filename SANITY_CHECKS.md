# Engine sanity checks

Three questions asked of the engine on the locked
[sample50](#the-universe) universe, every stock, every bar:

| | check | the question |
|---|---|---|
| 1 | buy and hold | does holding one stock reproduce **that stock's own return**? |
| 2 | sell and hold | does shorting it reproduce **minus that return**? |
| 3 | random entries | do random trades reproduce **the returns that were available**? |

```bash
./venv/bin/python scripts/sanity_checks.py                 # all three, ~3 min
./venv/bin/python scripts/sanity_checks.py --checks 1,2
./venv/bin/python scripts/sanity_checks.py --source api    # through liveohlc
./venv/bin/python scripts/sanity_checks.py --csv results/sanity.csv
```

The script prints one `✓`/`✗` per assertion and exits non-zero if any failed.
Reads only the parquet store by default, so it never needs a server up.

These are not smoke tests. `scripts/smoke/` asks whether a code path runs and
whether hand-computed numbers come back; this asks whether the engine's numbers
**are the market's numbers**, at the scale of a real study, and whether a
strategy result can be read against anything at all.

## The timeline

Default `--phase all` (2015 → 2026). **These checks fit nothing, so running them
across the holdout spends none of it** — no threshold, no parameter and no
decision comes out of them.

The one exception to watch is the **random-entry null in check 3**: it is a
property of the period it was measured on, not of the engine. Compare a strategy
against the null of the *same* phase. A tuning-period null read against a holdout
result is just two different markets being compared.

```bash
./venv/bin/python scripts/sanity_checks.py --phase tune      # 2015-2022
./venv/bin/python scripts/sanity_checks.py --phase holdout   # 2023 on
```

## The universe

`databases/nse_universe/sample50/sample50_seed2010.csv`, read through
[`btinfra/data/sample50.py`](btinfra/data/sample50.py). Each stock is traded only
inside its own `eligible_from → last_trade_date` window, so the checks inherit
the sample's bias control instead of quietly undoing it.

**Two of the 50 cannot be checked at all:** RELCAPITAL and VIDEOIND have no Kite
price data (`price_source = not_supported_by_kite`) — and they are precisely the
two dead names the sample keeps in order to defeat survivorship bias. The script
prints them as exclusions on every run rather than dropping them silently. Every
number below is therefore kinder than reality by exactly the two worst outcomes
in the sample.

(`in_kite_ohlcv_store` in that CSV read 29 of 50 on 2026-12-03, when all 48
Kite-supported names had day partitions going back to 2008; it was refreshed to
48/50 — the two dead names are the only `False`. The loader still ignores the
column and lets the data source answer, since the store keeps being written to
and any such flag goes stale again.)

---

## 1 · Buy and hold == benchmark

Hold one stock at 100% for its whole eligible window, frictionless, then with
delivery charges. **Exactly three things may separate the engine from the stock's
own return, and each is asserted on its own** — so the check is a set of
identities, not a tolerance:

| assertion | what a failure would mean |
|---|---|
| exactly one fill, at **bar 1's open**, never bar 0's close | the engine trades on information it has at the moment of deciding |
| fill size == `floor(weight × capital / close[0])` | sizing does not use the decision bar's price |
| `equity == leftover cash + shares × close` **to the paisa**, every bar | mark-to-market is inventing or losing money |
| `return == exposure × benchmark return`, **exactly** (worst 1.8e-15) | the account is not the position |
| the costed run differs from the frictionless one by **exactly one buy leg** | charges leak somewhere else |
| reported costs == the cost model's own `charge()` | the blotter and the accounting disagree |
| drawdown is shallower than the stock's when cash is left over, deeper when cash was borrowed | the equity curve is not affine in the price |

### What it measured (`--phase all`, 48 stocks, 116,021 bars, 2015 → 2026)

All of the above hold. The interesting part is *which* difference dominates:

```
entry gap (close[0] → open[1]) : median +10.3 bps, worst +336.9 bps
delivery charge on the one buy : median  11.87 bps
whole-share remainder          : under 2 bps
```

**The one-bar-late fill is of the same order as the charges, and both dwarf the
rounding.** A 100% target does not come out as 100%: it comes out as
`1 + the overnight gap`, because shares are sized at the decision close and
bought at the next open. 32 of the 48 ended up **over** 100% invested, and the
engine funded the difference by letting cash go negative — worst **−₹31,800 on
₹10,00,000, i.e. −3.2%**, with no margin model and no borrow cost.

ARCHITECTURE.md used to call this "cash may dip slightly negative on a gap-up
fill". −3.2% of the account is not slight, and it is not a rounding artefact.
(32 of the 48 share one entry date — the phase floor — so the 32/48 count is a
handful of gaps rather than a tendency; the mechanism is what matters. On a 2010
start the worst was −6.9%, so the figure is a property of the entry dates drawn,
not a constant.)

Read against the benchmark measured from the **decision close** — the number a
reader instinctively compares to — a 100% buy-and-hold is off by a median of
−14.8 bps and up to 341 bps over the holding period. That gap is real and
unavoidable with next-bar fills; it is not an error to chase.

---

## 2 · Sell and hold == minus the benchmark

The mirror: short 100% from bar 1, same window. Every identity in check 1 again,
with the sign flipped, plus:

- **per-unit-exposure return is identical long and short** (worst 3.6e-15) — the
  accounting is symmetric;
- **exposure is padded, not shaved, by under one share.** `int(w * equity // px)`
  floors toward minus infinity, so a −100% target *overshoots* where a +100%
  target *undershoots*. 42 of 48 shorts carried over 100% of equity. The largest
  single rounding overshoot was one PAGEIND share — ₹21,800, 2.2% of the account.

Long and short returns of the same stock therefore do **not** sum to zero: up to
0.0097 of residual, all of it that exposure asymmetry.

### The part that is not a bug but would ruin a study

**22 of 48 shorts end below zero equity** (worst −2,631%) and the engine keeps
running them. There is no margin call, no borrow fee and no forced close-out, so
a short held through a multi-bagger accumulates losses a real account could
never have sustained. Any long/short result from this engine is worthless unless
the strategy closes its own shorts.

---

## 3 · Random entries reproduce the pool

`RandomEntries` (in the script) draws N random `(stock, bar)` pairs inside the
eligible windows, buys a fixed notional at that bar's close, exits
`hold_bars` traded bars later at that close. No signal, no stop, no selection.

The engine assertions:

| assertion | what a failure would mean |
|---|---|
| `equity change == −Σ(qty × price) − Σ costs` | money is created or destroyed |
| `Σ lot P&L net == equity change` to the paisa | the trade log does not explain the account |
| `Σ lot costs == Σ blotter costs` | two cost paths disagree |
| no trade outside a stock's eligible window | the survivorship control is being bypassed |
| same seed → byte-identical equity curve and trade log | the engine is not deterministic |
| **cutting the run at bar k changes nothing before k** | look-ahead |

The statistical assertion is the point of the check. A random entry is a uniform
draw from the population of every `hold_bars` forward return available in the
windows, so the trades' mean gross return **must** land on that population's
mean. The population is computed straight off the panel with no engine involved:

```
pool of 115,013 20-bar forward returns : mean +1.069%, sd 12.131%
200 random entries × 20 seeds, gross   : mean +1.138%   (+0.36 se)
```

An off-by-one bar, a fill at the wrong price, or any peek at the future would
bias that mean. Tolerance is 4 se under an iid assumption; overlapping holding
periods make trades mildly correlated, so the true standard error is a little
wider than the formula and the test slightly conservative.

### The null a strategy has to clear

200 entries × 20 seeds, 20-bar hold, measured in each phase separately, because
the null belongs to its period:

| phase | pool | gross/trade | **net/trade** | p10 | median | p90 | trials > 0 |
|---|---|---|---|---|---|---|---|
| `tune` 2015-2022 | 70,624 | +1.076% | **+0.851%** | −0.118% | +0.842% | +1.972% | 17/20 |
| `holdout` 2023-2026 | 43,507 | +0.935% | **+0.712%** | −0.285% | +0.841% | +1.407% | 16/20 |
| `all` 2015-2026 | 115,013 | +1.138% | **+0.918%** | +0.008% | +0.927% | +1.650% | 18/20 |

Charges take a steady 0.22% a trade in every phase.

**Random 20-day longs made +0.85% net per trade in the tuning period, and 17 of
20 trials were profitable.** Positive is not evidence. A strategy with a 20-day
average hold must beat this distribution, not zero — and the comparison has to
match its hold length and exposure, which is what `--hold` and `--entries` are
for, and its phase, which is what `--phase` is for.

The natural next step is the same idea applied to a real strategy: keep its
sizing, stop, target and time stop, and randomise only the entry timing. That
isolates whether the *signal* carries the edge, which a plain random long cannot
answer. Not built yet.

---

## What these checks do not cover

- **Slippage** is 0 throughout: these measure the engine, not a fill model.
- **Intraday** is untested here; all three run on day bars. Note that day bars
  exist from 2008 while Kite intraday starts 2015-02-02, so an hourly strategy
  has strictly less history than these checks could use.
- The **two dead names** are absent (no price data), so survivorship bias is
  reduced, not removed.
- `--source api` runs the same assertions through liveohlc, but the documented
  `to_date` end-bound disagreement between the API and the parquet store means
  the last bar of a window can differ by source. Compare like with like.
