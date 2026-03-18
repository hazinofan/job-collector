import logging
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup

from app.sources.base import BaseSource
from app.services.normalizer import clean_text

logger = logging.getLogger(__name__)


class EmploiMaSource(BaseSource):
    name = "emploi_ma"
    BASE_URL = "https://www.emploi.ma"

    DEFAULT_QUERIES = [
        "développeur",
        "python",
        "react",
        "node js",
        "full stack",
        "frontend",
        "backend",
        "java",
        "php",
    ]

    MAX_PAGES = 3

    def fetch_jobs(self, query: str = None) -> list[dict]:
        queries = [query.strip()] if query else self.DEFAULT_QUERIES

        all_jobs = []
        seen_urls = set()

        logger.info("[%s] Starting fetch_jobs with queries=%s", self.name, queries)

        for q in queries:
            query_jobs = self._fetch_jobs_for_query(q)

            for job in query_jobs:
                url = job.get("url")
                if not url:
                    continue

                if url in seen_urls:
                    logger.info("[%s] Duplicate across queries skipped: %s", self.name, url)
                    continue

                seen_urls.add(url)
                all_jobs.append(job)

        logger.info("[%s] Finished all queries. Total unique jobs collected: %s", self.name, len(all_jobs))
        return all_jobs

    def _fetch_jobs_for_query(self, query: str) -> list[dict]:
        encoded_query = quote(query.strip())
        jobs = []
        seen = set()

        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }

        logger.info("[%s] Fetching query=%r across %s pages", self.name, query, self.MAX_PAGES)

        for page in range(self.MAX_PAGES):
            try:
                if page == 0:
                    url = f"{self.BASE_URL}/recherche-jobs-maroc/{encoded_query}"
                else:
                    url = f"{self.BASE_URL}/recherche-jobs-maroc/{encoded_query}?page={page}"

                logger.info("[%s] Requesting query=%r page=%s url=%s", self.name, query, page, url)

                response = requests.get(url, headers=headers, timeout=30)
                logger.info("[%s] Response status for query=%r page=%s: %s", self.name, query, page, response.status_code)
                response.raise_for_status()

                html = response.text or ""
                logger.info("[%s] HTML length for query=%r page=%s: %s", self.name, query, page, len(html))

                soup = BeautifulSoup(html, "lxml")
                cards = soup.select("div.card.card-job")

                logger.info("[%s] Found %s job cards for query=%r page=%s", self.name, len(cards), query, page)

                if not cards:
                    logger.warning("[%s] No cards found for query=%r page=%s", self.name, query, page)
                    continue

                for index, card in enumerate(cards, start=1):
                    try:
                        raw_url = (card.get("data-href") or "").strip()

                        title_link = card.select_one("h3 a")
                        company_el = card.select_one("a.card-job-company.company-name")
                        description_el = card.select_one("div.card-job-description p")
                        time_el = card.select_one("time[datetime]")

                        if not raw_url and title_link and title_link.get("href"):
                            raw_url = title_link.get("href").strip()

                        if not raw_url:
                            logger.warning(
                                "[%s] Query=%r page=%s card #%s skipped: no URL",
                                self.name, query, page, index
                            )
                            continue

                        full_url = urljoin(self.BASE_URL, raw_url)

                        if full_url in seen:
                            logger.info(
                                "[%s] Query=%r page=%s card #%s skipped: duplicate in query %s",
                                self.name, query, page, index, full_url
                            )
                            continue

                        seen.add(full_url)

                        title = clean_text(title_link.get_text(" ", strip=True)) if title_link else None
                        company = clean_text(company_el.get_text(" ", strip=True)) if company_el else None
                        description = clean_text(description_el.get_text(" ", strip=True)) if description_el else None
                        posted_at = (time_el.get("datetime") or "").strip() if time_el else None

                        location = None
                        contract_type = None
                        education_level = None
                        experience_level = None
                        skills = []

                        for li in card.select("ul li"):
                            li_text = clean_text(li.get_text(" ", strip=True)) or ""
                            strong_el = li.select_one("strong")
                            strong_text = clean_text(strong_el.get_text(" ", strip=True)) if strong_el else None

                            if "Région de" in li_text:
                                location = strong_text
                            elif "Contrat proposé" in li_text:
                                contract_type = strong_text
                            elif "Niveau d´études requis" in li_text or "Niveau d'études requis" in li_text:
                                education_level = strong_text
                            elif "Niveau d'expérience" in li_text:
                                experience_level = strong_text
                            elif "Compétences clés" in li_text and strong_text:
                                skills = [clean_text(s) for s in strong_text.split(" - ") if clean_text(s)]

                        logger.info(
                            "[%s] Query=%r page=%s card #%s => title=%r | company=%r | location=%r | url=%r",
                            self.name,
                            query,
                            page,
                            index,
                            title,
                            company,
                            location,
                            full_url,
                        )

                        if not title:
                            logger.warning(
                                "[%s] Query=%r page=%s card #%s skipped: no title",
                                self.name, query, page, index
                            )
                            continue

                        jobs.append({
                            "source": self.name,
                            "external_id": full_url,
                            "title": title,
                            "company": company,
                            "location": location,
                            "url": full_url,
                            "description": description,
                            "posted_at": posted_at,
                            "contract_type": contract_type,
                            "education_level": education_level,
                            "experience_level": experience_level,
                            "skills": skills,
                            "search_query": query,
                        })

                    except Exception as e:
                        logger.exception(
                            "[%s] Error parsing query=%r page=%s card #%s: %s",
                            self.name, query, page, index, e
                        )

            except Exception as e:
                logger.exception(
                    "[%s] Error fetching query=%r page=%s: %s",
                    self.name, query, page, e
                )

        logger.info("[%s] Finished query=%r. Total jobs collected: %s", self.name, query, len(jobs))
        return jobs