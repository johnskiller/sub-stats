"""
Statistical analysis for latency measurements.

Provides:
  - compute(): basic latency report (percentiles, throughput)
  - compute_windows(): event window analysis (before/during/after)
  - compare_runs(): baseline vs experiment statistical comparison
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence

import numpy as np
import scipy.stats as scistats

# Dataclasses ############################################################


@dataclasses.dataclass
class WindowLatencyStats:
    window_name: str
    count: int
    min_ns: float
    max_ns: float
    avg_ns: float
    stddev_ns: float
    p50_ns: float
    p90_ns: float
    p95_ns: float
    p99_ns: float
    p999_ns: float
    throughput: float
    loss_rate: float = 0.0
    out_of_order_count: int = 0

    @property
    def min_ms(self) -> float:
        return self.min_ns / 1_000_000

    @property
    def avg_ms(self) -> float:
        return self.avg_ns / 1_000_000

    @property
    def p50_ms(self) -> float:
        return self.p50_ns / 1_000_000

    @property
    def p90_ms(self) -> float:
        return self.p90_ns / 1_000_000

    @property
    def p95_ms(self) -> float:
        return self.p95_ns / 1_000_000

    @property
    def p99_ms(self) -> float:
        return self.p99_ns / 1_000_000

    @property
    def p999_ms(self) -> float:
        return self.p999_ns / 1_000_000

    @property
    def max_ms(self) -> float:
        return self.max_ns / 1_000_000

    @property
    def stddev_ms(self) -> float:
        return self.stddev_ns / 1_000_000


@dataclasses.dataclass
class EventWindowReport:
    event_time_ns: int
    before: WindowLatencyStats
    during: WindowLatencyStats
    after: WindowLatencyStats
    delta_p50_ms: float = 0.0
    delta_p95_ms: float = 0.0
    delta_p99_ms: float = 0.0
    delta_avg_ms: float = 0.0
    delta_stddev_ms: float = 0.0


@dataclasses.dataclass
class StatTest:
    """Result of a single statistical test (scipy-based)."""

    name: str
    statistic: float
    p_value: float
    # H0 description, e.g. "distributions are identical"
    null_hypothesis: str
    # alpha = 0.05; passed = cannot reject H0 (p > alpha)
    passed: bool

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)


@dataclasses.dataclass
class RunComparison:
    """Result of comparing a Baseline run vs an Experiment run.

    Implements the dual-run methodology from PLAN.md: 4 independent pieces
    of evidence decide whether the two runs are statistically
    "indistinguishable" (verification passed) or "significantly different".
    """

    # Source summaries (kept for reporting)
    baseline: WindowLatencyStats
    experiment: WindowLatencyStats

    # Statistical tests (scipy)
    ks: StatTest  # H0: same overall distribution
    mann_whitney: StatTest  # H0: same median (no shift)
    levene: StatTest  # H0: same variance (no jitter change)

    # Effect size
    cohens_d: float  # |d|<0.2 → negligible

    # Bootstrap P95 confidence intervals (ms)
    baseline_p95_ci: tuple[float, float]
    experiment_p95_ci: tuple[float, float]
    p95_ci_overlap: bool

    # Engineering delta (ms)
    delta_p50_ms: float
    delta_p95_ms: float
    delta_p99_ms: float
    delta_avg_ms: float
    delta_stddev_ms: float
    noise_threshold_ms: float

    # 4-evidence verdict
    evidence_passed: int  # 0..4
    evidence_details: list[str]  # human-readable per-evidence lines
    conclusion: str  # "不可区分" | "有轻微差异" | "有显著差异"
    passed: bool  # True = verification passed

    def to_dict(self) -> dict:
        return {
            "baseline": dataclasses.asdict(self.baseline),
            "experiment": dataclasses.asdict(self.experiment),
            "statistical_tests": {
                "ks": self.ks.to_dict(),
                "mann_whitney": self.mann_whitney.to_dict(),
                "levene": self.levene.to_dict(),
                "cohens_d": self.cohens_d,
            },
            "p95_ci": {
                "baseline_ms": list(self.baseline_p95_ci),
                "experiment_ms": list(self.experiment_p95_ci),
                "overlap": self.p95_ci_overlap,
            },
            "delta_ms": {
                "p50": self.delta_p50_ms,
                "p95": self.delta_p95_ms,
                "p99": self.delta_p99_ms,
                "avg": self.delta_avg_ms,
                "stddev": self.delta_stddev_ms,
            },
            "noise_threshold_ms": self.noise_threshold_ms,
            "evidence": {
                "passed": self.evidence_passed,
                "total": 4,
                "details": self.evidence_details,
            },
            "conclusion": self.conclusion,
            "passed": self.passed,
        }


# Core computation #######################################################


def _percentiles(arr: np.ndarray) -> dict[float, float]:
    ps = [50, 90, 95, 99, 99.9]
    values = np.percentile(arr, ps, method="linear")
    return dict(zip(ps, values))


def compute(
    latencies: Sequence[float],
    expected_count: int,
    warmup_count: int = 0,
    seq_nums: Sequence[int] | None = None,
    timestamps_ns: Sequence[float] | None = None,
) -> WindowLatencyStats:
    """
    Compute latency statistics from a list of latency values (ns).
    If warmup_count > 0, the first N values are discarded.
    timestamps_ns: receive_monotonic_ns, used for throughput calculation.
    """
    data = np.array(latencies[warmup_count:], dtype=np.float64)
    if len(data) == 0:
        return WindowLatencyStats(
            window_name="all",
            count=0,
            min_ns=0,
            max_ns=0,
            avg_ns=0,
            stddev_ns=0,
            p50_ns=0,
            p90_ns=0,
            p95_ns=0,
            p99_ns=0,
            p999_ns=0,
            throughput=0,
        )

    n = len(data)
    p = _percentiles(data)

    # Throughput based on timestamps, not latencies
    if timestamps_ns is not None and len(timestamps_ns) > warmup_count + 1:
        ts = np.array(timestamps_ns[warmup_count:], dtype=np.float64)
        duration_s = (ts[-1] - ts[0]) / 1e9
        throughput = n / duration_s if duration_s > 0 else 0.0
    else:
        throughput = 0.0

    # Loss & out-of-order
    loss_rate = 0.0
    ooo = 0
    if seq_nums is not None and len(seq_nums) > 1:
        s = np.array(seq_nums[warmup_count:], dtype=np.int64)
        diffs = np.diff(s)
        expected_count_after_warmup = expected_count - warmup_count
        if expected_count_after_warmup > 0:
            loss_rate = 1.0 - (n / expected_count_after_warmup)
        ooo = int(np.sum(diffs < 0))

    return WindowLatencyStats(
        window_name="all",
        count=n,
        min_ns=float(np.min(data)),
        max_ns=float(np.max(data)),
        avg_ns=float(np.mean(data)),
        stddev_ns=float(np.std(data, ddof=1)),
        p50_ns=float(p[50]),
        p90_ns=float(p[90]),
        p95_ns=float(p[95]),
        p99_ns=float(p[99]),
        p999_ns=float(p[99.9]) if 99.9 in p else float(np.max(data)),
        throughput=throughput,
        loss_rate=loss_rate,
        out_of_order_count=ooo,
    )


def compute_windows(
    timestamps_ns: Sequence[float],
    latencies: Sequence[float],
    event_time_ns: float,
    before_duration_s: float = 30.0,
    during_duration_s: float = 30.0,
    after_duration_s: float = 30.0,
    uncertainty_buffer_ms: float = 100.0,
    warmup_count: int = 0,
) -> EventWindowReport:
    """
    Split records into before/during/after windows based on timestamps.
    timestamps_ns: receive_monotonic_ns values for each record.
    latencies: corresponding latency_ns values.
    """
    times = np.array(timestamps_ns, dtype=np.float64)
    lats = np.array(latencies, dtype=np.float64)
    buf_ns = uncertainty_buffer_ms * 1_000_000
    t_event = float(event_time_ns)

    before_start = t_event - before_duration_s * 1e9
    during_end = t_event + during_duration_s * 1e9
    after_end = during_end + after_duration_s * 1e9

    before_mask = (times >= before_start) & (times < t_event - buf_ns)
    during_mask = (times >= t_event + buf_ns) & (times < during_end - buf_ns)
    after_mask = (times >= during_end + buf_ns) & (times < after_end)

    def _stats(name: str, mask: np.ndarray) -> WindowLatencyStats:
        subset = lats[mask]
        if len(subset) == 0:
            return WindowLatencyStats(
                window_name=name,
                count=0,
                min_ns=0,
                max_ns=0,
                avg_ns=0,
                stddev_ns=0,
                p50_ns=0,
                p90_ns=0,
                p95_ns=0,
                p99_ns=0,
                p999_ns=0,
                throughput=0,
            )
        s = subset  # alias
        dur = (s[-1] - s[0]) / 1e9 if len(s) > 1 else 1.0
        p = _percentiles(s)
        return WindowLatencyStats(
            window_name=name,
            count=len(s),
            min_ns=float(np.min(s)),
            max_ns=float(np.max(s)),
            avg_ns=float(np.mean(s)),
            stddev_ns=float(np.std(s, ddof=1)),
            p50_ns=float(p[50]),
            p90_ns=float(p[90]),
            p95_ns=float(p[95]),
            p99_ns=float(p[99]),
            p999_ns=float(p[99.9]) if 99.9 in p else float(np.max(s)),
            throughput=len(s) / dur if dur > 0 else 0,
        )

    before = _stats("before", before_mask)
    during = _stats("during", during_mask)
    after = _stats("after", after_mask)

    return EventWindowReport(
        event_time_ns=int(t_event),
        before=before,
        during=during,
        after=after,
        delta_p50_ms=during.p50_ms - before.p50_ms,
        delta_p95_ms=during.p95_ms - before.p95_ms,
        delta_p99_ms=during.p99_ms - before.p99_ms,
        delta_avg_ms=during.avg_ms - before.avg_ms,
        delta_stddev_ms=during.stddev_ms - before.stddev_ms,
    )


def compare_runs(
    baseline: WindowLatencyStats,
    experiment: WindowLatencyStats,
    noise_threshold_ms: float = 0.0,
    baseline_latencies_ns: Sequence[float] | None = None,
    experiment_latencies_ns: Sequence[float] | None = None,
    n_bootstrap: int = 1000,
    alpha: float = 0.05,
    rng_seed: int = 0xC0FFEE,
) -> RunComparison:
    """Compare two independent runs (baseline vs experiment).

    Implements the dual-run methodology from PLAN.md. When raw latency
    arrays are supplied this runs the full battery of scipy tests:

      - Kolmogorov-Smirnov (overall distribution)
      - Mann-Whitney U (median shift)
      - Levene (variance / jitter change)
      - Cohen's d (effect size)
      - Bootstrap P95 confidence intervals

    A 4-evidence verdict decides the conclusion:
      - all 4 pass → "不可区分" (verification passed)
      - >=2 pass   → "有轻微差异，工程可接受" (conditionally passed)
      - <2 pass    → "有显著差异" (failed)

    Without raw arrays the scipy tests and bootstrap CI degrade
    gracefully (returned as "data insufficient") and the verdict falls
    back to the summary-only ΔP95 vs noise-threshold check.
    """
    delta_p50_ms = experiment.p50_ms - baseline.p50_ms
    delta_p95_ms = experiment.p95_ms - baseline.p95_ms
    delta_p99_ms = experiment.p99_ms - baseline.p99_ms
    delta_avg_ms = experiment.avg_ms - baseline.avg_ms
    delta_stddev_ms = experiment.stddev_ms - baseline.stddev_ms

    # ---- Noise threshold ---------------------------------------------------
    if noise_threshold_ms <= 0:
        # Auto: max(2x baseline stddev, 0.5ms). Matches the PLAN.md ε formula
        # (natural variation, business tolerance, 1ms floor) in simplified form.
        noise_threshold_ms = max(2.0 * baseline.stddev_ms, 0.5)

    # ---- Statistical tests -------------------------------------------------
    have_raw = (
        baseline_latencies_ns is not None
        and experiment_latencies_ns is not None
        and len(baseline_latencies_ns) >= 2
        and len(experiment_latencies_ns) >= 2
    )

    if have_raw:
        b_ns = np.asarray(baseline_latencies_ns, dtype=np.float64)
        e_ns = np.asarray(experiment_latencies_ns, dtype=np.float64)
    else:
        b_ns = e_ns = np.empty(0)

    ks_test = _run_ks(b_ns, e_ns)
    mw_test = _run_mann_whitney(b_ns, e_ns)
    levene_test = _run_levene(b_ns, e_ns)
    cohens_d = _cohens_d(b_ns, e_ns)

    # ---- Bootstrap P95 CI --------------------------------------------------
    if have_raw:
        rng = np.random.default_rng(rng_seed)
        b_ci = _bootstrap_p95_ci(b_ns, n_bootstrap, rng)
        e_ci = _bootstrap_p95_ci(e_ns, n_bootstrap, rng)
        p95_overlap = b_ci[0] <= e_ci[1] and e_ci[0] <= b_ci[1]
    else:
        b_ci = (baseline.p95_ms, baseline.p95_ms)
        e_ci = (experiment.p95_ms, experiment.p95_ms)
        p95_overlap = False  # unknown — cannot claim overlap from a point est

    # ---- 4-evidence verdict ------------------------------------------------
    evidence: list[str] = []
    n_pass = 0

    # Evidence 1: KS — overall distribution indistinguishable
    if not have_raw:
        evidence.append("KS: n/a（缺少原始样本，无法做统计检验）")
    elif ks_test.passed:
        n_pass += 1
        evidence.append(f"KS: p={ks_test.p_value:.3f} > {alpha} → 分布无显著差异 ✓")
    else:
        evidence.append(f"KS: p={ks_test.p_value:.3f} ≤ {alpha} → 分布有显著差异 ✗")

    # Evidence 2: Mann-Whitney — no median shift
    if not have_raw:
        evidence.append("Mann-Whitney: n/a（缺少原始样本）")
    elif mw_test.passed:
        n_pass += 1
        evidence.append(f"Mann-Whitney: p={mw_test.p_value:.3f} → 中位数无偏移 ✓")
    else:
        evidence.append(f"Mann-Whitney: p={mw_test.p_value:.3f} → 中位数有偏移 ✗")

    # Evidence 3: Levene — no jitter change
    if not have_raw:
        evidence.append("Levene: n/a（缺少原始样本）")
    elif levene_test.passed:
        n_pass += 1
        evidence.append(f"Levene: p={levene_test.p_value:.3f} → 方差无变化 ✓")
    else:
        evidence.append(f"Levene: p={levene_test.p_value:.3f} → 方差有变化 ✗")

    # Evidence 4: engineering — ΔP95 within noise threshold AND CIs overlap
    within_threshold = abs(delta_p95_ms) < noise_threshold_ms
    if within_threshold and p95_overlap:
        n_pass += 1
        evidence.append(f"工程: ΔP95={delta_p95_ms:+.3f}ms < {noise_threshold_ms:.3f}ms, CI重叠 ✓")
    else:
        overlap_str = "重叠" if p95_overlap else "不重叠"
        evidence.append(
            f"工程: ΔP95={delta_p95_ms:+.3f}ms vs 阈值{noise_threshold_ms:.3f}ms, CI{overlap_str} ✗"
        )

    # ---- Conclusion --------------------------------------------------------
    if not have_raw:
        # Summary-only fallback: trust the engineering evidence alone.
        if within_threshold:
            conclusion = "不可区分 — 验证通过（仅依据摘要，未做统计检验）"
            passed = True
        elif abs(delta_p95_ms) < noise_threshold_ms * 3:
            conclusion = "有轻微差异，工程可接受（仅依据摘要）"
            passed = True
        else:
            conclusion = "有显著差异 — 未通过（仅依据摘要）"
            passed = False
    elif n_pass == 4:
        conclusion = "不可区分 — 验证通过"
        passed = True
    elif n_pass >= 2:
        conclusion = "有轻微差异，工程可接受（有条件通过）"
        passed = True
    else:
        conclusion = "有显著差异 — 未通过"
        passed = False

    return RunComparison(
        baseline=baseline,
        experiment=experiment,
        ks=ks_test,
        mann_whitney=mw_test,
        levene=levene_test,
        cohens_d=cohens_d,
        baseline_p95_ci=b_ci,
        experiment_p95_ci=e_ci,
        p95_ci_overlap=p95_overlap,
        delta_p50_ms=delta_p50_ms,
        delta_p95_ms=delta_p95_ms,
        delta_p99_ms=delta_p99_ms,
        delta_avg_ms=delta_avg_ms,
        delta_stddev_ms=delta_stddev_ms,
        noise_threshold_ms=noise_threshold_ms,
        evidence_passed=n_pass,
        evidence_details=evidence,
        conclusion=conclusion,
        passed=passed,
    )


# ── compare_runs helpers (scipy-backed) ─────────────────────────────────


def _run_ks(baseline_ns: np.ndarray, experiment_ns: np.ndarray) -> StatTest:
    """Kolmogorov-Smirnov two-sample test. H0: same distribution."""
    if len(baseline_ns) < 2 or len(experiment_ns) < 2:
        return StatTest("ks", float("nan"), float("nan"), "distributions identical", passed=False)
    res = scistats.ks_2samp(baseline_ns, experiment_ns)
    return StatTest(
        "ks",
        float(res.statistic),
        float(res.pvalue),
        "distributions identical",
        passed=bool(res.pvalue > 0.05),
    )


def _run_mann_whitney(baseline_ns: np.ndarray, experiment_ns: np.ndarray) -> StatTest:
    """Mann-Whitney U test. H0: same median (no location shift)."""
    if len(baseline_ns) < 2 or len(experiment_ns) < 2:
        return StatTest("mann_whitney", float("nan"), float("nan"), "same median", passed=False)
    res = scistats.mannwhitneyu(baseline_ns, experiment_ns, alternative="two-sided")
    return StatTest(
        "mann_whitney",
        float(res.statistic),
        float(res.pvalue),
        "same median",
        passed=bool(res.pvalue > 0.05),
    )


def _run_levene(baseline_ns: np.ndarray, experiment_ns: np.ndarray) -> StatTest:
    """Levene test. H0: equal variances (no jitter change)."""
    if len(baseline_ns) < 2 or len(experiment_ns) < 2:
        return StatTest("levene", float("nan"), float("nan"), "equal variances", passed=False)
    res = scistats.levene(baseline_ns, experiment_ns)
    return StatTest(
        "levene",
        float(res.statistic),
        float(res.pvalue),
        "equal variances",
        passed=bool(res.pvalue > 0.05),
    )


def _cohens_d(baseline_ns: np.ndarray, experiment_ns: np.ndarray) -> float:
    """Cohen's d effect size (pooled-stddev). NaN if data insufficient."""
    if len(baseline_ns) < 2 or len(experiment_ns) < 2:
        return float("nan")
    n1, n2 = len(baseline_ns), len(experiment_ns)
    m1, m2 = float(np.mean(baseline_ns)), float(np.mean(experiment_ns))
    v1, v2 = float(np.var(baseline_ns, ddof=1)), float(np.var(experiment_ns, ddof=1))
    pooled = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / (n1 + n2 - 2))
    if pooled == 0:
        return 0.0
    return (m2 - m1) / pooled


def _bootstrap_p95_ci(
    samples_ns: np.ndarray, n_bootstrap: int, rng: np.random.Generator
) -> tuple[float, float]:
    """Bootstrap 95% CI for the P95 latency, returned in ms."""
    n = len(samples_ns)
    if n < 2:
        p95 = float(np.percentile(samples_ns, 95)) / 1e6 if n == 1 else 0.0
        return (p95, p95)
    p95s = np.empty(n_bootstrap, dtype=np.float64)
    for i in range(n_bootstrap):
        resample = rng.choice(samples_ns, size=n, replace=True)
        p95s[i] = np.percentile(resample, 95)
    lower = float(np.percentile(p95s, 2.5)) / 1e6
    upper = float(np.percentile(p95s, 97.5)) / 1e6
    return (lower, upper)
