# NOMINAL — the verification OS for physical engineering

**DESIGN → VERIFY → BUILD → MEASURE → LEARN.**

Write the design intent once. The system proves the maths, propagates
uncertainty, checks every constraint, refuses to claim what it cannot
establish, freezes the prediction when hardware is built, pairs it with what
the bench actually measured, and accumulates statistically defensible
empirical calibration over time.

100% local. Python 3 standard library only. The codebase contains no outbound
network call — your unreleased design maths never leaves the machine.

```
python3 run.py                  # http://127.0.0.1:4770, opens your browser
python3 run.py verify FILE.nom  # exit 0 only on PASS — CI friendly
python3 run.py report FILE.nom  # the full Design Verification Record
```

---

## Why

~90% of PCB prototypes fail their first spin; the typical project burns 2.9
respins at roughly $44,000 and 4–8 weeks each. The dominant cause is not
manufacturing — it is spec-level error: rating violations, voltage-domain
conflicts, tolerance stacks that die at the corners. All of it passes DRC,
because DRC checks whether you can *build* it, not whether it will *work*.

The discipline that catches these — worst-case circuit analysis — takes a year
to learn and is practised almost nowhere outside aerospace. The tool actually
used for design maths is a spreadsheet, which has a measured ~94% chance of
containing at least one error, and has no units, no tolerances, no tests, and
no memory of ever having been wrong.

## The central object: a verifiable claim

```
Vref   = 0.8 V +- 1%   {src: datasheet, ref: "TPS62840 Vfb over temp"}
Vgoal  = 3.3 V         {src: spec, ref: "load supply rail"}
R1     = 10 kohm +- 1% {src: datasheet, pmax: 100 mW}
R2     = e96(R1 * Vref / (Vgoal - Vref)) +- 1% {src: datasheet}

Vout   = Vref * (1 + R1 / R2)
P_R1   = power_v(Vout - Vref, R1)

assert Vout in 3.3 V +- 2.5% : "supply window of the downstream load"
derate P_R1 < 50% of R1.pmax as r1_power
```

Every claim is resolved four independent ways on every keystroke — nominal,
worst case, RSS, Monte Carlo — into one of **three** states.

## PASS / FAIL / UNKNOWN

| state | meaning |
|---|---|
| **PASS** | established at nominal and across the entire declared space |
| **FAIL** | a reachable operating point violates it — proof by counterexample |
| **UNKNOWN** | the engine cannot establish either, and says so |

UNKNOWN is the point of the design. A tool that cannot say "I don't know" will
eventually say PASS about something it never checked. A claim resolves UNKNOWN
when a PASS would have been a lie:

- **it rests on a value nobody bounded** — a bare `Rth = 150 K/W` with no
  tolerance and no source is an engineering assumption, and a claim built on
  one is not established. Tag it `{src: datasheet}` (a guarantee), `{src: spec}`
  (a requirement you impose), or give it a tolerance.
- **a model was used outside its declared validity domain** — 22 functions
  carry published domains; `buck_duty(3.3 V, 5 V)` is refused, not extrapolated.
- **the corner search was sampled rather than exhaustive.** Note the asymmetry
  that makes this sound: sampling can *prove failure* — a violating point is a
  counterexample — but can never prove success. So a sampled search that finds
  a violation still yields FAIL; one that finds none yields UNKNOWN.
- **the response is non-monotone**, so the true extreme may lie between the
  corners rather than at one.
- **the arithmetic faulted** somewhere inside the space you declared reachable.

## Correlation is modelled, not assumed away

The most consequential error in tolerance analysis is treating correlated
parts as independent. Two resistors from one reel, a matched divider pair, a
resistor network — these do not wander independently.

```
R1 = 10 kohm +- 1% {lot: net1}
R2 = 20 kohm +- 1% {lot: net1}     # same reel: they move together
```

Members of a correlation group share one normalised deviation. Corners
enumerate over *groups*; Monte Carlo draws one deviation per group; RSS sums
contributions *within* a group before combining groups in quadrature. The
effect is not cosmetic:

| | worst case on Vout | σ | verdict vs ±0.5% |
|---|---|---|---|
| independent ±1% | 7.946 … 8.053 V | 21.8 mV | **FAIL** |
| matched pair | 8.000 … 8.000 V | ~0 | **PASS** |

An input with no declared group is its own singleton, which recovers the fully
independent case exactly.

## Worst case that is actually the worst case

Corner enumeration finds the true extreme only where the response is monotone
in every variable. Where it is not — `V*(V-Vo)`, resonances, anything with an
interior optimum — the extreme sits *between* corners and a pure corner search
silently under-reports the spread. NOMINAL enumerates corners, then runs a
coordinate search (coarse grid, then golden section) from the best corners:

```
Pd = Vin * (Vin - Vo) / 10 ohm ,  Vin = 2 V .. 20 V,  Vo = 5 V
corners alone     -600 mW … 30 W
with refinement   -625 mW … 30 W      (analytic minimum, at Vin = 2.5 V)
```

and the claim resolves UNKNOWN, because a search result is not an enumeration.

## Failure explanation, not a red light

A failed claim reports the required range, the calculated range, the
worst-case margin in both percent and absolute units, the Monte Carlo yield,
ranked contributors by correlation group, the assumptions it rests on, and
corrective actions — where every yield figure is a **fresh re-simulation**,
not a heuristic:

```
✗ A1  assert droop < droop_max
      required    < 150 mV
      calculated  64.44 mV … 198.3 mV   (nominal 115 mV)
      margin      -32.2%   (-48.31 mV)      yield 91.193%
      1. t_resp   55.5%   2. C_nom  35.6%   3. Istep  8.9%
      → halving C_nom's tolerance moves measured yield 91.2% → 96.2%
      → t_resp alone accounts for 56% — fixing anything else first is wasted
      → if the hardware cannot improve, the requirement must move, and that is
        a spec change, not a verification result
```

## The Red Team

Verification answers the question you asked. Twenty checks ask the ones you
didn't: unbounded values, missing temperature or load conditions, ratings
declared but never checked, absolute maxima checked without derating, nominal-
PASS/worst-case-FAIL, distribution tails escaping the requirement, hidden
dependencies severed by a tolerance, identical parts modelled as independent,
contradictory requirements, catastrophic cancellation, results dominated by
their own uncertainty, models outside validity, assumptions with no source.

Each finding names the symbol, explains the mechanism, and gives the edit that
resolves it. CRITICAL means a claim is being trusted that is not actually
established, or the design is unsafe.

## Provenance you can interrogate

Every value declares what kind of thing it is — `datasheet`, `spec`,
`assumption`, `measured` — and every result can be traced:

```
Tj                         75.89 degC          derived     100.0%
├── Tamb                   10 degC .. 55 degC  spec         71.9%
├── P_ldo                  289.3 mW            derived      25.4%
│   ├── Iload              120 mA .. 220 mA    spec         23.1%
│   ├── Vin                4.85 V .. 5.15 V    datasheet     2.1%
│   └── Vout               3.25 V .. 3.349 V   datasheet     0.2%
└── Rth_ja                 135 K/W .. 165 K/W  assumption    2.7%
```

Where a correlation group straddles two branches the trace says the split is
approximate rather than pretending otherwise.

Every run carries a model hash, a component-dataset hash (E-series tables,
validity domains, function signatures, constants), an analysis hash, the
solver version, the seed and the full configuration. Same sheet + same seed +
same engine ⇒ bit-identical analysis hash.

## The reality loop

**Freezing.** A build snapshots the predictions of a specific run together
with the hashes that produced them. Measurements pair against the *frozen*
prediction, not against whatever the sheet says today — otherwise editing the
model silently rewrites history and every residual becomes meaningless. This
is enforced, not advisory: a measurement without a build is rejected.

**Evidence.** A correction is applied only when the data earns one. The store
computes the standard error and a t-based 95% confidence interval on the mean
residual, and refuses when the interval contains zero, when the sample is too
small, or when the history's conditions don't match the question:

```
n=2   INSUFFICIENT EVIDENCE  only 2 paired measurements; a correction needs 5
n=8   NOT SIGNIFICANT        mean residual +0.00%, 95% CI [-0.19%, +0.19%]
                             contains zero — correcting would be fitting noise
n=5   APPLICABLE             global bias of +2.549 K is significant at 95%
                             confidence [+1.989 K, +3.108 K] (absolute scale)
```

**Scale.** A residual is only a percentage when the quantity has a true zero.
Predicting 75.9 °C and measuring 78.2 °C is a 2.3 K error, not the 0.66% you
get by dividing absolute kelvin — so interval-scale quantities calibrate in
absolute units and say so.

**Coverage.** The single most diagnostic number in the loop: how often reality
landed inside the predicted worst case. A tool claiming worst-case bounds that
captures reality 60% of the time is not conservative — it is wrong, and now it
knows.

## The sheet language

```
@title / @rev / @mc / @seed          metadata
> prose                              lands in the record as design intent

Vin  = 12 V +- 5%  {src: datasheet, ref: "...", lot: reelA, pmax: 250 mW}
T    = -20 degC .. 85 degC           an operating envelope, not an uncertainty
Voff = 0 uV +- 25 uV ~normal         absolute tolerance, normal (3σ)
P_tx = 20 +- 1                       dimensionless: ±1 absolute, dB-friendly
R2   = e96(R1 * 2) +- 1%             ideal value snapped to a real E96 part
Tj   = junction_temp(P, Rth, Ta) -> degC

assert Vout in 3.3 V +- 2% : "why"   window claim
assert err  in -2% .. 2%             range claim
assert Tj < Tj_max                   comparison claim
derate P < 80% of R.pmax as tag      derating claim, reports utilisation
sweep Vin from 9 V to 16 V steps 40 of Vout
```

Rules with teeth: tolerances attach only to declarations (a derived quantity's
spread is *computed*, never asserted); a percent tolerance on a `degC` input is
rejected because it would apply to absolute kelvin; a rating declared but never
checked raises a finding.

## Function library — 116 functions, all dimension-checked

**analog / power / thermal** dividers, Johnson and shot noise, junction
temperature, buck/boost/LDO, capacitor droop and energy, RC/RL/LC, ADC
LSB/SNR/ENOB, copper trace resistance, IPC-2221 trace width, **MLCC DC-bias
derating** · **digital / timing** I²C pull-up window, logic noise margins,
crystal load caps, setup/hold slack, CMOS dynamic power, Johnson knee
frequency, baud error · **RF / SI** dBm↔W, FSPL, noise floor, Friis cascade
NF, skin depth, Γ/VSWR/return loss, microstrip and stripline impedance,
critical length · **E-series** `e3…e192` snapping from the published IEC 60063
tables, including the standard's irregular values.

Empirical models say so in their docs and carry validity domains. They exist so
the effect is never silently zero — confirm against vendor data before
production.

## Architecture

```
nominal/version.py    the single engine version stamped into every analysis hash
nominal/units.py      dimension vectors over SI base units; compound units
nominal/parser.py     tokeniser + Pratt parser; every node carries its column
nominal/funcs.py      116 dimension-checked functions, E-series, validity domains
nominal/engine.py     parsing, dimensional analysis, dependency graph, compilation
nominal/sampling.py   correlation groups: corners and Monte Carlo
nominal/analysis.py   worst case + interior refinement, RSS, MC, tri-state claims,
                      attribution, interventions, sweeps, provenance
nominal/redteam.py    20 checks for what was never established
nominal/trace.py      dependency and provenance trees
nominal/store.py      SQLite evidence: runs → frozen builds → measurements →
                      residuals → gated calibration
nominal/report.py     the Design Verification Record
nominal/server.py     stdlib HTTP, 127.0.0.1 only
web/                  the interface (vanilla JS, no CDN, no fonts fetched)
tests/                126 tests in three suites — run `python3 -m tests.run_all`
```

| suite | tests | covers |
|---|---|---|
| `test_engine.py` | 91 | units, parser, dimensional safety, provenance, correlation, propagation, tri-state resolution, red team, trace, physics known-values, store, record, every shipped example |
| `test_server.py` | 22 | the HTTP API against a live socket: routing, JSON shape, status codes, path traversal, dimension rejection, freeze/measure/calibrate |
| `test_properties.py` | 13 | invariants over randomised inputs: the calibration gate, compiler injection resistance, sampling marginals and correlation |

## Compilation and safety

Sheet expressions compile to Python bytecode by constructing a Python **AST
directly** — not by emitting source text and calling `eval` on it. That
distinction is the whole security model: a string-emitting compiler has a
syntax-injection surface, where an identifier or literal that escapes its
quoting becomes code. Building `ast` nodes makes that class of bug
unrepresentable, because a symbol name is a `Constant` node rather than
characters that could close a quote and open a call.

The generated bytecode is identical to the string path, so there is no
performance cost — which matters, because Monte Carlo evaluates the derived
chain up to 200,000 times per run and a tree-walking interpreter would be
several times slower.

`test_properties.py` asserts this rather than assuming it: symbols named
`__import__`, `eval`, `exec`, `globals` evaluate as ordinary data; injection
attempts through unit and string literals cannot escape; and the emitted AST
is walked to confirm it contains no `Name` node outside the four lookup tables
and no `Call` whose callee is anything but a subscript of the function table.

Monte Carlo sub-streams are derived by hashing the declared seed with a purpose
label (`derive_seed(seed, "probe/half/reelA")`) rather than by offsetting it
with small constants, so probe streams cannot collide with the baseline or
with each other while results stay bit-reproducible.

## Errors point at the problem

Every AST node records its source column, so a dimension error names the
offending argument rather than the line:

```
line 5, column 31: argument 3 of buck_ripple_i() must be m^2*kg/s^2*A^2,
                   got [s^4*A^2/m^2*kg] - signature: buck_ripple_i(v_in, v_out, l, f_sw)

    x = buck_ripple_i(Vin, 3.3 V, L, f)
                                  ^
```

Data lives in `data/nominal.db`. Back it up by copying the file.

## Honest limits

- Worst case is exhaustive to 2^14 corners; beyond that it samples, **labels
  the result an estimate, and refuses to call a clean sample a PASS**.
- Interior refinement is a search, not a proof. It improves the bound and flags
  that it did.
- RSS is first-order; strongly non-linear sheets should lean on Monte Carlo.
- The MLCC bias model is a screening curve, not your vendor's data.
- Correlation is all-or-nothing per group; partial correlation coefficients are
  not modelled yet.
- This proves your *model*. It cannot know physics you did not write down —
  which is what the measurement loop is for.
