# Overload: offered load ramps to 3x capacity

Traffic climbs steadily from half of capacity to three times capacity (think: a
popular release drops, or a retry storm from an upstream). Does the service
keep serving what it can, or does it fall over?

- **Capacity:** 4 DB connections × 40 ms ≈ 100 req/s at the start
- **Offered load:** 50 req/s @ 0s → 300 req/s @ 40s → 300 req/s @ 45s
- **Client deadline:** 1000 ms
- **Scored window:** t = 10–45 s

![Goodput per strategy](goodput.svg)

| strategy | efficiency | goodput | p50 | p99 | shed | timed out | wasted work |
|---|--:|--:|--:|--:|--:|--:|--:|
| `none` | 12.5% | 12.5/s | 502 ms | 990 ms | 0.0% | 94.3% | 2,995 |
| `fixed-high` | 14.4% | 14.4/s | 433 ms | 991 ms | 52.4% | 41.0% | 2,929 |
| `fixed-low` | 99.2% | 99.2/s | 58 ms | 81 ms | 54.8% | 0.0% | 0 |
| `aimd` | 99.9% | 99.9/s | 443 ms | 892 ms | 54.5% | 0.0% | 2 |
| `vegas` | 99.1% | 99.1/s | 91 ms | 212 ms | 54.9% | 0.0% | 0 |
| `gradient` | 99.2% | 99.2/s | 127 ms | 241 ms | 54.8% | 0.0% | 0 |

**efficiency**: goodput ÷ best possible (min of offered load and capacity, second by second). **shed**: rejected immediately with 503. **timed out**: the client gave up waiting. **wasted work**: requests the server finished after the client had already given up. Capacity is the nominal connections × 1000 / service_ms, so a policy that loses nothing can measure a little over 100%.

![Concurrency limit over time](limits.svg)

![p99 latency](latency.svg)

Strategies:

- `aimd`: loss-based AIMD; backs off only when requests exceed 500 ms
- `fixed-high`: fixed limit of 200, a common thread-pool default (Tomcat's maxThreads)
- `fixed-low`: fixed limit of 6, hand-tuned for the starting capacity
- `gradient`: delay-based, Gradient2 style (short vs long-term RTT)
- `none`: no admission control; every request queues
- `vegas`: delay-based, TCP Vegas style (minimum-RTT queue estimate)

Per-second data for every strategy: [`seconds.csv`](seconds.csv). Reproduce with `python -m goodput run scenarios/01-overload-ramp.toml`.
