from sqlalchemy.orm import Session
import logging
import hashlib

from app.models import Job
from app.sources.bayt import BaytSource
from app.sources.emploi_ma import EmploiMaSource
from app.sources.indeed import IndeedSource
from app.sources.optioncarriere import OptionCarriereSource
from app.sources.rekrute import RekruteSource
from app.services.scorer import score_job

logger = logging.getLogger(__name__)

SOURCES = [
    # EmploiMaSource(),
    # RekruteSource(), 
    # IndeedSource(),
    BaytSource(),
    # OptionCarriereSource(),
    ]


def _sanitize_text(value) -> str | None:
    if value is None:
        return None
    text = str(value)
    # MySQL utf8/utf8mb3 can't store 4-byte chars (emoji, some symbols).
    text = "".join(ch for ch in text if ord(ch) <= 0xFFFF).strip()
    return text or None


def _normalize_external_id(value) -> str | None:
    text = _sanitize_text(value)
    if not text:
        return None
    # external_id column is VARCHAR(255). Keep deterministic short ids when source sends long blobs.
    if len(text) <= 255:
        return text
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()
    return f"hash:{digest}"


def _to_csv(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        cleaned = [_sanitize_text(v) for v in value]
        cleaned = [v for v in cleaned if v]
        return ", ".join(cleaned) if cleaned else None
    return _sanitize_text(value)


def _update_job_from_item(job: Job, item: dict, score: float) -> bool:
    updates = {
        "external_id": _normalize_external_id(item.get("external_id")),
        "title": _sanitize_text(item.get("title")),
        "company": _sanitize_text(item.get("company")),
        "location": _sanitize_text(item.get("location")),
        "description": _sanitize_text(item.get("description")),
        "full_description": _sanitize_text(item.get("full_description")),
        "requirements": _sanitize_text(item.get("requirements")),
        "profile_sought": _sanitize_text(item.get("profile_sought")),
        "mission": _sanitize_text(item.get("mission")),
        "company_description": _sanitize_text(item.get("company_description")),
        "contract_type": _sanitize_text(item.get("contract_type")),
        "education_level": _sanitize_text(item.get("education_level")),
        "experience_level": _sanitize_text(item.get("experience_level")),
        "sector": _sanitize_text(item.get("sector")),
        "function": _sanitize_text(item.get("function")),
        "skills": _to_csv(item.get("skills")),
        "languages": _to_csv(item.get("languages")),
        "soft_skills": _to_csv(item.get("soft_skills")),
        "culture_description": _sanitize_text(item.get("culture_description")),
        "address": _sanitize_text(item.get("address")),
        "culture_values": _to_csv(item.get("culture_values")),
        "personality_traits": _to_csv(item.get("personality_traits")),
        "posted_at": _sanitize_text(item.get("posted_at")),
        "score": score,
    }

    changed = False
    for field, new_value in updates.items():
        if new_value is None:
            continue
        if getattr(job, field) != new_value:
            setattr(job, field, new_value)
            changed = True

    return changed


def collect_jobs(db: Session) -> dict:
    inserted = 0
    updated = 0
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
            logger.info(
                "[collector] Source %s returned %s jobs", source.name, len(jobs)
            )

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
                        skipped_jobs.append(
                            {
                                "reason": "missing_url",
                                "title": title,
                                "company": company,
                                "url": url,
                            }
                        )
                        continue

                    if not title:
                        skipped += 1
                        skip_reasons["missing_title"] += 1
                        skipped_jobs.append(
                            {
                                "reason": "missing_title",
                                "title": title,
                                "company": company,
                                "url": url,
                            }
                        )
                        continue

                    score = score_job(title, description, location)

                    existing = db.query(Job).filter(Job.url == url).first()
                    if existing:
                        if _update_job_from_item(existing, item, score):
                            updated += 1
                        else:
                            skipped += 1
                            skip_reasons["duplicate"] += 1
                            skipped_jobs.append(
                                {
                                    "reason": "duplicate",
                                    "title": title,
                                    "company": company,
                                    "url": url,
                                }
                            )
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

                    job = Job(
                        source=_sanitize_text(item.get("source", source.name)),
                        external_id=_normalize_external_id(item.get("external_id")),
                        full_description=_sanitize_text(item.get("full_description")),
                        requirements=_sanitize_text(item.get("requirements")),
                        profile_sought=_sanitize_text(item.get("profile_sought")),
                        mission=_sanitize_text(item.get("mission")),
                        company_description=_sanitize_text(item.get("company_description")),
                        culture_description=_sanitize_text(item.get("culture_description")),
                        address=_sanitize_text(item.get("address")),
                        contract_type=_sanitize_text(item.get("contract_type")),
                        education_level=_sanitize_text(item.get("education_level")),
                        experience_level=_sanitize_text(item.get("experience_level")),
                        sector=_sanitize_text(item.get("sector")),
                        function=_sanitize_text(item.get("function")),
                        skills=_to_csv(item.get("skills")),
                        languages=_to_csv(item.get("languages")),
                        soft_skills=_to_csv(item.get("soft_skills")),
                        culture_values=_to_csv(item.get("culture_values")),
                        personality_traits=_to_csv(item.get("personality_traits")),
                        title=_sanitize_text(title),
                        company=_sanitize_text(company),
                        location=_sanitize_text(location),
                        url=url,
                        description=_sanitize_text(description),
                        posted_at=_sanitize_text(item.get("posted_at")),
                        score=score,
                    )

                    db.add(job)
                    db.flush()

                    inserted += 1
                    inserted_jobs.append(
                        {
                            "title": title,
                            "company": company,
                            "url": url,
                            "location": location,
                            "source": item.get("source", source.name),
                        }
                    )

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
            logger.exception(
                "[collector] Source %s failed: %s", source.name, source_error
            )
            errors.append(f"{source.name}: {str(source_error)}")

    return {
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
        "skip_reasons": skip_reasons,
        "inserted_jobs": inserted_jobs,
        "skipped_jobs": skipped_jobs,
        "errors": errors,
    }
