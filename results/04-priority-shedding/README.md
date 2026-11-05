# Overload with mixed priorities: shed bulk first

Half the traffic is critical (a user pressed play) and half is bulk work that
can wait (prefetching, logging, background refresh), at 2x capacity in total.
A plain limiter sheds both equally. A priority-aware one holds back 30% of the
limit for critical traffic. How much critical traffic survives each way?

- **Capacity:** 4 DB connections × 40 ms ≈ 100 req/s at the start
- **Offered load:** constant 200 req/s
- **Client deadline:** 1000 ms
- **Scored window:** t = 5–30 s

![Critical vs bulk success](priority.svg)

| strategy | critical answered | bulk answered | efficiency | p99 | shed | timed out |
|---|--:|--:|--:|--:|--:|--:|
| `gradient` | 49.0% | 50.7% | 99.8% | 716 ms | 50.1% | 0.0% |
| `gradient+priority` | 98.3% | 2.6% | 99.8% | 572 ms | 50.1% | 0.0% |
| `vegas` | 50.4% | 49.0% | 99.4% | 218 ms | 50.3% | 0.0% |
| `vegas+priority` | 95.4% | 5.1% | 99.4% | 175 ms | 50.3% | 0.0% |

**efficiency**: goodput ÷ best possible (min of offered load and capacity, second by second). **shed**: rejected immediately with 503. **timed out**: the client gave up waiting. **wasted work**: requests the server finished after the client had already given up. Capacity is the nominal connections × 1000 / service_ms, so a policy that loses nothing can measure a little over 100%.

![Goodput per strategy](goodput.svg)

![Concurrency limit over time](limits.svg)

![p99 latency](latency.svg)

Strategies:

- `gradient`: delay-based, Gradient2 style (short vs long-term RTT)
- `vegas`: delay-based, TCP Vegas style (minimum-RTT queue estimate)
- `+priority`: same limit, but bulk requests may only use 70% of it

Per-second data for every strategy: [`seconds.csv`](seconds.csv). Reproduce with `python -m goodput run scenarios/04-priority-shedding.toml`.
