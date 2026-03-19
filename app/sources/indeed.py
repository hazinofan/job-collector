import logging
import re
from urllib.parse import quote_plus, urljoin, urlparse, parse_qs

import requests
from bs4 import BeautifulSoup

from app.config import settings
from app.sources.base import BaseSource
from app.services.normalizer import clean_text

logger = logging.getLogger(__name__)


class IndeedSource(BaseSource):
    name = "indeed"
    BASE_URL = "https://ma.indeed.com"
    MAX_PAGES = 2
    RESULTS_PER_PAGE = 10
    DEFAULT_QUERIES = [
        "developpeur",
        "python",
        "react",
        "node js",
        "full stack",
        "frontend",
        "backend",
        "java",
        "php",
    ]

    def __init__(self) -> None:
        self.mode = (settings.INDEED_MODE or "auto").strip().lower()
        self.serpapi_key = (settings.SERPAPI_API_KEY or "").strip()
        self.proxy_url = (settings.INDEED_PROXY_URL or "").strip()

    def fetch_jobs(self) -> list[dict]:
        jobs: list[dict] = []
        seen_urls: set[str] = set()

        # Strategy 1: Indeed RSS feed (usually more scrape-friendly).
        if self.mode in {"auto", "rss"}:
            rss_jobs = self._fetch_via_rss()
            if rss_jobs:
                return self._dedupe_jobs(rss_jobs)
            if self.mode == "rss":
                logger.warning("[%s] RSS mode enabled but no jobs returned.", self.name)
                return []

        # Strategy 2: SerpAPI (reliable for production if API key provided).
        if self.mode in {"auto", "serpapi"} and self.serpapi_key:
            serpapi_jobs = self._fetch_via_serpapi()
            if serpapi_jobs:
                return self._dedupe_jobs(serpapi_jobs)
            if self.mode == "serpapi":
                logger.warning("[%s] SerpAPI mode enabled but no jobs returned.", self.name)
                return []
        elif self.mode in {"auto", "serpapi"} and not self.serpapi_key:
            logger.warning(
                "[%s] SERPAPI_API_KEY is missing. Set it to enable Indeed collection via SerpAPI.",
                self.name,
            )

        # Strategy 3: Direct HTML scraping (can be blocked by 403).
        if self.mode in {"auto", "direct"}:
            for query in self.DEFAULT_QUERIES:
                query_jobs = self._fetch_jobs_for_query_direct(query)
                for item in query_jobs:
                    url = item.get("url")
                    if not url or url in seen_urls:
                        continue
                    seen_urls.add(url)
                    jobs.append(item)

        logger.info("[%s] Total unique jobs collected: %s", self.name, len(jobs))
        if not jobs:
            logger.warning(
                "[%s] No jobs collected. If Indeed is critical, use INDEED_MODE=serpapi with SERPAPI_API_KEY "
                "or configure INDEED_PROXY_URL for rss/direct modes.",
                self.name,
            )
        return jobs

    def _dedupe_jobs(self, items: list[dict]) -> list[dict]:
        jobs: list[dict] = []
        seen_urls: set[str] = set()
        for item in items:
            url = item.get("url")
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            jobs.append(item)
        logger.info("[%s] Total unique jobs collected: %s", self.name, len(jobs))
        return jobs

    def _headers(self) -> dict:
        return {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": self.BASE_URL,
        }

    def _request(self, url: str, headers: dict, timeout: int = 30, params: dict | None = None):
        proxies = None
        if self.proxy_url:
            proxies = {"http": self.proxy_url, "https": self.proxy_url}
        return requests.get(
            url,
            headers=headers,
            timeout=timeout,
            params=params,
            proxies=proxies,
        )

    def _fetch_via_rss(self) -> list[dict]:
        all_jobs: list[dict] = []
        headers = self._headers()
        for query in self.DEFAULT_QUERIES:
            url = f"{self.BASE_URL}/jobs?q={quote_plus(query)}&l=Maroc&sort=date&fromage=7&format=rss"
            try:
                response = self._request(url, headers=headers, timeout=30)
                response.raise_for_status()
                soup = BeautifulSoup(response.text or "", "xml")
                items = soup.find_all("item")
                if not items:
                    logger.warning("[%s] RSS returned no items for query=%r", self.name, query)
                    continue

                for item in items:
                    title_text = clean_text(item.title.get_text(" ", strip=True)) if item.title else None
                    link = clean_text(item.link.get_text(" ", strip=True)) if item.link else None
                    description = clean_text(item.description.get_text(" ", strip=True)) if item.description else None
                    posted_at = clean_text(item.pubDate.get_text(" ", strip=True)) if item.pubDate else None
                    company = clean_text(item.source.get_text(" ", strip=True)) if item.source else None

                    parsed_title, parsed_company, parsed_location = self._split_rss_title(title_text)
                    external_id = self._extract_jk(link) or link
                    sections = self._extract_sections(description)

                    all_jobs.append(
                        {
                            "source": self.name,
                            "external_id": external_id,
                            "title": parsed_title or title_text,
                            "company": company or parsed_company,
                            "location": parsed_location,
                            "url": link,
                            "description": description,
                            "full_description": description,
                            "requirements": sections["requirements"],
                            "profile_sought": sections["profile_sought"],
                            "mission": sections["mission"],
                            "company_description": None,
                            "contract_type": self._extract_contract_type(description),
                            "education_level": self._extract_education_level(description),
                            "experience_level": self._extract_experience_level(description),
                            "sector": None,
                            "function": None,
                            "skills": self._extract_skills(description),
                            "languages": self._extract_keywords(
                                description, ["francais", "anglais", "arabe", "english", "french"]
                            ),
                            "soft_skills": self._extract_keywords(
                                description,
                                [
                                    "autonomie", "rigueur", "organisation", "communication",
                                    "esprit d equipe", "travail en equipe", "adaptabilite",
                                    "proactivite", "leadership",
                                ],
                            ),
                            "posted_at": posted_at,
                        }
                    )
            except Exception as exc:
                logger.warning("[%s] RSS request failed query=%r: %s", self.name, query, exc)
        if all_jobs:
            logger.info("[%s] RSS collected=%s", self.name, len(all_jobs))
        return all_jobs

    def _fetch_via_serpapi(self) -> list[dict]:
        all_jobs: list[dict] = []
        for query in self.DEFAULT_QUERIES:
            payload = self._query_serpapi(query)
            if not payload:
                continue

            results = payload.get("jobs_results", []) or []
            for result in results:
                link = clean_text(result.get("link"))
                title = clean_text(result.get("title"))
                company = clean_text(result.get("company_name"))
                location = clean_text(result.get("location"))
                description = clean_text(result.get("snippet") or result.get("description"))
                posted_at = clean_text(result.get("detected_extensions", {}).get("posted_at"))
                if not link:
                    for opt in result.get("apply_options", []) or []:
                        if isinstance(opt, dict):
                            candidate = clean_text(opt.get("link"))
                            if candidate:
                                link = candidate
                                break
                sections = self._extract_sections(description)
                all_jobs.append(
                    {
                        "source": self.name,
                        "external_id": clean_text(result.get("job_key")) or link,
                        "title": title,
                        "company": company,
                        "location": location,
                        "url": link,
                        "description": description,
                        "full_description": description,
                        "requirements": sections["requirements"],
                        "profile_sought": sections["profile_sought"],
                        "mission": sections["mission"],
                        "contract_type": self._extract_contract_type(description),
                        "education_level": self._extract_education_level(description),
                        "experience_level": self._extract_experience_level(description),
                        "skills": self._extract_skills(description),
                        "posted_at": posted_at,
                    }
                )
        if all_jobs:
            logger.info("[%s] SerpAPI collected=%s", self.name, len(all_jobs))
        return all_jobs

    def _query_serpapi(self, query: str) -> dict | None:
        # SerpAPI Indeed can be strict about location params depending on region/account.
        # Try common variants before failing hard.
        param_variants = [
            {"engine": "indeed", "q": query, "l": "Maroc", "hl": "fr", "api_key": self.serpapi_key},
            {"engine": "indeed", "q": query, "location": "Maroc", "hl": "fr", "api_key": self.serpapi_key},
            {"engine": "indeed", "q": query, "l": "Morocco", "api_key": self.serpapi_key},
            {"engine": "indeed", "q": query, "location": "Morocco", "api_key": self.serpapi_key},
        ]

        last_error = None
        for params in param_variants:
            try:
                response = self._request(
                    "https://serpapi.com/search.json",
                    headers=self._headers(),
                    timeout=30,
                    params=params,
                )
                body_preview = (response.text or "")[:500]
                if response.status_code >= 400:
                    last_error = f"HTTP {response.status_code}: {body_preview}"
                    continue

                payload = response.json()
                if payload.get("error"):
                    last_error = payload.get("error")
                    continue

                return payload
            except Exception as exc:
                last_error = str(exc)

        if last_error and "Unsupported `indeed` search engine." in last_error:
            logger.warning(
                "[%s] SerpAPI `indeed` engine is unsupported for this account. "
                "Falling back to `google_jobs` for query=%r.",
                self.name,
                query,
            )
            return self._query_serpapi_google_jobs(query)

        logger.warning(
            "[%s] SerpAPI request failed query=%r after trying param variants: %s",
            self.name,
            query,
            last_error,
        )
        return None

    def _query_serpapi_google_jobs(self, query: str) -> dict | None:
        params = {
            "engine": "google_jobs",
            "q": f"{query} maroc",
            "location": "Morocco",
            "hl": "fr",
            "api_key": self.serpapi_key,
        }
        try:
            response = self._request(
                "https://serpapi.com/search.json",
                headers=self._headers(),
                timeout=30,
                params=params,
            )
            body_preview = (response.text or "")[:500]
            if response.status_code >= 400:
                logger.warning(
                    "[%s] SerpAPI `google_jobs` request failed query=%r: HTTP %s: %s",
                    self.name,
                    query,
                    response.status_code,
                    body_preview,
                )
                return None

            payload = response.json()
            if payload.get("error"):
                logger.warning(
                    "[%s] SerpAPI `google_jobs` error query=%r: %s",
                    self.name,
                    query,
                    payload.get("error"),
                )
                return None

            jobs_results = payload.get("jobs_results", []) or []
            if not jobs_results:
                return payload

            filtered = []
            for job in jobs_results:
                raw_text = " ".join(
                    [
                        str(job.get("title", "")),
                        str(job.get("description", "")),
                        str(job.get("via", "")),
                        str(job.get("company_name", "")),
                    ]
                ).lower()

                apply_options = job.get("apply_options", []) or []
                has_indeed_link = any(
                    "indeed" in str(opt.get("link", "")).lower()
                    for opt in apply_options
                    if isinstance(opt, dict)
                )

                if "indeed" in raw_text or has_indeed_link:
                    filtered.append(job)

            payload["jobs_results"] = filtered or jobs_results
            return payload
        except Exception as exc:
            logger.warning(
                "[%s] SerpAPI `google_jobs` request failed query=%r: %s",
                self.name,
                query,
                exc,
            )
            return None

    def _fetch_jobs_for_query_direct(self, query: str) -> list[dict]:
        jobs: list[dict] = []
        headers = self._headers()

        for page in range(self.MAX_PAGES):
            start = page * self.RESULTS_PER_PAGE
            url = f"{self.BASE_URL}/jobs?q={quote_plus(query)}&l=Maroc&sort=date&start={start}"
            try:
                response = self._request(url, headers=headers, timeout=30)
                response.raise_for_status()
            except requests.HTTPError as exc:
                status_code = exc.response.status_code if exc.response else None
                if status_code == 403:
                    logger.warning("[%s] Direct mode blocked by Indeed (403) query=%r page=%s", self.name, query, page)
                else:
                    logger.warning("[%s] Direct request failed query=%r page=%s: %s", self.name, query, page, exc)
                continue
            except Exception as exc:
                logger.warning("[%s] Direct request failed query=%r page=%s: %s", self.name, query, page, exc)
                continue

            soup = BeautifulSoup(response.text or "", "lxml")
            cards = soup.select("div.job_seen_beacon")
            if not cards:
                logger.warning("[%s] No cards found for query=%r page=%s", self.name, query, page)
                continue

            for card in cards:
                try:
                    link_el = card.select_one("h2.jobTitle a")
                    title_el = card.select_one("h2.jobTitle a span")
                    company_el = card.select_one("[data-testid='company-name']")
                    location_el = card.select_one("[data-testid='text-location']")
                    snippet_el = card.select_one("div[data-testid='job-snippet'], div.css-r19t1s, ul")

                    href = (link_el.get("href") or "").strip() if link_el else ""
                    full_url = urljoin(self.BASE_URL, href) if href else None
                    if not full_url:
                        continue

                    external_id = (link_el.get("data-jk") or "").strip() if link_el else None
                    jobs.append(
                        {
                            "source": self.name,
                            "external_id": external_id or href,
                            "title": clean_text(title_el.get_text(" ", strip=True)) if title_el else None,
                            "company": clean_text(company_el.get_text(" ", strip=True)) if company_el else None,
                            "location": clean_text(location_el.get_text(" ", strip=True)) if location_el else None,
                            "url": full_url,
                            "description": clean_text(snippet_el.get_text(" ", strip=True)) if snippet_el else None,
                            "posted_at": None,
                        }
                    )
                except Exception as exc:
                    logger.warning("[%s] Failed parsing direct card: %s", self.name, exc)

        logger.info("[%s] Direct query=%r collected=%s", self.name, query, len(jobs))
        return jobs

    def _split_rss_title(self, title: str | None) -> tuple[str | None, str | None, str | None]:
        if not title:
            return None, None, None
        parts = [clean_text(p) for p in title.split(" - ")]
        parts = [p for p in parts if p]
        if len(parts) >= 3:
            return parts[0], parts[1], parts[-1]
        if len(parts) == 2:
            return parts[0], parts[1], None
        return title, None, None

    def _extract_jk(self, url: str | None) -> str | None:
        if not url:
            return None
        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        if "jk" in query and query["jk"]:
            return query["jk"][0]
        match = re.search(r"jk=([a-zA-Z0-9]+)", url)
        return match.group(1) if match else None

    def _extract_keywords(self, text: str | None, vocabulary: list[str]) -> list[str]:
        if not text:
            return []
        normalized = clean_text(text.lower()) or ""
        found = [word for word in vocabulary if word in normalized]
        return list(dict.fromkeys(found))

    def _extract_sections(self, text: str | None) -> dict:
        if not text:
            return {"mission": None, "profile_sought": None, "requirements": None}

        mission = self._extract_section_block(
            text,
            start_markers=[r"missions?", r"responsabilit[eé]s?"],
            end_markers=[r"profil recherch[eé]", r"comp[eé]tences?\s+requises?", r"exigences?"],
        )
        profile = self._extract_section_block(
            text,
            start_markers=[r"profil recherch[eé]", r"profil", r"candidate profile"],
            end_markers=[r"comp[eé]tences?\s+requises?", r"exigences?", r"missions?"],
        )
        requirements = self._extract_section_block(
            text,
            start_markers=[r"comp[eé]tences?\s+requises?", r"exigences?", r"requirements?"],
            end_markers=[r"profil recherch[eé]", r"missions?"],
        )
        if not requirements:
            requirements = profile or text

        return {
            "mission": mission,
            "profile_sought": profile,
            "requirements": requirements,
        }

    def _extract_section_block(
        self, text: str, start_markers: list[str], end_markers: list[str]
    ) -> str | None:
        if not text:
            return None
        start = "|".join(start_markers)
        end = "|".join(end_markers) if end_markers else r"$^"
        pattern = rf"(?:{start})\s*[:\-]?\s*(.+?)(?=(?:{end})\s*[:\-]?|$)"
        match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
        if not match:
            return None
        value = clean_text(match.group(1))
        return value if value and len(value) > 15 else None

    def _extract_contract_type(self, text: str | None) -> str | None:
        if not text:
            return None
        lower = text.lower()
        tokens = [
            "cdi", "cdd", "stage", "freelance", "temps plein",
            "temps partiel", "hybride", "teletravail", "télétravail", "remote",
        ]
        found = [t for t in tokens if t in lower]
        return ", ".join(dict.fromkeys(found)) if found else None

    def _extract_education_level(self, text: str | None) -> str | None:
        if not text:
            return None
        patterns = [
            r"bac\+?\s*\d",
            r"dipl[oô]me d[’']ing[eé]nieur",
            r"master",
            r"licence",
            r"doctorat",
        ]
        for pattern in patterns:
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                return clean_text(match.group(0))
        return None

    def _extract_experience_level(self, text: str | None) -> str | None:
        if not text:
            return None
        patterns = [
            r"\d+\+?\s*ans?",
            r"junior",
            r"confirm[eé]",
            r"senior",
            r"d[eé]butant",
            r"exp[eé]rience requise",
        ]
        for pattern in patterns:
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                return clean_text(match.group(0))
        return None

    def _extract_skills(self, text: str | None) -> list[str]:
        if not text:
            return []
        section = self._extract_section_block(
            text,
            start_markers=[r"comp[eé]tences?\s+requises?", r"exigences?"],
            end_markers=[r"profil recherch[eé]", r"missions?"],
        )
        target = section or text
        vocab = [
            "python", "django", "flask", "fastapi", "java", "spring", "hibernate",
            "php", "laravel", "symfony", "javascript", "typescript", "jquery",
            "react", "next.js", "vue", "angular", "node", "nestjs",
            "sql", "mysql", "postgresql", "mongodb", "docker", "kubernetes",
            "git", "api", "rest", "graphql", "html", "css", "tomcat", "maven",
        ]
        return self._extract_keywords(target, vocab)
