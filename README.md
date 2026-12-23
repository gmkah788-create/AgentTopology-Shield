# Sprint 87 — Behavioral Adequacy Lab

A small, deterministic Python experiment demonstrating the difference between a test suite passing against a reference implementation and the same suite detecting behavioral faults.

## Run

```bash
python -m unittest -v
python adequacy_lab.py
```

## Experiment

- 6 hand-authored synthetic policy cases
- 5 hand-authored behavioral mutants
- 4 test-suite selections
- 8 automated unit tests

The full synthetic suite kills all 5 mutants. The smoke and ordinary suites both pass against the reference implementation but kill only 2/5 mutants (40% kill-completeness against this full-suite oracle). The boundary suite kills 4/5 (80%).

## Important limitations

This is a teaching/research harness, not a production test-generation engine. The cases and mutants are manually authored, the full suite is treated as the oracle, equivalent mutants have not been independently adjudicated, and no external repository or independent benchmark has been tested. The broad idea overlaps established mutation testing and recent requirement-to-test adequacy research. No novelty or patentability claim is made.
