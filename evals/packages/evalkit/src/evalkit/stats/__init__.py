"""Statistics for eval reporting.

Rules this module enforces across the platform:

* Pass rates are binomial proportions → Wilson score interval (well behaved
  at p≈0, p≈1 and small n, unlike the normal approximation).
* Continuous metrics → percentile bootstrap with a fixed seed.
* Comparing two agent versions on the *same* cases → paired tests
  (exact McNemar for pass/fail, paired bootstrap for continuous), because
  case difficulty dominates variance and unpaired tests waste that signal.
"""

from evalkit.stats.intervals import bootstrap_ci, wilson_interval
from evalkit.stats.paired import McNemarResult, PairedDelta, mcnemar_exact, paired_bootstrap_delta
from evalkit.stats.summary import summarize_grades

__all__ = [
    "McNemarResult",
    "PairedDelta",
    "bootstrap_ci",
    "mcnemar_exact",
    "paired_bootstrap_delta",
    "summarize_grades",
    "wilson_interval",
]
