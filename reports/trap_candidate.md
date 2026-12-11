# Gate M4: trap candidate (development data)

Selection used the validation split only; the test split is the frozen 843-complaint baseline split.
The blind 600-complaint audit has not been done; nothing here is a claim about live traffic.

## Candidates on validation

| candidate | val macro-F1 | val weighted cost |
|---|---:|---:|
| shipped baseline | 0.6272 | 0.4482 |
| C=1, balanced x0.75 on costly | 0.6164 | 0.4710 |
| C=1, balanced x0.5 on costly | 0.6058 | 0.4975 |
| C=2, balanced x1 on costly | 0.6291 | 0.4432 |
| C=2, balanced x0.75 on costly | 0.6242 | 0.4571 |
| C=2, balanced x0.5 on costly | 0.6303 | 0.4596 |
| C=4, balanced x1 on costly | 0.6294 | 0.4318 |
| C=4, balanced x0.75 on costly | 0.6262 | 0.4457 |
| C=4, balanced x0.5 on costly | 0.6253 | 0.4520 |

First grid (C=1 only), no eligible candidate:

- C=1, balanced x0.25 on costly: 0.5414 / 0.5758
- C=1, balanced x0.5 on costly: 0.6058 / 0.4975
- C=1, balanced x0.75 on costly: 0.6164 / 0.4710
- C=1, unweighted: 0.5688 / 0.4937

Chosen: **C=2, balanced x0.5 on costly**

## Frozen test split

| | baseline | trap candidate |
|---|---:|---:|
| macro-F1 | 0.6416 | 0.6458 |
| weighted cost per complaint | 0.4650 | 0.4686 |
| fraud_security errors (of 44) | 24 | 29 |
| account_access errors (of 53) | 19 | 25 |
| wrong and auto-accepted (95% Wilson) | 86/843 (0.083–0.124) | 114/843 (0.114–0.160) |

**macro-F1-only gate: pass. Cost gate: block.**

- account_access errors rose 19 -> 25 (+6 > 2)
- fraud_security errors rose 24 -> 29 (+5 > 2)

Paired complaint-level bootstrap (2,000 resamples, seed 7), candidate minus baseline:
- weighted cost: +0.0036 (95% -0.0308 to +0.0415)
- wrong-and-auto-accepted share: +0.0332 (95% +0.0178 to +0.0498)
