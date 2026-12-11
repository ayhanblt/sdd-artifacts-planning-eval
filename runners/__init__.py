"""Custom Regime B (context-reset) and R3_HYBRID runners built on agent-eval-core."""

from runners.hybrid_handoff import HybridHandoffRunner
from runners.multi_phase import MultiPhaseRunner, run_regime_a_with_sdd_archive

__all__ = ["HybridHandoffRunner", "MultiPhaseRunner", "run_regime_a_with_sdd_archive"]
