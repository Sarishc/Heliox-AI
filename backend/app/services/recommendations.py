"""Recommendation engine for Heliox-AI cost optimization."""

from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, List, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import logging
from app.core.config import get_settings
from app.models.job import Job
from app.models.team import Team
from app.services.gpu_cost_attribution import IdleWaste, measure_idle_waste, resource_key
from app.schemas.recommendation import (
    Recommendation,
    RecommendationEvidence,
    RecommendationFilters,
    RecommendationResponse,
    RecommendationSeverity,
    RecommendationType,
)

logger = logging.getLogger(__name__)
settings = get_settings()


class RecommendationEngine:
    """
    Rules-based recommendation engine for cost optimization.

    This engine analyzes job execution patterns, GPU usage, and costs
    to generate actionable recommendations for reducing waste and
    optimizing infrastructure spending.
    """

    # Configuration constants
    LONG_RUNNING_JOB_THRESHOLD_HOURS = 24  # Jobs longer than 24 hours
    IDLE_GPU_THRESHOLD_PERCENTAGE = 70  # GPU usage below 70% is considered idle
    OFF_HOURS_START = time(18, 0)  # 6 PM
    OFF_HOURS_END = time(9, 0)  # 9 AM
    HOURLY_GPU_COST_ESTIMATE = 3.50  # Fallback $/GPU-hour when the team has no measured rate
    LONG_RUNNING_REDUCTION = 0.20  # assumed runtime cut from optimising a long job
    OFF_PEAK_DISCOUNT = 0.10  # assumed discount from moving work off-peak
    DAYS_PER_MONTH = 30
    FAILED_JOB_MIN_COUNT = 3  # fewer failures than this is bad luck, not a pattern
    FAILED_JOB_AVOIDABLE = 0.50  # assumed share of failed-run spend that checkpointing/validation would save
    STALE_JOB_THRESHOLD_HOURS = 48  # a job still "running" after this long may be stuck or forgotten

    # All the rules need. A team can have many thousands of jobs, and whole Job objects take far longer to load
    JOB_COLUMNS = (
        Job.job_id,
        Job.team_id,
        Job.model_name,
        Job.provider,
        Job.gpu_type,
        Job.start_time,
        Job.end_time,
        (func.coalesce(Job.gpu_count, 1) * func.coalesce(Job.gpu_share, 1.0)).label("gpus"),
        Team.name.label("team_name"),
    )

    def __init__(self, db: Session):
        """
        Initialize the recommendation engine.

        Args:
            db: Database session
        """
        self.db = db
        self._idle: Optional[IdleWaste] = None
        self._idle_key: Optional[tuple] = None  # (team_id, start, end) the measurement belongs to
        self._rates: Dict[tuple, float] = {}

    # ── HLX-088 helpers ──────────────────────────────────────────────────────

    def _prepare(self, start_date: date, end_date: date, team_id: Optional[UUID]) -> None:
        """Measure once per run: idle waste per GPU group and the team's own $ per allocated GPU-hour."""
        self._idle = measure_idle_waste(self.db, team_id, start_date, end_date)
        self._idle_key = (team_id, start_date, end_date)
        self._rates = {
            (g.provider, g.gpu_type): g.measured_cost_usd / g.allocated_hours
            for g in self._idle.groups
            if g.allocated_hours > 0 and g.measured_cost_usd > 0
        }

    def _rate(self, provider: Optional[str], gpu_type: Optional[str]) -> tuple:
        """($/GPU-hour, "measured" | "default") for a provider and GPU type."""
        key = resource_key(provider, gpu_type)
        if key in self._rates:
            return self._rates[key], "measured"
        return self.HOURLY_GPU_COST_ESTIMATE, "default"

    def _monthly(self, savings: float, days: int) -> float:
        return round(savings / days * self.DAYS_PER_MONTH, 2) if days > 0 else 0.0

    def generate_recommendations(
        self, filters: RecommendationFilters, allow_global: bool = False
    ) -> RecommendationResponse:
        """
        Generate all recommendations based on filters.

        Args:
            filters: Filters for recommendation generation

        Returns:
            RecommendationResponse with recommendations and summary
        """
        logger.info(f"Generating recommendations for date range: " f"{filters.start_date} to {filters.end_date}")

        recommendations: List[Recommendation] = []

        try:
            if settings.MULTI_TENANT and not allow_global and not filters.team_id:
                raise ValueError("team_id is required for recommendations in multi-tenant mode")

            self._prepare(filters.start_date, filters.end_date, filters.team_id)

            # Rule 1: Detect idle GPU spend
            idle_gpu_recs = self._detect_idle_gpu_spend(filters.start_date, filters.end_date, filters.team_id)
            recommendations.extend(idle_gpu_recs)
            logger.info(f"Generated {len(idle_gpu_recs)} idle GPU recommendations")

            # Rule 2: Detect long-running jobs
            long_running_recs = self._detect_long_running_jobs(filters.start_date, filters.end_date, filters.team_id)
            recommendations.extend(long_running_recs)
            logger.info(f"Generated {len(long_running_recs)} long-running job recommendations")

            # Rule 3: Detect off-hours opportunities
            off_hours_recs = self._detect_off_hours_jobs(filters.start_date, filters.end_date, filters.team_id)
            recommendations.extend(off_hours_recs)
            logger.info(f"Generated {len(off_hours_recs)} off-hours recommendations")

            # Rule 4: Detect repeated failed jobs
            failed_recs = self._detect_failed_job_waste(filters.start_date, filters.end_date, filters.team_id)
            recommendations.extend(failed_recs)
            logger.info(f"Generated {len(failed_recs)} failed-job recommendations")

            # Rule 5: Detect jobs that look stuck or forgotten
            stale_recs = self._detect_stale_running_jobs(filters.start_date, filters.end_date, filters.team_id)
            recommendations.extend(stale_recs)
            logger.info(f"Generated {len(stale_recs)} stale-job recommendations")

            # Apply filters
            recommendations = self._apply_filters(recommendations, filters)

            # Calculate summary
            summary = self._calculate_summary(recommendations)
            total_savings = sum(r.estimated_savings_usd for r in recommendations)

            logger.info(
                f"Generated {len(recommendations)} total recommendations "
                f"with ${total_savings:,.2f} potential savings"
            )

            return RecommendationResponse(
                recommendations=recommendations,
                summary=summary,
                date_range={
                    "start_date": str(filters.start_date),
                    "end_date": str(filters.end_date),
                },
                total_estimated_savings_usd=total_savings,
                total_estimated_monthly_savings_usd=round(
                    sum(r.estimated_monthly_savings_usd for r in recommendations), 2
                ),
            )

        except Exception as e:
            logger.error(f"Error generating recommendations: {e}", exc_info=True)
            # Return empty response on error
            return RecommendationResponse(
                recommendations=[],
                summary={"error": str(e)},
                date_range={
                    "start_date": str(filters.start_date),
                    "end_date": str(filters.end_date),
                },
                total_estimated_savings_usd=0.0,
            )

    def _detect_idle_gpu_spend(
        self, start_date: date, end_date: date, team_id: Optional[UUID] = None
    ) -> List[Recommendation]:
        """
        Detect idle GPU spend by comparing usage hours to expected usage.

        If UsageSnapshot shows GPU hours significantly lower than what
        we'd expect from the cost, flag it as potential waste.

        Args:
            start_date: Start date for analysis
            end_date: End date for analysis
            team_id: Optional team filter

        Returns:
            List of idle GPU recommendations
        """
        recommendations = []

        try:
            # Utilization comes from the shared service; groups the agent never measured are skipped
            # (billing data alone says nothing about idleness)
            idle = (
                self._idle
                if self._idle is not None and self._idle_key == (team_id, start_date, end_date)
                else measure_idle_waste(self.db, team_id, start_date, end_date)
            )
            for group in idle.groups:
                utilization = group.utilization
                if utilization is None:
                    continue
                utilization_pct = utilization * 100
                if utilization_pct >= self.IDLE_GPU_THRESHOLD_PERCENTAGE:
                    continue
                waste_pct = 100 - utilization_pct
                severity = self._determine_severity_by_waste(waste_pct)
                provider, gpu_type = group.provider, group.gpu_type
                coverage = group.measured_cost_usd / group.cost_usd if group.cost_usd > 0 else 0.0
                if group.measured_days >= 7 and coverage >= 0.9:
                    confidence, reason = "high", f"{group.measured_days} days measured by the agent, covering all spend"
                elif group.measured_days >= 3:
                    confidence, reason = "medium", (
                        f"{group.measured_days} measured days; {coverage:.0%} of this GPU spend has utilization data"
                    )
                else:
                    confidence, reason = "low", f"only {group.measured_days} day(s) of utilization data"

                recommendations.append(
                    Recommendation(
                        type=RecommendationType.IDLE_GPU,
                        title=f"Idle {gpu_type.upper()} GPUs on {provider.upper()}",
                        description=(
                            f"Detected {waste_pct:.1f}% idle GPU capacity on {provider.upper()} "
                            f"{gpu_type.upper()} instances. You're paying for {group.allocated_hours:.0f} "
                            f"GPU-hours but only using {group.busy_hours:.0f}. "
                            f"Consider scaling down or right-sizing your GPU allocation."
                        ),
                        severity=severity,
                        # Same number as the idle-waste metric: measured spend x idle fraction
                        estimated_savings_usd=round(group.idle_waste_usd, 2),
                        window_days=group.measured_days,
                        estimated_monthly_savings_usd=self._monthly(group.idle_waste_usd, group.measured_days),
                        confidence=confidence,
                        confidence_reason=reason,
                        savings_basis=(
                            f"${group.measured_cost_usd:,.2f} measured spend x {waste_pct:.1f}% idle "
                            f"= ${group.idle_waste_usd:,.2f} over {group.measured_days} measured day(s)"
                        ),
                        action_steps=[
                            f"Find {provider.upper()} {gpu_type.upper()} instances that sit mostly idle "
                            f"(GPU utilization below {self.IDLE_GPU_THRESHOLD_PERCENTAGE}%).",
                            "Stop or scale them down outside the hours jobs actually run, "
                            "or pack work onto fewer GPUs.",
                            "Mark this recommendation applied so Heliox tracks the saving.",
                        ],
                        evidence=RecommendationEvidence(
                            date_range={
                                "start_date": str(start_date),
                                "end_date": str(end_date),
                            },
                            total_cost_usd=group.measured_cost_usd,
                            expected_usage_hours=group.allocated_hours,
                            actual_usage_hours=group.busy_hours,
                            waste_percentage=round(waste_pct, 2),
                            gpu_type=gpu_type,
                            provider=provider,
                        ),
                    )
                )

        except Exception as e:
            logger.error(f"Error detecting idle GPU spend: {e}", exc_info=True)

        return recommendations

    def _detect_long_running_jobs(
        self, start_date: date, end_date: date, team_id: Optional[UUID] = None
    ) -> List[Recommendation]:
        """
        Detect jobs that run for an unusually long time.

        Long-running jobs may indicate inefficient code, lack of optimization,
        or opportunities for right-sizing or better scheduling.

        Args:
            start_date: Start date for analysis
            end_date: End date for analysis
            team_id: Optional team filter

        Returns:
            List of long-running job recommendations
        """
        recommendations = []

        try:
            # Query for completed jobs with runtime calculation
            stmt = (
                select(*self.JOB_COLUMNS)
                .join(Team, Job.team_id == Team.id)
                .where(
                    func.date(Job.start_time) >= start_date,
                    func.date(Job.start_time) <= end_date,
                    Job.end_time.isnot(None),
                    Job.status == "completed",
                )
            )

            if team_id:
                stmt = stmt.where(Job.team_id == team_id)

            results = self.db.execute(stmt).all()

            for job in results:
                team_name = job.team_name
                runtime_delta = job.end_time - job.start_time
                runtime_hours = runtime_delta.total_seconds() / 3600

                # Flag if runtime exceeds threshold
                if runtime_hours > self.LONG_RUNNING_JOB_THRESHOLD_HOURS:
                    # Estimate potential savings from optimization (e.g., 20% reduction)
                    potential_reduction_hours = runtime_hours * job.gpus * self.LONG_RUNNING_REDUCTION
                    rate, rate_source = self._rate(job.provider, job.gpu_type)
                    estimated_savings = potential_reduction_hours * rate
                    window_days = (end_date - start_date).days + 1

                    severity = self._determine_severity_by_runtime(runtime_hours)

                    recommendations.append(
                        Recommendation(
                            type=RecommendationType.LONG_RUNNING_JOB,
                            title=f"Long-running job: {job.model_name} ({team_name})",
                            description=(
                                f"Job {job.job_id} ran for {runtime_hours:.1f} hours, "
                                f"exceeding the {self.LONG_RUNNING_JOB_THRESHOLD_HOURS}h threshold. "
                                f"Consider optimizing the model training code, using distributed "
                                f"training, or right-sizing the GPU instance. A 20% reduction "
                                f"could save approximately ${estimated_savings:.2f}."
                            ),
                            severity=severity,
                            estimated_savings_usd=round(estimated_savings, 2),
                            window_days=window_days,
                            # One run of one job: nothing says it repeats, so no $/month (and not in the total)
                            estimated_monthly_savings_usd=0.0,
                            confidence="medium" if rate_source == "measured" else "low",
                            confidence_reason=(
                                f"priced at your measured ${rate:,.2f}/GPU-hour; the "
                                f"{self.LONG_RUNNING_REDUCTION:.0%} runtime cut is an assumption"
                                if rate_source == "measured"
                                else f"no measured rate for {job.provider} {job.gpu_type}, so the default "
                                f"${rate:,.2f}/GPU-hour is used; the {self.LONG_RUNNING_REDUCTION:.0%} cut is an assumption"
                            ),
                            savings_basis=(
                                f"{runtime_hours:.1f} h x {job.gpus:g} GPU{'' if job.gpus == 1 else 's'} x {self.LONG_RUNNING_REDUCTION:.0%} = "
                                f"{potential_reduction_hours:.1f} GPU-hours x ${rate:,.2f}/h = ${estimated_savings:,.2f} "
                                "for this one run (not scaled to a month)"
                            ),
                            action_steps=[
                                f"Profile job {job.job_id} ({job.model_name}) for data-loading stalls and low GPU use.",
                                "Try mixed precision, a larger batch size, or checkpoint-and-resume on cheaper capacity.",
                                "Mark this recommendation applied so Heliox tracks the saving.",
                            ],
                            evidence=RecommendationEvidence(
                                date_range={
                                    "start_date": str(start_date),
                                    "end_date": str(end_date),
                                },
                                hourly_rate_usd=round(rate, 2),
                                hourly_rate_source=rate_source,
                                job_id=job.job_id,
                                job_runtime_hours=round(runtime_hours, 2),
                                job_start_time=job.start_time,
                                job_end_time=job.end_time,
                                gpu_type=job.gpu_type,
                                provider=job.provider,
                                team_name=team_name,
                                model_name=job.model_name,
                            ),
                        )
                    )

        except Exception as e:
            logger.error(f"Error detecting long-running jobs: {e}", exc_info=True)

        return recommendations

    def _detect_off_hours_jobs(
        self, start_date: date, end_date: date, team_id: Optional[UUID] = None
    ) -> List[Recommendation]:
        """
        Detect jobs running during peak business hours (9am-6pm weekdays).

        These jobs could potentially be scheduled for off-peak hours
        to take advantage of lower costs or reserved capacity.

        Args:
            start_date: Start date for analysis
            end_date: End date for analysis
            team_id: Optional team filter

        Returns:
            List of off-hours scheduling recommendations
        """
        recommendations = []

        try:
            # Query for jobs that started during business hours
            stmt = (
                select(*self.JOB_COLUMNS)
                .join(Team, Job.team_id == Team.id)
                .where(
                    func.date(Job.start_time) >= start_date,
                    func.date(Job.start_time) <= end_date,
                    Job.start_time.isnot(None),
                )
            )

            if team_id:
                stmt = stmt.where(Job.team_id == team_id)

            results = self.db.execute(stmt).all()

            # Group by team to avoid too many individual recommendations
            team_business_hours_jobs: Dict[str, list] = {}

            for job in results:
                team_name = job.team_name
                job_start_time = job.start_time.time()
                job_weekday = job.start_time.weekday()  # 0=Monday, 6=Sunday

                # Check if started during business hours (9am-6pm) on weekdays
                is_weekday = job_weekday < 5  # Monday-Friday
                is_business_hours = self.OFF_HOURS_END <= job_start_time < self.OFF_HOURS_START

                if is_weekday and is_business_hours:
                    if team_name not in team_business_hours_jobs:
                        team_business_hours_jobs[team_name] = []
                    team_business_hours_jobs[team_name].append(job)

            # Create recommendations per team
            for team_name, jobs in team_business_hours_jobs.items():
                if len(jobs) >= 3:  # Only recommend if there are 3+ jobs
                    # Calculate total runtime
                    total_runtime_hours = 0
                    runtime_cost = 0.0
                    rate_sources = set()
                    for job in jobs:
                        if job.end_time:
                            runtime_delta = job.end_time - job.start_time
                            hours = runtime_delta.total_seconds() * job.gpus / 3600
                            rate, source = self._rate(job.provider, job.gpu_type)
                            total_runtime_hours += hours
                            runtime_cost += hours * rate
                            rate_sources.add(source)

                    # Estimate potential savings (conservative 10% from off-peak pricing)
                    estimated_savings = runtime_cost * self.OFF_PEAK_DISCOUNT
                    window_days = (end_date - start_date).days + 1

                    recommendations.append(
                        Recommendation(
                            type=RecommendationType.OFF_HOURS_USAGE,
                            title=f"Consider off-peak scheduling for {team_name}",
                            description=(
                                f"Team '{team_name}' ran {len(jobs)} jobs during business hours "
                                f"(9am-6pm weekdays). Consider scheduling non-urgent training jobs "
                                f"during off-peak hours (evenings/weekends) to potentially access "
                                f"discounted pricing or reserved capacity. This could save approximately "
                                f"${estimated_savings:.2f} through off-peak pricing."
                            ),
                            severity=RecommendationSeverity.LOW,
                            estimated_savings_usd=round(estimated_savings, 2),
                            window_days=window_days,
                            estimated_monthly_savings_usd=self._monthly(estimated_savings, window_days),
                            confidence="low",
                            confidence_reason=(
                                f"assumes a {self.OFF_PEAK_DISCOUNT:.0%} cheaper off-peak price, which only applies "
                                "with spot, preemptible or reserved capacity"
                            ),
                            savings_basis=(
                                f"{total_runtime_hours:.1f} GPU-hours in business hours costing "
                                f"${runtime_cost:,.2f} x {self.OFF_PEAK_DISCOUNT:.0%} = ${estimated_savings:,.2f}"
                            ),
                            action_steps=[
                                "Check whether you have spot, preemptible or reserved capacity that is cheaper off-peak.",
                                "Queue non-urgent training jobs to start after 18:00 or at weekends.",
                                "Mark this recommendation applied so Heliox tracks the saving.",
                            ],
                            evidence=RecommendationEvidence(
                                date_range={
                                    "start_date": str(start_date),
                                    "end_date": str(end_date),
                                },
                                team_name=team_name,
                                hourly_rate_source="measured" if rate_sources == {"measured"} else "default",
                                metadata={
                                    "business_hours_job_count": len(jobs),
                                    "total_runtime_hours": round(total_runtime_hours, 2),
                                },
                            ),
                        )
                    )

        except Exception as e:
            logger.error(f"Error detecting off-hours opportunities: {e}", exc_info=True)

        return recommendations

    def _detect_failed_job_waste(
        self, start_date: date, end_date: date, team_id: Optional[UUID] = None
    ) -> List[Recommendation]:
        """GPU time spent on failed jobs, one recommendation per team with at least 3 failures."""
        recommendations: List[Recommendation] = []
        try:
            stmt = (
                select(*self.JOB_COLUMNS)
                .join(Team, Job.team_id == Team.id)
                .where(
                    func.date(Job.start_time) >= start_date,
                    func.date(Job.start_time) <= end_date,
                    Job.end_time.isnot(None),
                    Job.status == "failed",
                )
            )
            if team_id:
                stmt = stmt.where(Job.team_id == team_id)

            # Group by team id: team names are only unique per owner
            by_team: Dict[object, list] = {}
            for job in self.db.execute(stmt).all():
                by_team.setdefault(job.team_id, []).append(job)

            window_days = (end_date - start_date).days + 1
            for jobs in by_team.values():
                if len(jobs) < self.FAILED_JOB_MIN_COUNT:
                    continue
                team_name = jobs[0].team_name
                total_hours = 0.0
                spend = 0.0
                rate_sources = set()
                for job in jobs:
                    hours = max((job.end_time - job.start_time).total_seconds(), 0) * job.gpus / 3600
                    rate, source = self._rate(job.provider, job.gpu_type)
                    total_hours += hours
                    spend += hours * rate
                    rate_sources.add(source)
                savings = spend * self.FAILED_JOB_AVOIDABLE
                measured = rate_sources == {"measured"}
                recommendations.append(
                    Recommendation(
                        type=RecommendationType.FAILED_JOB_WASTE,
                        title=f"Failed jobs are wasting GPU time for {team_name}",
                        description=(
                            f"Team '{team_name}' had {len(jobs)} failed jobs that used {total_hours:.1f} "
                            f"GPU-hours (about ${spend:,.2f}). Checkpointing, input validation and a quick "
                            f"smoke test before long runs could avoid roughly half of it, "
                            f"about ${savings:,.2f}."
                        ),
                        severity=RecommendationSeverity.MEDIUM if spend >= 500 else RecommendationSeverity.LOW,
                        estimated_savings_usd=round(savings, 2),
                        window_days=window_days,
                        estimated_monthly_savings_usd=self._monthly(savings, window_days),
                        confidence="low",
                        confidence_reason=(
                            f"the {self.FAILED_JOB_AVOIDABLE:.0%} avoidable share is an assumption; "
                            + (
                                "failed runs are priced at your measured rates"
                                if measured
                                else "some or all runs use the default rate"
                            )
                        ),
                        savings_basis=(
                            f"{total_hours:.1f} GPU-hours on failed runs costing "
                            f"${spend:,.2f} x {self.FAILED_JOB_AVOIDABLE:.0%} avoidable = ${savings:,.2f}"
                        ),
                        action_steps=[
                            "Open the failed jobs and group them by error (out-of-memory, bad input, preemption).",
                            "Add checkpoint-and-resume and a short smoke test before long runs.",
                            "Mark this recommendation applied so Heliox tracks the saving.",
                        ],
                        evidence=RecommendationEvidence(
                            date_range={"start_date": str(start_date), "end_date": str(end_date)},
                            team_name=team_name,
                            hourly_rate_source="measured" if measured else "default",
                            metadata={
                                "failed_job_count": len(jobs),
                                "failed_gpu_hours": round(total_hours, 2),
                                "failed_spend_usd": round(spend, 2),
                                "job_ids": [j.job_id for j in jobs[:10]],
                            },
                        ),
                    )
                )
        except Exception as e:
            logger.error(f"Error detecting failed-job waste: {e}", exc_info=True)
        return recommendations

    def _detect_stale_running_jobs(
        self, start_date: date, end_date: date, team_id: Optional[UUID] = None
    ) -> List[Recommendation]:
        """Jobs still marked running more than 48 hours after they started (stuck or forgotten).

        Only jobs that started inside the window are checked, like the other rules.
        """
        recommendations: List[Recommendation] = []
        try:
            # Measure to the end of the window, but never into the future
            window_end = datetime.combine(end_date + timedelta(days=1), time.min)
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            reference = min(window_end, now)

            stmt = (
                select(*self.JOB_COLUMNS)
                .join(Team, Job.team_id == Team.id)
                .where(
                    func.date(Job.start_time) >= start_date,
                    func.date(Job.start_time) <= end_date,
                    Job.end_time.is_(None),
                    Job.status == "running",
                )
            )
            if team_id:
                stmt = stmt.where(Job.team_id == team_id)

            window_days = (end_date - start_date).days + 1
            for job in self.db.execute(stmt).all():
                started = job.start_time
                if started.tzinfo is not None:  # PostgreSQL returns aware datetimes, SQLite naive ones
                    started = started.astimezone(timezone.utc).replace(tzinfo=None)
                runtime_hours = (reference - started).total_seconds() / 3600
                if runtime_hours <= self.STALE_JOB_THRESHOLD_HOURS:
                    continue
                avoidable_hours = runtime_hours - self.STALE_JOB_THRESHOLD_HOURS
                rate, rate_source = self._rate(job.provider, job.gpu_type)
                savings = avoidable_hours * job.gpus * rate
                if runtime_hours >= 168:
                    severity = RecommendationSeverity.HIGH
                elif runtime_hours >= 96:
                    severity = RecommendationSeverity.MEDIUM
                else:
                    severity = RecommendationSeverity.LOW
                recommendations.append(
                    Recommendation(
                        type=RecommendationType.STALE_RUNNING_JOB,
                        title=f"Job still running after {runtime_hours / 24:.1f} days: {job.model_name} ({job.team_name})",
                        description=(
                            f"Job {job.job_id} was marked running for {runtime_hours:.1f} hours as of {reference:%Y-%m-%d %H:%M} UTC. If it is "
                            f"stuck or forgotten, stopping it would avoid about ${savings:,.2f} of GPU time."
                        ),
                        severity=severity,
                        estimated_savings_usd=round(savings, 2),
                        window_days=window_days,
                        estimated_monthly_savings_usd=0.0,
                        confidence="low",
                        confidence_reason=(
                            "Heliox cannot tell a stuck job from a long healthy one, or from a job that "
                            f"finished without reporting; priced at the {rate_source} ${rate:,.2f}/GPU-hour"
                        ),
                        savings_basis=(
                            f"{runtime_hours:.1f} h running - {self.STALE_JOB_THRESHOLD_HOURS} h threshold = "
                            f"{avoidable_hours:.1f} h x {job.gpus:g} GPU{'' if job.gpus == 1 else 's'} x "
                            f"${rate:,.2f}/GPU-hour = ${savings:,.2f} (one-off, not scaled to a month)"
                        ),
                        action_steps=[
                            f"Check whether job {job.job_id} is still making progress (logs, loss curve, GPU use).",
                            "If it is stuck or finished, stop it and report its final status to Heliox.",
                            "Mark this recommendation applied so Heliox tracks the saving.",
                        ],
                        evidence=RecommendationEvidence(
                            date_range={"start_date": str(start_date), "end_date": str(end_date)},
                            hourly_rate_usd=round(rate, 2),
                            hourly_rate_source=rate_source,
                            job_id=job.job_id,
                            job_runtime_hours=round(runtime_hours, 2),
                            job_start_time=job.start_time,
                            gpu_type=job.gpu_type,
                            provider=job.provider,
                            team_name=job.team_name,
                            model_name=job.model_name,
                        ),
                    )
                )
        except Exception as e:
            logger.error(f"Error detecting stale running jobs: {e}", exc_info=True)
        return recommendations

    def _determine_severity_by_waste(self, waste_percentage: float) -> RecommendationSeverity:
        """Determine severity based on waste percentage."""
        if waste_percentage >= 70:
            return RecommendationSeverity.HIGH
        elif waste_percentage >= 50:
            return RecommendationSeverity.MEDIUM
        else:
            return RecommendationSeverity.LOW

    def _determine_severity_by_runtime(self, runtime_hours: float) -> RecommendationSeverity:
        """Determine severity based on job runtime."""
        if runtime_hours >= 72:  # 3+ days
            return RecommendationSeverity.HIGH
        elif runtime_hours >= 48:  # 2+ days
            return RecommendationSeverity.MEDIUM
        else:
            return RecommendationSeverity.LOW

    def _apply_filters(
        self, recommendations: List[Recommendation], filters: RecommendationFilters
    ) -> List[Recommendation]:
        """Apply post-generation filters to recommendations."""
        filtered = recommendations

        # Filter by minimum severity
        if filters.min_severity:
            severity_order = {
                RecommendationSeverity.LOW: 1,
                RecommendationSeverity.MEDIUM: 2,
                RecommendationSeverity.HIGH: 3,
            }
            min_severity_level = severity_order[filters.min_severity]
            filtered = [r for r in filtered if severity_order[r.severity] >= min_severity_level]

        # Filter by types
        if filters.types:
            filtered = [r for r in filtered if r.type in filters.types]

        # Filter by minimum savings
        if filters.min_savings:
            filtered = [r for r in filtered if r.estimated_savings_usd >= filters.min_savings]

        return filtered

    def _calculate_summary(self, recommendations: List[Recommendation]) -> Dict:
        """Calculate summary statistics for recommendations."""
        if not recommendations:
            return {
                "total": 0,
                "by_severity": {},
                "by_type": {},
            }

        by_severity = {}
        by_type = {}

        for rec in recommendations:
            # Count by severity
            severity_key = rec.severity.value
            by_severity[severity_key] = by_severity.get(severity_key, 0) + 1

            # Count by type
            type_key = rec.type.value
            by_type[type_key] = by_type.get(type_key, 0) + 1

        return {
            "total": len(recommendations),
            "by_severity": by_severity,
            "by_type": by_type,
        }
