"""goodput: adaptive concurrency limits, measured.

A small reproduction of Netflix's "Performance Under Load" (2018): a service
that sheds load with a latency-driven concurrency limit, and the experiments
that show why a fixed limit isn't enough.
"""

__version__ = "0.1.0"
