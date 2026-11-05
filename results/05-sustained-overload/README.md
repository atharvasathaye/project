# Booting straight into sustained overload

The service starts at 2x capacity and stays there (a restart in the middle of a
traffic spike). No limiter gets to see what "normal" latency looks like first.
Every adaptive limiter should shed about half the traffic. The question is how
much latency each one lets the requests it does accept pay.

- **Capacity:** 4 DB connections × 40 ms ≈ 100 req/s at the start
- **Offered load:** constant 200 req/s
- **Client deadline:** 1000 ms
- **Scored window:** t = 5–45 s

![Goodput per strategy](goodput.svg)

| strategy | efficiency | goodput | p50 | p99 | shed | timed out | wasted work |
|---|--:|--:|--:|--:|--:|--:|--:|
| `fixed-low` | 99.2% | 99.2/s | 58 ms | 81 ms | 50.4% | 0.0% | 0 |
| `aimd` | 99.3% | 99.3/s | 453 ms | 878 ms | 50.3% | 0.1% | 5 |
| `vegas` | 99.3% | 99.3/s | 129 ms | 219 ms | 50.3% | 0.0% | 0 |
| `gradient` | 99.6% | 99.6/s | 396 ms | 739 ms | 50.2% | 0.0% | 2 |

**efficiency**: goodput ÷ best possible (min of offered load and capacity, second by second). **shed**: rejected immediately with 503. **timed out**: the client gave up waiting. **wasted work**: requests the server finished after the client had already given up. Capacity is the nominal connections × 1000 / service_ms, so a policy that loses nothing can measure a little over 100%.

![Concurrency limit over time](limits.svg)

![p99 latency](latency.svg)

Strategies:

- `aimd`: loss-based AIMD; backs off only when requests exceed 500 ms
- `fixed-low`: fixed limit of 6, hand-tuned for the starting capacity
- `gradient`: delay-based, Gradient2 style (short vs long-term RTT)
- `vegas`: delay-based, TCP Vegas style (minimum-RTT queue estimate)

Per-second data for every strategy: [`seconds.csv`](seconds.csv). Reproduce with `python -m goodput run scenarios/05-sustained-overload.toml`.
