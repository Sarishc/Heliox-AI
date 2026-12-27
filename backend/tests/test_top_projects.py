"""HLX-028: the overview ranks the workspace's projects by the GPU cost attributed to their jobs."""

import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from app.models.cost import CostSnapshot, UsageSnapshot
from app.models.job import Job
from app.models.team import Team
from app.services.gpu_cost_attribution import attribute_cost_by_model, attribute_cost_by_project

YESTERDAY = date.today() - timedelta(days=1)


def _add(db, team_id, *jobs, cost=900):
    db.add(CostSnapshot(team_id=team_id, date=YESTERDAY, provider="aws", gpu_type="a100", cost_usd=Decimal(cost)))
    for number, (project, hours, gpus) in enumerate(jobs):
        start = datetime.combine(YESTERDAY, time(1))
        end = start + timedelta(hours=hours)
        named = dict(job_id=f"job-{number}", model_name=f"model-{number}", project=project, gpu_count=gpus)
        resource = dict(provider="aws", gpu_type="a100", status="completed", start_time=start, end_time=end)
        db.add(Job(team_id=team_id, **named, **resource))
    db.commit()


def test_projects_are_ranked_by_attributed_cost(pg_api):
    person = pg_api.signed_in("projects")
    stranger = pg_api.signed_in("stranger")
    with pg_api.session() as db:
        # 20 GPU-hours: search 2 + 4, ranking 10 (5 h x 2 GPUs), and 4 with no project
        _add(db, person.team_id, ("search", 2, 1), ("ranking", 5, 2), (" search ", 4, None), (None, 1, 1), (" ", 3, 1))
        _add(db, stranger.team_id, ("secret", 5, 8), cost=99999)

    assert person.get("/api/v1/costs/top-projects").json() == [
        {"id": "ranking", "project": "ranking", "cost": 450, "gpuHours": 10, "jobs": 1},
        {"id": "search", "project": "search", "cost": 270, "gpuHours": 6, "jobs": 2},
        {"id": "", "project": None, "cost": 180, "gpuHours": 4, "jobs": 2},
    ]


def test_projects_and_models_share_the_same_spend(db_session):
    team = Team(name="Same")
    db_session.add(team)
    db_session.flush()
    _add(db_session, team.id, ("search", 2, 1), ("ranking", 5, 2))
    by_project = attribute_cost_by_project(db_session, team.id, YESTERDAY, YESTERDAY)
    by_model = attribute_cost_by_model(db_session, team.id, YESTERDAY, YESTERDAY)
    assert sum(p.cost_usd for p in by_project) == sum(m.cost_usd for m in by_model.models) == 900


def test_jobs_that_share_a_gpu_count_for_their_part(pg_api):
    person = pg_api.signed_in("shares")
    with pg_api.session() as db:
        _add(db, person.team_id, ("whole", 4, 1), ("half", 4, 1))
        db.query(Job).filter_by(team_id=uuid.UUID(person.team_id), project="half").update({"gpu_share": 0.5})
        db.commit()
    found = {p["id"]: (p["cost"], p["gpuHours"]) for p in person.get("/api/v1/costs/top-projects").json()}
    assert found == {"whole": (600, 4), "half": (300, 2)}


def test_without_jobs_the_agent_says_who_held_the_gpus(db_session):
    team = Team(name="Namespaces")
    db_session.add(team)
    db_session.flush()
    _add(db_session, team.id, cost=700)
    for project, hours in (("search", 3), ("chat", 2), (None, 2)):
        shared = dict(team_id=team.id, date=YESTERDAY, provider="AWS", gpu_type="NVIDIA A100", environment="prod")
        db_session.add(UsageSnapshot(**shared, project=project, gpu_hours=1, allocated_gpu_hours=hours))
    db_session.commit()

    def split():
        found = attribute_cost_by_project(db_session, team.id, YESTERDAY, YESTERDAY)
        return {p.project: round(p.cost_usd, 2) for p in found}

    assert split() == {"search": 300, "chat": 200}  # what nobody held stays unexplained
    job = dict(provider="aws", gpu_type="a100", status="completed", job_id="j", model_name="m", project="jobs")
    start = datetime.combine(YESTERDAY, time(1))
    db_session.add(Job(team_id=team.id, **job, start_time=start, end_time=start + timedelta(hours=1)))
    db_session.commit()
    assert split() == {"jobs": 700}  # jobs are more exact, and count alone
