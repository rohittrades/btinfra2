# Engine sanity checks

Three questions asked of the engine on the
[point-in-time Nifty 50](#the-universe), every stock, every bar:

| | check | the question |
|---|---|---|
| 1 | buy and hold | does holding one stock reproduce **that stock's own return**? |
| 2 | sell and hold | does shorting it reproduce **minus that return**? |
| 3 | random entries | do random trades reproduce **the returns that were available**? |

```bash
./venv/bin/python scripts/sanity_checks.py                 # all three, day bars, --phase all
./venv/bin/python scripts/sanity_checks.py --phase tune --interval 60minute --checks 1,2,3   # the benchmark's
./venv/bin/python scripts/sanity_checks.py --checks 1,2
./venv/bin/python scripts/sanity_checks.py --source api    # through liveohlc
./venv/bin/python scripts/sanity_checks.py --csv results/sanity.csv
```

The script prints one `✓`/`✗` per assertion and exits non-zero if any failed.
Reads only the parquet store by default (`DATA_ROOT`, the same store liveohlc
serves), so it never needs a server up.

These are not smoke tests. `scripts/smoke/` asks whether a code path runs and
whether hand-computed numbers come back; this asks whether the engine's numbers
**are the market's numbers**, at the scale of a real study, and whether a
strategy result can be read against anything at all.

**The figures below were measured on 2026-12-08 with the benchmark's command**
(`--phase tune --interval 60minute`, log
`results/null_cohort67_fresh_20261208_103424.log`). Other phases and the `day`
interval have not been measured on the current store; run them before quoting
them.

## The timeline

Default `--phase all` (2015 → 2026). **These checks fit nothing, so running them
across the holdout spends none of it**: no threshold, no parameter and no
decision comes out of them.

The one exception to watch is the **random-entry null in check 3**: it is a
property of the period it was measured on, not of the engine. Compare a strategy
against the null of the *same* phase and interval. A tuning-period null read
against a holdout result is just two different markets being compared.

```bash
./venv/bin/python scripts/sanity_checks.py --phase tune      # 2015-2022
./venv/bin/python scripts/sanity_checks.py --phase holdout   # 2023 on
```

## The universe

`databases/nse_universe/lists/nifty50_cohorts.csv`, read through
[`btinfra/data/cohorts.py`](btinfra/data/cohorts.py). Each stock is traded only
inside its own **membership spells** (the years it was actually in the Nifty 50,
a set of windows, not one), so the checks inherit the universe's bias control
instead of quietly undoing it. Over the tune phase that is 67 stocks in 68
spells.

**Three members cannot be checked at all:** HDFC (in the index 2015-2022),
CAIRN and IDFC (2015 cohort) have no Kite price data. The script prints them as
exclusions on every run rather than dropping them silently, and every number
below is that much kinder than reality.

---

## 1 · Buy and hold == benchmark

Hold one stock at 100% for its whole eligible window, frictionless, then with
delivery charges. **Exactly three things may separate the engine from the stock's
own return, and each is asserted on its own**, so the check is a set of
identities, not a tolerance:

| assertion | what a failure would mean |
|---|---|
| exactly one fill, at **bar 1's open**, never bar 0's close | the engine trades on information it has at the moment of deciding |
| fill size == `floor(weight × capital / close[0])` | sizing does not use the decision bar's price |
| `equity == leftover cash + shares × close` **to the paisa**, every bar | mark-to-market is inventing or losing money |
| `return == exposure × benchmark return`, **exactly** | the account is not the position |
| the costed run differs from the frictionless one by **exactly one buy leg** | charges leak somewhere else |
| reported costs == the cost model's own `charge()` | the blotter and the accounting disagree |
| drawdown is shallower than the stock's when cash is left over, deeper when cash was borrowed | the equity curve is not affine in the price |

### What it measured (tune, 60-minute, 67 stocks, 655,351 bars)

All of the above hold; the return identity to 6.7e-16 at worst.

```
entry gap (close[0] → open[1]) : median +0.0 bps, worst +18.1 bps
delivery charge on the one buy : median 11.86 bps
```

**The one-bar-late fill is small on hourly bars, and the charge dominates.** A
100% target does not come out as 100%: it comes out as `1 + the gap`, because
shares are sized at the decision close and bought at the next open. 7 of the 67
ended up **over** 100% invested, and the engine funded the difference by letting
cash go negative, worst **−₹1,790 on ₹10,00,000**, with no margin model and no
borrow cost. 47 of the 67 share one entry date (2015-04-01), so that count is a
handful of gaps rather than a tendency; the mechanism is what matters, and on
day bars, where the gap is overnight, it is larger.

Read against the benchmark measured from the **decision close**, the number a
reader instinctively compares to, a 100% buy-and-hold is off by a median of
−1.1 bps and up to 51 bps over the holding period. That gap is real and
unavoidable with next-bar fills; it is not an error to chase.

---

## 2 · Sell and hold == minus the benchmark

The mirror: short 100% from bar 1, same window. Every identity in check 1 again,
with the sign flipped, plus:

- **per-unit-exposure return is identical long and short** (worst 8.9e-16): the
  accounting is symmetric;
- **exposure is padded, not shaved, by under one share.** `int(w * equity // px)`
  floors toward minus infinity, so a −100% target *overshoots* where a +100%
  target *undershoots*. 63 of 67 shorts carried over 100% of equity, at most
  100.63%.

Long and short returns of the same stock therefore do **not** sum to zero: up to
0.0063 of residual, all of it that exposure asymmetry.

### The part that is not a bug but would ruin a study

**23 of 67 shorts end below zero equity** (worst −526%) and the engine keeps
running them. There is no margin call, no borrow fee and no forced close-out, so
a short held through a big rally accumulates losses a real account could never
have sustained. Any long/short result from this engine is worthless unless the
strategy closes its own shorts.

---

## 3 · Random entries reproduce the pool

`RandomEntries` (in the script) draws N random `(stock, bar)` pairs inside the
membership spells, buys a fixed notional at that bar's close, exits `hold_bars`
traded bars later at that close. No signal, no stop, no selection. Exits are not
gated, matching the strategy.

The engine assertions:

| assertion | what a failure would mean |
|---|---|
| `equity change == −Σ(qty × price) − Σ costs` | money is created or destroyed |
| `Σ lot P&L net == equity change` to the paisa | the trade log does not explain the account |
| `Σ lot costs == Σ blotter costs` | two cost paths disagree |
| no entry outside a stock's membership spells, nothing after delisting | the survivorship control is being bypassed |
| same seed → byte-identical equity curve and trade log | the engine is not deterministic |
| **cutting the run at bar k changes nothing before k** | look-ahead |

The statistical assertion is the point of the check. A random entry is a uniform
draw from the population of every `hold_bars` forward return available in the
spells, so the trades' mean gross return **must** land on that population's
mean. The population is computed straight off the panel with no engine involved:

```
pool of 651,052 20-bar forward returns : mean +0.125%, sd 3.679%
200 random entries × 20 seeds, gross   : mean +0.136%   (+0.20 se)
```

An off-by-one bar, a fill at the wrong price, or any peek at the future would
bias that mean. Tolerance is 4 se under an iid assumption; overlapping holding
periods make trades mildly correlated, so the true standard error is a little
wider than the formula and the test slightly conservative.

### The null a strategy has to clear

200 entries × 20 seeds, 20-bar hold:

| phase, interval | pool | gross/trade | **net/trade** | p10 | median | p90 | trials > 0 |
|---|---|---|---|---|---|---|---|
| `tune` 2015-2022, 60minute | 651,052 | +0.136% | **−0.086%** | −0.356% | −0.011% | +0.279% | 9/20 |

Charges take 0.222% a trade. A strategy is read against this distribution, not
against zero, and the comparison has to match its hold length and exposure
(`--hold`, `--entries`) and its phase (`--phase`). BENCHMARK.md §4 sets the
benchmark against this row.

The natural next step is the same idea applied to a real strategy: keep its
sizing, stop, target and time stop, and randomise only the entry timing. That
isolates whether the *signal* carries the edge, which a plain random long cannot
answer. Not built yet.

---

## What these checks do not cover

- **Slippage** is 0 throughout: these measure the engine, not a fill model.
- The **three members with no price data** are absent, so survivorship bias is
  reduced, not removed.
- Only `--phase tune --interval 60minute` has been measured on the current
  store; the `day` interval and the `holdout`/`all` phases have not.
- `--source api` runs the same assertions through liveohlc, but the documented
  `to_date` end-bound disagreement between the API and the parquet store means
  the last bar of a window can differ by source. Compare like with like.
