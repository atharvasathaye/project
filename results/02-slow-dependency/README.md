# A dependency gets 3x slower for 15 seconds

Load stays at a comfortable 80% of capacity, but at t=12s the database slows
from 40 ms to 120 ms per query (a bad deploy, a noisy neighbour, a cold cache).
Capacity drops to about a third, then returns at t=27s. Who rides it out, and
who is still broken after the database recovers?

- **Capacity:** 4 DB connections × 40 ms ≈ 100 req/s at the start
- **Offered load:** constant 80 req/s
- **Client deadline:** 1000 ms
- **Scored window:** t = 12–45 s
- **t = 12 s:** database slows down 3x → capacity ≈ 33 req/s
- **t = 27 s:** database recovers → capacity ≈ 100 req/s

![Goodput per strategy](goodput.svg)

| strategy | efficiency | goodput | p50 | p99 | shed | timed out | wasted work |
|---|--:|--:|--:|--:|--:|--:|--:|
| `none` | 2.8% | 1.6/s | 476 ms | 995 ms | 0.0% | 98.0% | 2,205 |
| `fixed-high` | 55.0% | 32.3/s | 47 ms | 983 ms | 19.2% | 40.4% | 1,067 |
| `fixed-low` | 100.1% | 58.8/s | 44 ms | 222 ms | 26.5% | 0.0% | 0 |
| `aimd` | 100.6% | 59.1/s | 45 ms | 633 ms | 26.1% | 0.0% | 1 |
| `vegas` | 100.1% | 58.8/s | 44 ms | 588 ms | 26.4% | 0.0% | 1 |
| `gradient` | 100.1% | 58.8/s | 44 ms | 595 ms | 26.4% | 0.0% | 0 |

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

Per-second data for every strategy: [`seconds.csv`](seconds.csv). Reproduce with `python -m goodput run scenarios/02-slow-dependency.toml`.
