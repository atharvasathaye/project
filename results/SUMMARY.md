# Results

Efficiency = goodput ÷ best possible over each scenario's scored window (shown capped at 100%; the per-scenario tables have the raw figures). p99 is the latency of successful requests. Click a scenario for its charts.

| strategy | [overload ramp](01-overload-ramp/README.md) | [slow dependency](02-slow-dependency/README.md) | [capacity triples](03-capacity-triples/README.md) | [sustained overload](05-sustained-overload/README.md) |
|---|--:|--:|--:|--:|
| `none` | 13% · p99 990 ms | 3% · p99 995 ms | 59% · p99 943 ms | – |
| `fixed-high` | 14% · p99 991 ms | 55% · p99 983 ms | 100% · p99 586 ms | – |
| `fixed-low` | 99% · p99 81 ms | 100% · p99 222 ms | 67% · p99 50 ms | 99% · p99 81 ms |
| `aimd` | 100% · p99 892 ms | 100% · p99 633 ms | 100% · p99 61 ms | 99% · p99 878 ms |
| `vegas` | 99% · p99 212 ms | 100% · p99 588 ms | 100% · p99 49 ms | 99% · p99 219 ms |
| `gradient` | 99% · p99 241 ms | 100% · p99 595 ms | 100% · p99 52 ms | 100% · p99 739 ms |

### [Overload with mixed priorities: shed bulk first](04-priority-shedding/README.md)

| strategy | critical answered | bulk answered | p99 |
|---|--:|--:|--:|
| `gradient` | 49.0% | 50.7% | 716 ms |
| `gradient+priority` | 98.3% | 2.6% | 572 ms |
| `vegas` | 50.4% | 49.0% | 218 ms |
| `vegas+priority` | 95.4% | 5.1% | 175 ms |
