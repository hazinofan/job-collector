import logging
import os
import re
from urllib.parse import parse_qs, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from app.config import settings
from app.sources.base import BaseSource
from app.services.normalizer import clean_text

logger = logging.getLogger(__name__)


class BaytSource(BaseSource):
    name = "bayt"
    BASE_URL = "https://www.bayt.com"
    MAX_PAGES = 3
    SERPAPI_WEB_PAGES = max(1, int(os.getenv("BAYT_SERPAPI_WEB_PAGES", "20")))
    SERPAPI_WEB_NUM = min(100, max(10, int(os.getenv("BAYT_SERPAPI_WEB_NUM", "50"))))
    MODE = os.getenv("BAYT_MODE", "auto").strip().lower()
    SERPAPI_API_KEY = (settings.SERPAPI_API_KEY or "").strip()
    BLOCKED = False
    DEFAULT_QUERIES = [
        "developer",
        "python",
        "react",
        "node",
        "full-stack",
        "frontend",
        "backend",
        "java",
        "php",
    ]

    def fetch_jobs(self, query: str = None) -> list[dict]:
        queries = [query.strip()] if query else self.DEFAULT_QUERIES
        all_jobs: list[dict] = []
        seen_urls: set[str] = set()
        self.BLOCKED = False

        if self.MODE in {"auto", "direct"}:
            for q in queries:
                query_jobs = self._fetch_jobs_for_query(q)
                for job in query_jobs:
                    url = job.get("url")
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    all_jobs.append(job)
                if self.BLOCKED:
                    break

        if not all_jobs and self.MODE in {"auto", "serpapi"} and self.SERPAPI_API_KEY:
            serp_jobs = self._fetch_via_serpapi_google_jobs(queries)
            if not serp_jobs:
                serp_jobs = self._fetch_via_serpapi_google_web(queries)
            for job in serp_jobs:
                url = self._normalize_job_url(job.get("url"))
                if not url or url in seen_urls:
                    continue
                job["url"] = url
                seen_urls.add(url)
                all_jobs.append(job)

        logger.info("[%s] Total unique jobs collected: %s", self.name, len(all_jobs))
        return all_jobs

    def _headers(self) -> dict:
        return {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9,fr;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": self.BASE_URL,
        }

    def _fetch_jobs_for_query(self, query: str) -> list[dict]:
        jobs: list[dict] = []
        headers = self._headers()

        slug = self._slugify_query(query)
        for page in range(1, self.MAX_PAGES + 1):
            base_list_url = f"{self.BASE_URL}/en/morocco/jobs/{slug}-jobs/"
            list_url = base_list_url if page == 1 else f"{base_list_url}?page={page}"

            try:
                response = requests.get(list_url, headers=headers, timeout=30)
                response.raise_for_status()
            except requests.exceptions.HTTPError as exc:
                status_code = exc.response.status_code if exc.response else None
                if status_code == 403:
                    logger.warning(
                        "[%s] Access blocked by Bayt (403) query=%r page=%s. "
                        "Try BAYT_MODE=serpapi with SERPAPI_API_KEY.",
                        self.name,
                        query,
                        page,
                    )
                    self.BLOCKED = True
                    return jobs
                logger.warning(
                    "[%s] Search request failed query=%r page=%s: %s",
                    self.name,
                    query,
                    page,
                    exc,
                )
                continue
            except Exception as exc:
                logger.warning(
                    "[%s] Search request failed query=%r page=%s: %s",
                    self.name,
                    query,
                    page,
                    exc,
                )
                continue

            soup = BeautifulSoup(response.text or "", "lxml")
            cards = soup.select("li[data-js-job][data-job-id]")

            if not cards:
                logger.warning("[%s] No cards found for query=%r page=%s", self.name, query, page)
                continue

            for card in cards:
                try:
                    job_id = clean_text(card.get("data-job-id"))
                    title_link = card.select_one("h2 a[data-js-link], h2 a")
                    company_el = card.select_one(".job-company-location-wrapper a.t-default.t-bold")
                    location_el = card.select_one(".job-company-location-wrapper .t-small span")
                    desc_el = card.select_one(".jb-descr")
                    posted_el = card.select_one("[data-automation-id='job-active-date']")

                    href = (title_link.get("href") or "").strip() if title_link else ""
                    job_url = self._normalize_job_url(urljoin(self.BASE_URL, href) if href else None)

                    title = clean_text(title_link.get_text(" ", strip=True)) if title_link else None
                    company = clean_text(company_el.get_text(" ", strip=True)) if company_el else None
                    location = clean_text(location_el.get_text(" ", strip=True)) if location_el else None
                    description = clean_text(desc_el.get_text(" ", strip=True)) if desc_el else None
                    posted_at = clean_text(posted_el.get_text(" ", strip=True)) if posted_el else None

                    # Fallback detail URL from list page + jobId parameter.
                    detail_url = f"{base_list_url}?jobId={job_id}" if job_id else job_url
                    detail = self._fetch_job_details(detail_url, headers)

                    full_description = detail.get("full_description") or description
                    sections = self._extract_sections(full_description)

                    jobs.append(
                        {
                            "source": self.name,
                            "external_id": job_id or job_url,
                            "title": detail.get("title") or title,
                            "company": detail.get("company") or company,
                            "location": detail.get("location") or location,
                                "url": self._normalize_job_url(job_url or detail_url),
                            "description": description or sections["mission"] or sections["requirements"],
                            "full_description": full_description,
                            "requirements": sections["requirements"],
                            "profile_sought": sections["profile_sought"],
                            "mission": sections["mission"],
                            "company_description": sections["company_description"],
                            "contract_type": self._extract_contract_type(full_description),
                            "education_level": self._extract_education_level(full_description),
                            "experience_level": self._extract_experience_level(full_description),
                            "skills": self._extract_skills(full_description),
                            "languages": self._extract_keywords(
                                full_description, ["french", "english", "francais", "anglais", "arabe"]
                            ),
                            "soft_skills": self._extract_keywords(
                                full_description,
                                ["autonomie", "rigueur", "communication", "agile", "teamwork", "leadership"],
                            ),
                            "posted_at": detail.get("posted_at") or posted_at,
                        }
                    )
                except Exception as exc:
                    logger.warning("[%s] Failed parsing one card: %s", self.name, exc)

        logger.info("[%s] Query=%r collected=%s", self.name, query, len(jobs))
        return jobs

    def _fetch_via_serpapi_google_jobs(self, queries: list[str]) -> list[dict]:
        jobs: list[dict] = []
        headers = self._headers()

        for query in queries:
            params = {
                "engine": "google_jobs",
                "q": f"{query} jobs in morocco",
                "location": "Morocco",
                "hl": "fr",
                "api_key": self.SERPAPI_API_KEY,
            }
            try:
                response = requests.get(
                    "https://serpapi.com/search.json",
                    params=params,
                    headers=headers,
                    timeout=30,
                )
                body_preview = (response.text or "")[:500]
                if response.status_code >= 400:
                    logger.warning(
                        "[%s] SerpAPI google_jobs failed query=%r: HTTP %s: %s",
                        self.name,
                        query,
                        response.status_code,
                        body_preview,
                    )
                    continue
                payload = response.json()
                if payload.get("error"):
                    logger.warning(
                        "[%s] SerpAPI google_jobs error query=%r: %s",
                        self.name,
                        query,
                        payload.get("error"),
                    )
                    continue
                results = payload.get("jobs_results", []) or []
                for result in results:
                    link = clean_text(result.get("link"))
                    if not link:
                        for opt in result.get("apply_options", []) or []:
                            if isinstance(opt, dict):
                                candidate = clean_text(opt.get("link"))
                                if candidate:
                                    link = candidate
                                    break
                    raw = " ".join(
                        [
                            str(result.get("via", "")),
                            str(result.get("title", "")),
                            str(result.get("description", "")),
                            str(link or ""),
                        ]
                    ).lower()
                    if "bayt" not in raw:
                        continue
                    full_description = clean_text(result.get("description") or result.get("snippet"))
                    sections = self._extract_sections(full_description)
                    jobs.append(
                        {
                            "source": self.name,
                            "external_id": clean_text(result.get("job_id")) or link,
                            "title": clean_text(result.get("title")),
                            "company": clean_text(result.get("company_name")),
                            "location": clean_text(result.get("location")),
                            "url": link,
                            "description": clean_text(result.get("snippet") or full_description),
                            "full_description": full_description,
                            "requirements": sections["requirements"],
                            "profile_sought": sections["profile_sought"],
                            "mission": sections["mission"],
                            "company_description": sections["company_description"],
                            "contract_type": self._extract_contract_type(full_description),
                            "education_level": self._extract_education_level(full_description),
                            "experience_level": self._extract_experience_level(full_description),
                            "skills": self._extract_skills(full_description),
                            "languages": self._extract_keywords(
                                full_description, ["french", "english", "francais", "anglais", "arabe"]
                            ),
                            "soft_skills": self._extract_keywords(
                                full_description,
                                ["autonomie", "rigueur", "communication", "agile", "teamwork", "leadership"],
                            ),
                            "posted_at": clean_text(result.get("detected_extensions", {}).get("posted_at")),
                        }
                    )
            except Exception as exc:
                logger.warning("[%s] SerpAPI request failed query=%r: %s", self.name, query, exc)

        if jobs:
            logger.info("[%s] SerpAPI collected=%s", self.name, len(jobs))
        return jobs

    def _fetch_via_serpapi_google_web(self, queries: list[str]) -> list[dict]:
        jobs: list[dict] = []
        seen_urls: set[str] = set()
        headers = self._headers()

        for query in queries:
            q_clean = clean_text(query) or "developer"
            q_slug = self._slugify_query(q_clean).replace("-", " ")
            search_variants = [
                f"site:bayt.com/en/morocco/jobs {q_clean}",
                f"site:bayt.com/en/morocco/jobs {q_slug}",
                f"site:bayt.com/en/morocco/jobs {q_clean} maroc",
                f"site:bayt.com/en/morocco/jobs {q_clean} morocco",
                f"site:bayt.com/en/morocco/jobs/{self._slugify_query(q_clean)}-jobs",
            ]
            variant_seen_new = False
            for variant in search_variants:
                variant_new = 0
                for page in range(self.SERPAPI_WEB_PAGES):
                    start = page * self.SERPAPI_WEB_NUM
                    params = {
                        "engine": "google",
                        "q": variant,
                        "hl": "fr",
                        "gl": "ma",
                        "num": self.SERPAPI_WEB_NUM,
                        "start": start,
                        "filter": "0",
                        "api_key": self.SERPAPI_API_KEY,
                    }
                    try:
                        response = requests.get(
                            "https://serpapi.com/search.json",
                            params=params,
                            headers=headers,
                            timeout=30,
                        )
                        body_preview = (response.text or "")[:500]
                        if response.status_code >= 400:
                            logger.warning(
                                "[%s] SerpAPI google-web failed query=%r start=%s: HTTP %s: %s",
                                self.name,
                                query,
                                start,
                                response.status_code,
                                body_preview,
                            )
                            break
                        payload = response.json()
                        if payload.get("error"):
                            logger.warning(
                                "[%s] SerpAPI google-web error query=%r start=%s: %s",
                                self.name,
                                query,
                                start,
                                payload.get("error"),
                            )
                            break

                        results = payload.get("organic_results", []) or []
                        if not results:
                            break

                        new_links = 0
                        for result in results:
                            link = self._normalize_job_url(result.get("link"))
                            if not link:
                                continue
                            if link in seen_urls:
                                continue
                            seen_urls.add(link)
                            new_links += 1
                            variant_new += 1

                            title = clean_text(result.get("title"))
                            snippet = clean_text(result.get("snippet"))
                            sections = self._extract_sections(snippet)

                            jobs.append(
                                {
                                    "source": self.name,
                                    "external_id": self._extract_job_id_from_url(link) or link,
                                    "title": title,
                                    "company": None,
                                    "location": "Morocco",
                                    "url": link,
                                    "description": snippet,
                                    "full_description": snippet,
                                    "requirements": sections["requirements"],
                                    "profile_sought": sections["profile_sought"],
                                    "mission": sections["mission"],
                                    "company_description": sections["company_description"],
                                    "contract_type": self._extract_contract_type(snippet),
                                    "education_level": self._extract_education_level(snippet),
                                    "experience_level": self._extract_experience_level(snippet),
                                    "skills": self._extract_skills(snippet),
                                    "languages": self._extract_keywords(
                                        snippet, ["french", "english", "francais", "anglais", "arabe"]
                                    ),
                                    "soft_skills": self._extract_keywords(
                                        snippet,
                                        ["autonomie", "rigueur", "communication", "agile", "teamwork", "leadership"],
                                    ),
                                    "posted_at": None,
                                }
                            )

                        # Stop this variant when pagination no longer yields new Bayt links.
                        if new_links == 0:
                            break
                    except Exception as exc:
                        logger.warning(
                            "[%s] SerpAPI google-web request failed query=%r start=%s: %s",
                            self.name,
                            query,
                            start,
                            exc,
                        )
                        break

                if variant_new > 0:
                    variant_seen_new = True
                    # Keep API usage low: if first variant is productive, don't run second variant.
                    break

            if not variant_seen_new:
                logger.info("[%s] No SerpAPI google-web Bayt links for query=%r", self.name, query)

        if jobs:
            logger.info("[%s] SerpAPI google-web collected=%s", self.name, len(jobs))
        return jobs

    def _extract_job_id_from_url(self, url: str | None) -> str | None:
        if not url:
            return None
        parsed = urlparse(url)
        qs = parse_qs(parsed.query or "")
        if "jobId" in qs and qs["jobId"]:
            return clean_text(qs["jobId"][0])
        match = re.search(r"-(\d{6,})/?$", parsed.path or "")
        return match.group(1) if match else None

    def _normalize_job_url(self, url: str | None) -> str | None:
        candidate = clean_text(url)
        if not candidate:
            return None
        parsed = urlparse(candidate)
        if "bayt.com" not in (parsed.netloc or "").lower():
            return None
        if "/en/morocco/jobs/" not in (parsed.path or "").lower():
            return None
        cleaned = parsed._replace(query="", fragment="")
        return urlunparse(cleaned).rstrip("/")

    def _fetch_job_details(self, url: str | None, headers: dict) -> dict:
        default = {
            "title": None,
            "company": None,
            "location": None,
            "full_description": None,
            "posted_at": None,
        }
        if not url:
            return default

        try:
            response = requests.get(url, headers=headers, timeout=30)
            response.raise_for_status()
            soup = BeautifulSoup(response.text or "", "lxml")

            desc_el = soup.select_one("div[data-jb-field='description']")
            title_el = soup.select_one("h1, [data-automation-id='job-title']")
            company_el = soup.select_one("[data-automation-id='job-company-name'], .job-company a")
            location_el = soup.select_one("[data-automation-id='job-location'], .job-location")
            posted_el = soup.select_one("[data-automation-id='job-active-date']")

            full_description = clean_text(desc_el.get_text(" ", strip=True)) if desc_el else None

            return {
                "title": clean_text(title_el.get_text(" ", strip=True)) if title_el else None,
                "company": clean_text(company_el.get_text(" ", strip=True)) if company_el else None,
                "location": clean_text(location_el.get_text(" ", strip=True)) if location_el else None,
                "full_description": full_description,
                "posted_at": clean_text(posted_el.get_text(" ", strip=True)) if posted_el else None,
            }
        except Exception as exc:
            logger.warning("[%s] Detail request failed for %s: %s", self.name, url, exc)
            return default

    def _slugify_query(self, query: str) -> str:
        q = clean_text(query.lower()) or "developer"
        q = q.replace(" ", "-")
        q = re.sub(r"[^a-z0-9\-]", "", q)
        return q or "developer"

    def _extract_sections(self, text: str | None) -> dict:
        if not text:
            return {
                "mission": None,
                "profile_sought": None,
                "requirements": None,
                "company_description": None,
            }

        mission = self._extract_section_block(
            text,
            start_markers=[r"missions?", r"responsibilities?"],
            end_markers=[r"profil recherch[eé]", r"profile", r"comp[eé]tences", r"requirements?"],
        )
        profile = self._extract_section_block(
            text,
            start_markers=[r"profil recherch[eé]", r"profile", r"candidate profile"],
            end_markers=[r"comp[eé]tences", r"requirements?", r"missions?"],
        )
        requirements = self._extract_section_block(
            text,
            start_markers=[r"comp[eé]tences?\s+requises?", r"requirements?", r"skills? required"],
            end_markers=[r"profil recherch[eé]", r"profile", r"missions?"],
        )
        company_description = self._extract_section_block(
            text,
            start_markers=[r"description de l'entreprise", r"company description"],
            end_markers=[r"description du poste", r"missions?", r"profil recherch[eé]"],
        )
        if not requirements:
            requirements = profile or text

        return {
            "mission": mission,
            "profile_sought": profile,
            "requirements": requirements,
            "company_description": company_description,
        }

    def _extract_section_block(self, text: str, start_markers: list[str], end_markers: list[str]) -> str | None:
        start = "|".join(start_markers)
        end = "|".join(end_markers) if end_markers else r"$^"
        pattern = rf"(?:{start})\s*[:\-]?\s*(.+?)(?=(?:{end})\s*[:\-]?|$)"
        match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
        if not match:
            return None
        value = clean_text(match.group(1))
        return value if value and len(value) > 15 else None

    def _extract_keywords(self, text: str | None, vocabulary: list[str]) -> list[str]:
        if not text:
            return []
        corpus = clean_text(text.lower()) or ""
        found = [word for word in vocabulary if word in corpus]
        return list(dict.fromkeys(found))

    def _extract_skills(self, text: str | None) -> list[str]:
        vocab = [
            "python", "java", "c#", ".net", "asp.net", "spring", "react", "react.js",
            "typescript", "javascript", "node", "nestjs", "php", "laravel", "symfony",
            "sql", "postgresql", "mysql", "mongodb", "api", "rest", "micro-services",
            "oauth2", "redux", "azure devops", "git", "ci/cd", "docker", "kubernetes",
            "junit", "mockito", "entity framework",
        ]
        return self._extract_keywords(text, vocab)

    def _extract_contract_type(self, text: str | None) -> str | None:
        if not text:
            return None
        low = text.lower()
        tokens = ["cdi", "cdd", "stage", "freelance", "full time", "part time", "temps plein", "temps partiel"]
        found = [t for t in tokens if t in low]
        return ", ".join(dict.fromkeys(found)) if found else None

    def _extract_education_level(self, text: str | None) -> str | None:
        if not text:
            return None
        for pat in [r"bac\+?\s*\d", r"dipl[oô]me d[’']ing[eé]nieur", r"master", r"licence"]:
            m = re.search(pat, text, flags=re.IGNORECASE)
            if m:
                return clean_text(m.group(0))
        return None

    def _extract_experience_level(self, text: str | None) -> str | None:
        if not text:
            return None
        for pat in [r"\d+\+?\s*ans?", r"junior", r"senior", r"confirm[eé]"]:
            m = re.search(pat, text, flags=re.IGNORECASE)
            if m:
                return clean_text(m.group(0))
        return None
