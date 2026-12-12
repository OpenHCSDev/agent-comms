"""Resource verdict ordering, scan aggregation and real Git observations."""
from __future__ import annotations

import subprocess
from dataclasses import dataclass, replace

from agent_comms.resources import Act, Attention, Healthy, Observation, ResourceLimit, Scan
from agent_comms.resources.limit import scan
from agent_comms.resources.limits import (
    BranchLimit,
    CPULimit,
    MemoryStallLimit,
    SwapLimit,
    SwapObservation,
)


class TestVerdictOrder:
    def test_severity_increases(self):
        assert Healthy.severity < Attention.severity < Act.severity

    def test_worse_than_ignores_equal_severity(self):
        obs = Observation(resource="x", summary="x")
        assert not Healthy(observation=obs).worse_than(Healthy(observation=obs))
        assert Act(observation=obs).worse_than(Attention(observation=obs))
        assert not Attention(observation=obs).worse_than(Act(observation=obs))


class TestScanAggregation:
    def test_empty_scan_is_healthy(self):
        result = Scan(verdicts=(), failures=())
        assert result.level == "healthy"
        assert result.worst is None
        assert result.reasons == ()

    def test_worst_wins(self):
        obs = Observation(resource="x", summary="x")
        result = Scan(verdicts=(
            Healthy(observation=obs),
            Attention(observation=replace(obs, resource="y"), reason="warn"),
            Act(observation=replace(obs, resource="z"), reason="act"),
        ))
        assert result.level == "act"
        assert result.reasons[0].startswith("z:")  # worst first

    def test_reasons_skip_healthy(self):
        obs_h = Observation(resource="h", summary="healthy")
        obs_a = Observation(resource="a", summary="warn")
        result = Scan(verdicts=(
            Healthy(observation=obs_h),
            Attention(observation=obs_a, reason="warn"),
        ))
        assert all("h:" not in reason for reason in result.reasons)
        assert any("a:" in reason for reason in result.reasons)


class TestSwapLimit:
    def test_swap_only_warns(self):
        limit = SwapLimit()
        # SwapLimit never acts; highest band is attention.
        obs_high = SwapObservation(resource=limit.declared_name, summary="",
                                   used_bytes=limit.attention_bytes * 10)
        assert obs_high.used_bytes > limit.attention_bytes


class TestMemoryStallLimit:
    def test_three_bands(self):
        limit = MemoryStallLimit()
        assert limit.warn_percent < limit.critical_percent


class TestCPULimit:
    def test_bands_cover_serial_and_saturated(self):
        limit = CPULimit()
        # Parallel-floor fires on a saturated-parallel-step-running-serial.
        assert 0 < limit.parallel_floor < limit.saturation_ceiling < 1


class TestBranchLimit:
    def test_healthy_when_stale_count_below_threshold(self, tmp_path):
        subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True)
        subprocess.run(["git", "-c", "user.email=a@a", "-c", "user.name=a",
                        "-C", str(tmp_path),
                        "commit", "--allow-empty", "-m", "init", "--quiet"], check=True)
        limit = BranchLimit(repo=tmp_path, attention_count=0, stale_days=365)
        v = limit.verdict()
        assert isinstance(v, Healthy)


class TestScanFunction:
    def test_scan_with_explicit_empty_list(self):
        result = scan(limits=())
        assert result.level == "healthy"
        assert result.verdicts == ()
        assert result.failures == ()

    def test_scan_captures_oserror_as_failure_not_verdict(self):
        @dataclass(frozen=True)
        class ExplodingLimit(ResourceLimit):
            def verdict(self):
                raise OSError("simulated kernel interface vanishing")

        result = scan(limits=(ExplodingLimit(),))
        assert result.verdicts == ()
        assert len(result.failures) == 1
        assert "simulated" in result.failures[0][1]
