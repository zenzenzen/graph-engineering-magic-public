# Compiler benchmark

`run.py` compares four retrieval paths over the same disposable billing fixture:

- B0: direct bounded file scan
- B1: installed ICM `check` and `route`
- B3: GEM lexical/direct compilation
- G1: GEM graph compilation

Run from repository root:

```sh
PYTHONPATH=src:.. python3 benchmarks/run.py --repetitions 5
```

The runner recreates its fixture in a temporary directory, records per-run wall time,
estimated input tokens (`ceil(UTF-8 bytes / 4)`), exact required/forbidden-node grading,
and writes `benchmarks/results.json` plus `benchmarks/REPORT.md`. B1 uses explicit ICM
routes over the same source bytes and reads exactly `read_order`; setup cost is separate.
If ICM is unavailable, B1 is labeled unavailable while other variants still run. No
project or client data is read.
