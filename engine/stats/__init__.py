"""Deterministic statistical computations over aggregated engine results."""
from .anomaly import compute_anomaly_stats
from .contribution import compute_contribution_stats
from .correlation import compute_correlation_stats, compute_pearson_from_sums
from .distribution import compute_distribution_stats
from .segment_compare import compute_segment_compare_stats
from .trend import compute_trend_stats

__all__ = [
    "compute_anomaly_stats",
    "compute_contribution_stats",
    "compute_correlation_stats",
    "compute_distribution_stats",
    "compute_pearson_from_sums",
    "compute_segment_compare_stats",
    "compute_trend_stats",
]
