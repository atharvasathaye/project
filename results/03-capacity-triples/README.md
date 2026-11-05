# Capacity triples mid-run (scale-up)

The service starts overloaded at 2x capacity. At t=15s the database's
connection pool grows from 4 to 12 (new hardware, a scale-up, a faster query
plan), so capacity triples and the same traffic is now only ~67% of it. A
limit tuned for the old capacity is now too low. Who notices?

- **Capacity:** 4 DB connections × 40 ms ≈ 100 req/s at the start
- **Offered load:** constant 200 req/s
- **Client deadline:** 1000 ms
- **Scored window:** t = 15–45 s
- **t = 15 s:** connection pool grows 4 -> 12 → capacity ≈ 300 req/s

![Goodput per strategy](goodput.svg)

| strategy | efficiency | goodput | p50 | p99 | shed | timed out | wasted work |
|---|--:|--:|--:|--:|--:|--:|--:|
| `none` | 59.0% | 117.9/s | 43 ms | 943 ms | 0.0% | 41.0% | 3,987 |
| `fixed-high` | 99.9% | 199.9/s | 42 ms | 586 ms | 0.1% | 0.0% | 174 |
| `fixed-low` | 67.0% | 134.0/s | 42 ms | 50 ms | 33.0% | 0.0% | 0 |
| `aimd` | 99.9% | 199.8/s | 42 ms | 61 ms | 0.1% | 0.0% | 0 |
| `vegas` | 99.9% | 199.8/s | 41 ms | 49 ms | 0.1% | 0.0% | 0 |
| `gradient` | 99.9% | 199.9/s | 41 ms | 52 ms | 0.1% | 0.0% | 0 |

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

Per-second data for every strategy: [`seconds.csv`](seconds.csv). Reproduce with `python -m goodput run scenarios/03-capacity-triples.toml`.
