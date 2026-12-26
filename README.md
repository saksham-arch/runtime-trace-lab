# runtime-trace-lab

Dependency-free primitives for validating and analyzing runtime spans. The
first increment reads JSON Lines spans, verifies parent relationships and time
containment, then reports inclusive and exclusive duration for each span.

```json
{"span_id":"request","parent_id":null,"name":"GET /items","start_ns":0,"end_ns":100}
```

```bash
PYTHONPATH=src python3 -m runtime_trace_lab trace.jsonl
PYTHONPATH=src python3 -m runtime_trace_lab trace.jsonl --summary
cat trace.jsonl | PYTHONPATH=src python3 -m runtime_trace_lab - --summary
PYTHONPATH=src python3 -m runtime_trace_lab trace.jsonl --summary --top-operations 5
PYTHONPATH=src python3 -m unittest discover -s tests
```

Exclusive duration subtracts the union of direct-child intervals, so
overlapping children are not double-counted. Timestamps must share one
monotonic clock domain. Each analyzed span includes its zero-based parent depth:
roots are depth 0, their children are depth 1, and so on.
Depth calculation caches parent-chain results, including when JSON Lines list
children before parents, so long nested traces do not repeatedly traverse the
same ancestors.
The JSON Lines loader requires string identifiers and names, a string or null
parent, and integer nanosecond timestamps. It rejects fractional numbers,
booleans, and numeric strings instead of silently converting them.
The Python `Span` constructor applies the same type checks, so callers that
build spans directly cannot bypass the loader's input contract.
Duplicate JSON keys are rejected, since silently taking the last value can
change a span's identity or timing.
Use `-` as the path to read JSON Lines from standard input, including from a
live producer. Input is consumed once; the command reports results after the
stream closes. Line numbers in validation errors refer to the input stream.

Summary mode reports the trace envelope, the union of root-span coverage, and
peak simultaneous spans. `root_coverage_ratio` divides root coverage by the
trace envelope, making gaps between root spans visible; it is `null` for a
zero-duration trace. A gap can reflect missing instrumentation or intentional
idle time, so coverage is not a completeness score. Spans ending exactly when
another starts are not concurrent, and zero-duration spans do not raise the
peak. This metric describes instrumented span overlap, not operating-system
thread or CPU concurrency.

`largest_root_gap_ns` reports the widest interval between root-span coverage
islands after overlapping roots are merged. It is zero when coverage is
continuous; the gap can still represent intentional idle time.
`root_gap_count` reports how many uncovered intervals separate those islands.
Together, the count and largest gap distinguish one long pause from several
short ones without claiming why the gaps occurred. Zero-duration root markers
do not split a coverage gap.

The trace summary also reports maximum nesting depth. Depth describes emitted
parent relationships; it is not a call-stack sample or a measure of complexity.

Summary mode also groups validated span timings by operation name, reporting
counts plus total, median, and nearest-rank p95 inclusive and exclusive
duration. P95 exposes slower observed spans but is coarse for small groups and
does not predict unobserved requests. Totals can identify where the supplied
trace spent time, but they are not a statistical claim about other runs.
Inclusive totals can double-count nested work; exclusive totals subtract
direct-child coverage.
Each operation also reports its share of the total exclusive duration across
all validated spans in the supplied trace. Shares sum to one when any exclusive
duration exists and are `null` for an all-zero-duration trace. This is a
composition of emitted spans, not CPU utilization or a claim about untraced
work; overlapping branches can also accumulate more exclusive duration than
wall-clock time.
`--top-operations` limits the ranked operation list in summary output while
retaining the full trace and span timings. Shares still use all operations,
including those omitted from the displayed list.
