from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import desc
from app.db import get_db
from app.models import Job
from app.schemas import JobRead
from app.services.collector import collect_jobs

router = APIRouter(prefix="/jobs", tags=["jobs"])

@router.get("/", response_model=list[JobRead])
def list_jobs(
    search: str | None = Query(default=None),
    location: str | None = Query(default=None),
    min_score: float = Query(default=0),
    db: Session = Depends(get_db)
):
    query = db.query(Job)

    if search:
        query = query.filter(Job.title.ilike(f"%{search}%"))

    if location:
        query = query.filter(Job.location.ilike(f"%{location}%"))

    query = query.filter(Job.score >= min_score)

    return query.order_by(desc(Job.score), desc(Job.created_at)).all()

@router.post("/collect")
def trigger_collection(db: Session = Depends(get_db)):
    return collect_jobs(db)