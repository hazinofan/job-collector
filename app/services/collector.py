from sqlalchemy.orm import Session
import logging

from app.models import Job
from app.sources.emploi_ma import EmploiMaSource
from app.services.scorer import score_job, is_dev_job

logger = logging.getLogger(__name__)

SOURCES = [
    EmploiMaSource(),
]


def collect_jobs(db: Session) -> dict:
    inserted = 0
    skipped = 0
    errors = []

    skip_reasons = {
        "duplicate": 0,
        "missing_url": 0,
        "missing_title": 0,
        "non_dev": 0,
    }

    inserted_jobs = []
    skipped_jobs = []

    for source in SOURCES:
        logger.info("[collector] Starting source: %s", source.name)

        try:
            jobs = source.fetch_jobs()
            logger.info("[collector] Source %s returned %s jobs", source.name, len(jobs))

            for item in jobs:
                try:
                    title = item.get("title")
                    company = item.get("company")
                    url = item.get("url")
                    description = item.get("description")
                    location = item.get("location")

                    logger.info(
                        "[collector] Processing job => title=%r | company=%r | url=%r",
                        title,
                        company,
                        url,
                    )

                    if not url:
                        skipped += 1
                        skip_reasons["missing_url"] += 1
                        skipped_jobs.append({
                            "reason": "missing_url",
                            "title": title,
                            "company": company,
                            "url": url,
                        })
                        continue

                    if not title:
                        skipped += 1
                        skip_reasons["missing_title"] += 1
                        skipped_jobs.append({
                            "reason": "missing_title",
                            "title": title,
                            "company": company,
                            "url": url,
                        })
                        continue

                    existing = db.query(Job).filter(Job.url == url).first()
                    if existing:
                        skipped += 1
                        skip_reasons["duplicate"] += 1
                        skipped_jobs.append({
                            "reason": "duplicate",
                            "title": title,
                            "company": company,
                            "url": url,
                        })
                        continue

                    # Uncomment later if needed
                    # if not is_dev_job(title, description):
                    #     skipped += 1
                    #     skip_reasons["non_dev"] += 1
                    #     skipped_jobs.append({
                    #         "reason": "non_dev",
                    #         "title": title,
                    #         "company": company,
                    #         "url": url,
                    #     })
                    #     continue

                    score = score_job(title, description, location)

                    job = Job(
                        source=item.get("source", source.name),
                        external_id=item.get("external_id"),
                        title=title,
                        company=company,
                        location=location,
                        url=url,
                        description=description,
                        posted_at=item.get("posted_at"),
                        score=score,
                    )

                    db.add(job)
                    db.flush()

                    inserted += 1
                    inserted_jobs.append({
                        "title": title,
                        "company": company,
                        "url": url,
                        "location": location,
                        "source": item.get("source", source.name),
                    })

                except Exception as job_error:
                    db.rollback()
                    logger.exception(
                        "[collector] Failed while processing one job from %s: %s | item=%r",
                        source.name,
                        job_error,
                        item,
                    )
                    errors.append(f"{source.name} job error: {str(job_error)}")

            db.commit()
            logger.info("[collector] Commit done for source: %s", source.name)

        except Exception as source_error:
            db.rollback()
            logger.exception("[collector] Source %s failed: %s", source.name, source_error)
            errors.append(f"{source.name}: {str(source_error)}")

    return {
        "inserted": inserted,
        "skipped": skipped,
        "skip_reasons": skip_reasons,
        "inserted_jobs": inserted_jobs,
        "skipped_jobs": skipped_jobs,
        "errors": errors,
    }