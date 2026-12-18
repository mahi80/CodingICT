"""Intelligence Assurance (Milestone 12): a second line that checks the coding path from outside it.

The coding path makes a decision and checks it in the same request (router gate, safety assertions, verifier rules).
Assurance is separate:

- **Own process and store.** ``worker.run_once`` reads finished encounters through a read-only view
  (``ReadOnlyWorkspace``), never the workspace itself, and writes only to its own append-only, hash-chained log
  (``store.AssuranceStore``). The coding path never writes there. By default that is by code path, with a file any
  edit to which would show. On PostgreSQL, ``pg.py`` puts the log and the controls behind database roles the
  application can only read through, and asks the server to confirm it.
- **Re-verification.** Every auto-coded, finalized encounter is checked again with the deterministic rules
  (``checks.reverify``): code valid on the date of service, supporting text not negated, historical, family or
  uncertain, documentation gaps that should have stopped it, E/M level consistent with the note.
- **Authority.** A hard failure demotes the code family (or, past a limit, the whole workspace) from auto to review
  through ``controls.json``, which the router reads. Only a person restores automation, with a reason.
- **Monitors and report.** Failure rates by rule and family, LLM disagreement, code-mix drift, and a weekly report.
"""
from .controls import Controls, forced_review  # noqa: F401
from .store import AssuranceStore, TamperedError  # noqa: F401
from .worker import ReadOnlyWorkspace, run_once  # noqa: F401
