# Refactor Workflow

1. **Start Run**: `python3 -m aea start "<refactor goal>" --size standard`
2. **Explore**: Map all call sites, public APIs, and existing test coverage into `explore.md`.
3. **Spec & Design**: Document behavior-preservation invariants (`AC-*`) and incremental refactor steps in `spec.md` / `design.md`.
4. **Implement**: Refactor in small, behavior-preserving steps without altering unrelated code.
5. **Verify & Review**: Ensure all existing and new tests pass, then run independent `aea-reviewer` check.
6. **Deliver**: Commit on the run branch and generate `report.md`.
