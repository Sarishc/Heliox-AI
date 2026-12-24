"""Sample data for a team that has none of its own yet (HLX-076).

One fictional ML team's last 30 days: GPU spend on AWS and GCP, training and inference jobs, idle
GPUs and one spend spike, so that savings, anomalies and forecasts have something to show.

Sample and real data never share a team:
- loading is refused once the team has any real row;
- everything that stores real rows calls `clear_sample_data` first, in the same transaction.
Both lock the team row (FOR UPDATE against FOR KEY SHARE), so they cannot pass each other.

Sample figures stay inside the signed-in app, under its "Sample data" badge: alerts, budget events,
caches, report files and share links all ask `has_sample_data` and leave them out.
"""

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.inference import InferenceSpan
from app.models.job import Job
from app.models.recommendation_action import RecommendationAction
from app.models.team import Team

SAMPLE_DAYS = 30
SPIKE_DAYS_AGO = 4
SPIKE_FACTOR = 2.4


class SampleDataRefused(Exception):
    """The team cannot load sample data; the message says why."""


@dataclass(frozen=True)
class _Cluster:
    provider: str
    gpu_type: str
    environment: str
    project: str
    gpus: int  # powered on all day
    usd_per_gpu_hour: float
    utilization: float
    weekend_utilization: float


TRAINING = _Cluster("aws", "h100", "prod", "support-llm", 8, 4.10, 0.86, 0.80)
RANKING = _Cluster("aws", "a100", "prod", "ranking", 8, 3.40, 0.78, 0.74)
RESEARCH = _Cluster("gcp", "a100", "dev", "vision-research", 4, 3.67, 0.24, 0.05)  # the idle one
SEARCH = _Cluster("gcp", "l4", "prod", "search", 6, 0.71, 0.75, 0.72)
CLUSTERS = (TRAINING, RANKING, RESEARCH, SEARCH)


def has_sample_data(db: Session, team_id: UUID) -> bool:
    return db.execute(select(Team.sample_data_loaded_at).where(Team.id == team_id)).scalar() is not None


def clear_sample_data(db: Session, team_id: UUID) -> bool:
    """Remove the team's sample data, if any, in the caller's transaction. Call before storing real rows."""
    loaded_at = db.execute(
        select(Team.sample_data_loaded_at).where(Team.id == team_id).with_for_update(read=True, key_share=True)
    ).scalar()
    if loaded_at is None:
        return False
    cleared = db.execute(
        update(Team)
        .where(Team.id == team_id, Team.sample_data_loaded_at.isnot(None))
        .values(sample_data_loaded_at=None)
        .execution_options(synchronize_session=False)
    )
    if not cleared.rowcount:  # another writer cleared it while this one waited for the row
        return False
    tagged: tuple[Any, ...] = (CostSnapshot, UsageSnapshot, Job)
    for model in tagged:
        db.execute(
            delete(model)
            .where(model.team_id == team_id, model.is_sample.is_(True))
            .execution_options(synchronize_session=False)
        )
    # Advice marked done or dismissed since then was about the sample; it must not count as money saved
    db.execute(
        delete(RecommendationAction)
        .where(RecommendationAction.team_id == team_id, RecommendationAction.created_at >= loaded_at)
        .execution_options(synchronize_session=False)
    )
    return True


def _has_real_data(db: Session, team_id: UUID) -> bool:
    models: tuple[Any, ...] = (CostSnapshot, UsageSnapshot, Job, InferenceSpan)
    return any(db.execute(select(model.id).where(model.team_id == team_id).limit(1)).first() for model in models)


def load_sample_data(db: Session, team_id: UUID) -> bool:
    """Load the sample month. False if it is loaded already; does not commit."""
    team = db.query(Team).filter(Team.id == team_id).populate_existing().with_for_update().one()
    if team.sample_data_loaded_at is not None:
        return False
    if team.platform_role or _has_real_data(db, team_id):
        raise SampleDataRefused("This workspace already has its own data, so sample data can't be added to it.")
    db.add_all(_sample_rows(team_id, datetime.now(timezone.utc).date()))
    team.sample_data_loaded_at = func.now()
    db.flush()
    return True


def _sample_rows(team_id: UUID, today: date) -> list:
    """The 30 finished days before `today`. The same day always gives the same figures."""
    noise = random.Random(76)
    days = [today - timedelta(days=ago) for ago in range(SAMPLE_DAYS, 0, -1)]
    spike_day = today - timedelta(days=SPIKE_DAYS_AGO)
    rows: list = []
    for day in days:
        for cluster in CLUSTERS:
            hours = cluster.gpus * 24 * noise.uniform(0.97, 1.03)
            if cluster is TRAINING and day == spike_day:
                hours *= SPIKE_FACTOR
            busy = cluster.utilization if day.weekday() < 5 else cluster.weekend_utilization
            shared = dict(
                team_id=team_id, date=day, provider=cluster.provider, gpu_type=cluster.gpu_type, is_sample=True
            )
            rows.append(CostSnapshot(**shared, cost_usd=Decimal(str(round(hours * cluster.usd_per_gpu_hour, 2)))))
            rows.append(
                UsageSnapshot(
                    **shared,
                    environment=cluster.environment,
                    project=cluster.project,
                    allocated_gpu_hours=Decimal(str(round(hours, 6))),
                    gpu_hours=Decimal(str(round(hours * busy * noise.uniform(0.97, 1.03), 6))),
                )
            )

    def job(name, day: date, model, cluster: _Cluster, job_type, start: int, hours, status="completed", gpus=None):
        started = datetime.combine(day, time(start), tzinfo=timezone.utc)
        rows.append(
            Job(
                team_id=team_id,
                job_id=f"sample-{name}-{day:%Y%m%d}",
                model_name=model,
                provider=cluster.provider,
                gpu_type=cluster.gpu_type,
                gpu_count=gpus or cluster.gpus,
                environment=cluster.environment,
                project=cluster.project,
                job_type=job_type,
                start_time=started,
                end_time=started + timedelta(hours=hours) if hours else None,
                status=status,
                is_sample=True,
            )
        )

    for number, day in enumerate(days):
        job("rank-serve", day, "product-ranker", RANKING, "inference", 0, 24)
        job("search-serve", day, "search-embeddings", SEARCH, "inference", 0, 24)
        job("nightly-tune", day, "support-llm-70b", TRAINING, "finetune", 1, 9)
        if day.weekday() < 5:
            job("eval", day, "support-llm-eval", TRAINING, "training", 14, 3, gpus=2)
            failed = number % 9 == 4
            job(
                "vision",
                day,
                "vision-detector",
                RESEARCH,
                "training",
                10,
                2 if failed else 5,
                "failed" if failed else "completed",
            )
    # What caused the spike: one training run of more than two days
    job("pretrain", spike_day, "support-llm-70b-pretrain", TRAINING, "training", 0, 52)
    job("tune-now", days[-1], "support-llm-70b", TRAINING, "finetune", 22, None, "running")
    return rows
