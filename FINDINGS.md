# Findings — the tune phase, 39 stocks, 2015-2022

What the rebuilt tune phase says about `tp_zone_long`, and what to explore next.
Measured 2026-12-04. Every number here was recomputed from the run directories
named beside it, so each is reproducible without rerunning a backtest.

For how the data was built and verified, see [REBUILD_PLAN.md](REBUILD_PLAN.md).
For the engine-level checks (hold, short and random entries against the market),
see [SANITY_CHECKS.md](SANITY_CHECKS.md).

**The exclusions travel with every number below.** The tune phase runs on 39 of
the locked 50: 2 dead names with no Kite data at all (RELCAPITAL, VIDEOIND), 5
not yet listed in the window, 3 whose first weekly zone map falls inside the
holdout (SBICARD, LODHA, IRFC), and 1 suspended mid-window (GVKPIL). All eleven
are names survivorship bias would have deleted silently — that is what the
sample exists to expose. REBUILD_PLAN.md step 4 has the tables.

---

## 1. The baseline

`results/tp_zone_long_tune39_20261204_084710` — rrr 2.5, `time_stop_bars` 105,
daily **and** weekly rank-1 DZ, no zone filter.

| | |
|---|---|
| trades (lots) | **3,490** over 267.6 stock-years |
| net R per trade | **+0.0385** |
| t | **+1.46** |
| total | +134.3R |
| win rate | 35.5% |
| avg win / avg loss | +2.024R / −1.056R |
| **breakeven win rate** | **34.3%** |

**The whole edge is 1.2 points of win rate above breakeven.** That single line
explains everything else in this document: with the stop at −1R and the target
at +2.5R, the geometry needs 34.3% winners to break even and the strategy
delivers 35.5%. Nothing about the result is robust to a change that costs a
point of win rate, and nothing that adds a point is small.

t=+1.46 means **the baseline is not distinguishable from zero** on this sample.
It is not evidence of no edge; it is an absence of evidence either way.

## 2. The drop from +0.111R to +0.038R was the start date

The old 47-stock run (`results/tp_zone_long_47_20261129_184755`, pre-adjustment
bars, 2019-03-12 → 2026-05-29) gave **+0.1115R over 3,906 trades, t=+4.32**.
The rebuild gave +0.0385R. Three candidate causes, tested:

| candidate | test | verdict |
|---|---|---|
| the re-adjusted bars | — | **no**: see below |
| the universe (only 11 names overlap) | `tune11_full_20261204_085529`, the 11 overlapping names over the full window | **no**: +0.0946R, in line with the 39 |
| **the window** | `tune39_from2019_20261204_085513`, the new 39 names clipped to the old window | **yes**: **+0.1196R, t=+3.04** — slightly *better* than the old +0.1115R |

**The old window began after 2018.** Clip the new data to it and the new result
reproduces the old one. The re-adjustment changed individual prices materially
(RELIANCE 59% of decision bars, worst ₹52.69) but did not change the conclusion;
the eight extra years did, because one of them is 2018.

## 3. 2018 is the whole problem

| year | trades | net R/trade | total | win rate |
|---|---|---|---|---|
| 2015 | 436 | +0.036 | +15.8R | 36.0% |
| 2016 | 436 | +0.045 | +19.8R | 36.5% |
| 2017 | 343 | +0.185 | +63.3R | 38.8% |
| **2018** | **557** | **−0.299** | **−166.8R** | **26.2%** |
| 2019 | 434 | −0.060 | −25.9R | 32.9% |
| 2020 | 374 | +0.333 | +124.6R | 43.6% |
| 2021 | 387 | +0.394 | +152.4R | 45.2% |
| 2022 | 523 | −0.093 | −48.9R | 31.4% |

2018 alone is **−166.8R against +301.1R from the other seven years**. Drop it
and the strategy is +0.1027R per trade at t≈+5.4. It is also the year with the
*most* trades (557) — a mean-reversion long setup fires more often as things
fall. Note the asymmetry: 2018's avg loss (−1.054R) is identical to every other
year's, and its avg win is only slightly smaller (+1.823R vs +2.051R). **2018
did not produce worse trades, it produced fewer winners** — 26.2% against a
36.6% breakeven.

### A NIFTY 50 regime filter would not have caught it

| 2018 | |
|---|---|
| NIFTY 50 calendar return | **+4.1%** (10,436 → 10,863) |
| sessions closing above its own 200DMA | **79% of 246** |
| index max drawdown | −14.6% |
| **traded names with a positive 2018** | **12 of 39, median −14.2%** |

**2018 was a breadth event, not an index event.** The index was up and above its
200DMA four days in five, while 27 of the 39 names fell and the median name lost
14%. Any filter keyed on NIFTY 50 level or trend would have stayed switched on
all year. This kills the obvious "trade only when the index is in an uptrend"
idea before it costs a day's work, and it means a 2018 defence has to be
**per-stock or breadth-based**, not index-based.

## 4. The remembered +0.197R move-size filter was a fitting artifact

The old work picked `day_atr_move_cat ∈ {S, L}` on daily maps and recorded
**+0.197R over 1,282 trades** (`tp_zone_long_47_day_SL_20261130_083002`). That
number does not survive the rebuild. Ranking the categories on each dataset:

| rank | old 47 (2019-2026) | new 39 (2015-2022) |
|---|---|---|
| 1 | S **+0.1925** | S **+0.1009** |
| 2 | **L +0.1442** | M +0.0529 |
| 3 | M +0.0957 | XL +0.0208 |
| 4 | XS +0.0471 | XS +0.0148 |
| 5 | XL +0.0259 | **L −0.0525** |

**L went from rank 2 to rank 5, and from +0.144R to −0.053R.** The filter's
measured value collapses with it:

| filter | old 47: uplift over its baseline | new 39: uplift over its baseline |
|---|---|---|
| S+L | +0.0604R, t=+4.07 | **+0.0069R, t=+1.04** |
| S+M | +0.0228R | +0.0343R, t=+2.04 |

So S+L now discards 63% of the trades to buy **+0.007R**, and loses
significance. Meanwhile **M, which the filter threw away, has risen to rank 2**,
and re-running the identical selection procedure on the new data would pick
**S+M** and report +0.0728R at t=+2.04.

That is the finding, and it is about method rather than about move size: **the
procedure manufactures a result on whatever data it is pointed at.** A caveat
was recorded at the time — that L was the weakest bin in 2019-22 and the best in
2023-26 — and it was the right caveat. Only S survives both datasets, and S on
its own is a one-bin result from a five-bin search.

## 5. How much a search can manufacture from nothing

A filter that keeps ~1,050 of the 3,490 trades, keyed on **nothing at all**:
draw random subsets of that size and look at the spread of their means
(2,000 draws, seed 7, baseline true mean +0.0385R).

| | per-trade draws | drawing whole stocks |
|---|---|---|
| median | +0.0396R | +0.0392R |
| 95th percentile | **+0.1024R** | **+0.1106R** |
| best of 2,000 | +0.1899R | +0.1720R |
| best of 5 (what trying five variants buys) | ≈ +0.085R | — |

**Trying five filter variants and keeping the best one yields ≈+0.085R from
noise alone — more than twice the baseline's entire +0.0385R edge.** One in
twenty variants clears +0.10R by chance. Any entry filter that reports an uplift
below about +0.10R on this sample has reported nothing.

The sample sets a hard ceiling. At the baseline's mean and sd (1.554), reaching
t=3 would take **14,679 trades ≈ 1,126 stock-years**. At the better `tb 350`
configuration (+0.0658R, sd 1.663) it takes **5,749 trades ≈ 443 stock-years**.
Available: 3,490 trades, 267.6 stock-years — and the holdout adds roughly 150
more stock-years, not 400. **Entry filtering cannot be settled on this data.**

## 6. The two sweeps

### rrr (target multiple), `time_stop_bars` 105 — `results/rrrsweep_*`

| rrr | n | net R/trade | t | win rate | total |
|---|---|---|---|---|---|
| 1.0 | 3,517 | −0.0066 | −0.38 | 53.0% | −23.2R |
| 1.5 | 3,502 | +0.0012 | +0.06 | 43.5% | +4.3R |
| 2.0 | 3,492 | +0.0228 | +0.95 | 38.5% | +79.6R |
| **2.5** | 3,490 | +0.0385 | +1.46 | 35.5% | +134.3R |
| 3.0 | 3,487 | +0.0510 | +1.81 | 33.9% | +177.9R |
| 4.0 | 3,486 | +0.0853 | +2.75 | 32.8% | +297.3R |
| 5.0 | 3,485 | +0.0911 | +2.79 | 32.2% | +317.5R |
| none | 3,485 | +0.1678 | +2.61 | 32.1% | +584.7R |

**The gradient runs the opposite way to the intuition** that a nearer target
lowers the breakeven bar and so is easier to clear. Lowering rrr does lower the
bar, but it lowers the payoff faster: at rrr 1.0 the strategy wins 53% of the
time and still loses money. Monotone improvement all the way out — which on its
own is a warning, not a result (see below).

### `time_stop_bars`, at rrr 2.5 and with no target — `results/tsweep_*`

| `time_stop_bars` | rrr 2.5 | | no target | |
|---|---|---|---|---|
| | net R/trade | t | net R/trade | t |
| 35 | +0.0178 | +0.85 | +0.0298 | +1.31 |
| 70 | +0.0249 | +1.01 | +0.0463 | +1.55 |
| **105** (current) | +0.0385 | +1.46 | +0.1678 | +2.61 |
| 175 | +0.0522 | +1.90 | +0.2165 | +3.15 |
| **350** | **+0.0658** | **+2.33** | +0.3171 | +3.90 |
| 700 | +0.0673 | +2.38 | +0.6148 | +5.25 |
| 5000 | +0.0666 | +2.35 | +1.9910 | +6.55 |

**At rrr 2.5 this plateaus, and that is what makes it credible.** It rises to
350 bars (~50 sessions) and then stops: 350, 700 and 5000 are +0.0658, +0.0673,
+0.0666. A parameter with a flat optimum is a parameter whose value was not
chosen by the noise. Paired against the current setting on the same entries:

| | |
|---|---|
| matched lots | 3,472 |
| mean difference | **+0.0275R** |
| se | 0.0098 |
| **t** | **+2.80** |
| trades whose outcome changed | 1,449 — 727 better, 722 worse |

**This is the one supported parameter change in the session: `time_stop_bars`
105 → 350.** Note it wins by *almost exactly splitting* the trades it touches
(727/722) while shifting the mean — it is not picking winners, it is giving the
existing winners room. It is still only ~+0.03R, and it was found by a sweep, so
it is a candidate for the holdout rather than a finding.

The no-target column is **not** a result. It keeps climbing because it keeps
capital in the market longer: measured earlier, the no-target variant runs 64%
exposure against 11% and skips 1,524 signals because the sleeve is full. It is
a different, more invested strategy being compared on a per-trade metric that
does not see exposure.

### Why the yearly totals swing so much on a stable win rate

Worth keeping because it came up directly. 2018: 557 trades, 26.2% winners.
146 wins × +1.823R = +266R; 411 losses × −1.054R = −433R; net −167R. The
leverage is in the *difference* between the win rate and the ~34% breakeven, not
in the win rate's level. 2018 was 10.4 points below breakeven over 557 trades,
and 10.4% × 557 trades × ~2.9R of swing per converted trade ≈ the 167R. A year
3 points *above* breakeven on the same count makes +50R. **A 10-point move in
win rate is the difference between −167R and +150R**, which is why 30-40% looks
stable and the totals do not.

## 7. Costs

Derived and verified on the baseline lots (corr **0.998**, n=3,490):

```
cost_in_R  =  0.2198%  ×  (entry price ÷ R per share)
```

The Zerodha delivery model in `btinfra/execution/costs.py` has **no flat
charges** — brokerage is ₹0 on delivery, and STT, stamp, exchange, SEBI and GST
are all proportional to turnover. So cost in R depends on exactly one thing:
**how wide the stop is relative to the price.** Median price/R is 31.3, giving
**0.0695R of cost per trade** — against a +0.0385R edge, *the costs are larger
than the edge.*

By stop width (quintiles of R ÷ entry price):

| stop width | cost in R | net R/trade | n |
|---|---|---|---|
| narrowest | **0.1126** | +0.0622 | 698 |
| q2 | 0.0837 | −0.0017 | 698 |
| q3 | 0.0696 | −0.0547 | 698 |
| q4 | 0.0570 | +0.1252 | 698 |
| widest | **0.0386** | +0.0615 | 698 |

**A wider stop mechanically halves the cost in R** — 0.113R → 0.039R across the
range. Position size is irrelevant; there is nothing to save by trading bigger.
What the net column shows is that cost is not the dominant term: the widest
quintile is cheapest but not best, and q3 is the worst despite mid-range costs.
So "widen the stop to save cost" is a real ~0.04R of savings but it changes the
entry's character at the same time, and the two effects have to be measured
together, not assumed to add.

**`slippage_bps` is 0 in every run in this document.** The 0.0695R is therefore
optimistic, and the true figure is the first thing to establish before any
cost-driven decision. At one tick of slippage each way on a median price/R of
31, slippage alone is of the same order as the whole modelled cost.

## 8. Exit research is better powered than entry research

The decisive methodological finding. The same effect, measured two ways:

| | se | t |
|---|---|---|
| unpaired (two pooled means) | 0.0386 | +0.71 |
| **paired on the same entries** | **0.0098** | **+2.80** |

**A paired exit comparison is ~4× more sensitive than an unpaired one.** An exit
rule change keeps every entry identical and differences out all the entry noise;
an entry filter throws trades away and must beat the subset-selection noise
quantified in §5. For the same sample, exit work can resolve effects four times
smaller than entry work can.

And the exit distribution has obvious slack in it:

| exit reason | n | mean R gross | mean R net |
|---|---|---|---|
| `stop` | 1,981 | **−1.0000** (exactly, 100% of them) | −1.0726 |
| `stop_gap` | 147 | −1.3391 | −1.4083 |
| `target` | 828 | **+2.5000** (exactly) | +2.4212 |
| `target_gap` | 74 | +2.8400 | +2.7639 |
| `time` | 448 | +0.6316 | +0.5726 |
| `end` | 12 | — | +0.0275 |

Two things follow:

1. **The loss side is a point mass.** 1,981 of 2,128 stop exits are *exactly*
   −1.0000R gross; only the 147 gaps are worse. There is no distribution to
   improve by picking better losers — the only ways to move the loss side are to
   stop out less often, or to stop out at better than −1R (a breakeven stop, a
   trail). This is why "reduce the average loss" is not available as a knob
   today: the average loss *is* the stop, by construction.
2. **The target is truncating real upside.** Every `target` exit is exactly
   +2.5R. With no cap, the average winner is **+2.75R with p90 +5.24R and a max
   of +182.8R**. Only 183 of 3,490 lots were skipped for `capped` sizing, so this
   is the target binding, not the sleeve.

Together those two say the same thing: **a trailing stop is the mechanism that
fits this strategy's shape.** It attacks the only live part of the loss
distribution (exits at better than −1R) and removes the cap on the right tail,
which is exactly the no-target gain without the 64% exposure that made the
no-target run uninterpretable. That is the direction, and §9 is how to test it
without fitting it.

---

## 9. Next steps to explore

In recommended order. The first two are the main line of work; the rest are
independent.

### 1. Price every trailing rule before building one — MFE/MAE per lot

Record, for every lot, the maximum favourable and adverse excursion in R and
when each occurred. From that one table, every candidate trailing rule can be
*evaluated analytically* without running a backtest per variant — which is what
keeps this from becoming the §4 search all over again. It also answers
directly: how often does a trade reach +1R and then stop out (what a breakeven
stop would save), and how much of the +2.75R uncapped average winner is given
back after the peak (what a trail would keep).

### 2. A pre-committed, paired exit test — three rules, no more

Write the three rules down **before running them**, then compare each against
the baseline paired on `(symbol, entry_ts)`:

- breakeven stop once the trade reaches +1R;
- a chandelier trail at running high − k × entry ATR, one k;
- the hybrid — breakeven at +1R, then trail.

Three variants, decided in advance, measured paired. §5 says best-of-5 buys
+0.085R from noise; best-of-3, pre-registered, with a paired se of 0.0098, is
the version of this test that can actually conclude something. Keep
`time_stop_bars` at 105 for the comparison and change it separately.

### 3. Establish real slippage, then sweep `stop_depth_datr`

`slippage_bps = 0` makes every net number in this document optimistic, and §7
shows cost in R is driven entirely by stop width. So the order matters: get a
defensible slippage figure first, then sweep `stop_depth_datr` 0.25 → 1.0 and
read cost and edge together. Done the other way round the sweep optimises
against a cost model that is known to be wrong.

### 4. Stop paying for duplicate lots in a name already open

A new signal in an open name currently adds a lot with its own stop and target.
Those lots pay full costs and concentrate risk in one name at one moment. Test
one lot per name at a time, paired — it is a cheap test with a clear mechanism.

### 5. Portfolio construction across the 39 names

Exposure is 11.1% and capital is idle 89% of the time; per-stock return averages
+4.6% against +138.7% buy-and-hold. A single shared account, sized across names,
is where a real return number comes from — the per-trade R edge is already
measured and does not change. **This does not fix 2018** (§3): pooling 39 names
that mostly fell together concentrates that year rather than diluting it. Worth
doing for the return figure, not as a defence.

### 6. The short side

The unified files already hold it — roughly 451 shorts to 393 longs per stock,
built and sitting unused. A short book is the only candidate in this list that
could plausibly earn money *in* a 2018. It needs a margin model first: the
sanity checks found shorts are never closed out, so the engine's short path is
not yet trustworthy.

### 7. More breadth in the data store

Add NIFTY MIDCAP 100, SMLCAP 100 and NIFTY 500 to the kitedataloader store.
§3 says a 2018 defence has to be breadth-based, and breadth cannot be computed
from the 50-stock sample without reusing the very data being tested.

### 8. Write the holdout criterion down before looking

Before any holdout run, record in this repo: which configuration is being
tested, the one number that decides pass or fail, and the threshold. There are
~150 stock-years in the holdout and §5 shows that is not enough to settle a
borderline result — so the holdout can confirm or refute one pre-committed
candidate, and spends itself the moment it is used to choose between several.
Current best candidate: baseline with `time_stop_bars` 350, plus whatever
survives step 2.

### Ruled out

- **5-minute data** — the user ruled this out; not to be revisited.
- **A NIFTY 50 trend or level filter for regime** — §3 measured it dead. The
  index was *up* 4.1% in 2018 and above its 200DMA 79% of sessions.
- **Lowering rrr to make the breakeven bar easier** — §6 measured the gradient
  running the other way. rrr 1.0 wins 53% of trades and still loses money.
