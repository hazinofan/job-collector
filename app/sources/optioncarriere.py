import logging
import os
import re
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from app.sources.base import BaseSource
from app.services.normalizer import clean_text

logger = logging.getLogger(__name__)


class OptionCarriereSource(BaseSource):
    name = "optioncarriere"
    BASE_URL = "https://www.optioncarriere.ma"
    MAX_PAGES = 3
    DEBUG_HTML = os.getenv("OPTIONCARRIERE_DEBUG_HTML", "").strip().lower() in {"1", "true", "yes"}
    COOKIE = os.getenv("OPTIONCARRIERE_COOKIE", "").strip()
    USER_AGENT = os.getenv("OPTIONCARRIERE_USER_AGENT", "").strip()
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

    def fetch_jobs(self, query: str = None) -> list[dict]:
        queries = [query.strip()] if query else self.DEFAULT_QUERIES
        all_jobs: list[dict] = []
        seen_urls: set[str] = set()
        self.cloudflare_blocked = False

        for q in queries:
            query_jobs = self._fetch_jobs_for_query(q)
            if self.cloudflare_blocked:
                break
            for item in query_jobs:
                url = item.get("url")
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                all_jobs.append(item)

        logger.info("[%s] Total unique jobs collected: %s", self.name, len(all_jobs))
        return all_jobs

    def _headers(self) -> dict:
        headers = {
            "User-Agent": self.USER_AGENT or (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Referer": self.BASE_URL,
        }
        if self.COOKIE:
            headers["Cookie"] = self.COOKIE
        return headers

    def _fetch_jobs_for_query(self, query: str) -> list[dict]:
        jobs: list[dict] = []
        headers = self._headers()
        seen_in_query: set[str] = set()

        for page in range(1, self.MAX_PAGES + 1):
            encoded_query = quote_plus(query)
            if page == 1:
                # Match the real OptionCarriere search URL pattern the user provided.
                search_urls = [
                    f"{self.BASE_URL}/recherche/emplois?s={encoded_query}&l=",
                    f"{self.BASE_URL}/emploi?s={encoded_query}&l=",
                ]
            else:
                search_urls = [
                    f"{self.BASE_URL}/recherche/emplois?s={encoded_query}&l=&p={page}",
                    f"{self.BASE_URL}/emploi?s={encoded_query}&l=&p={page}",
                ]

            page_job_urls: set[str] = set()
            for url in search_urls:
                try:
                    response = requests.get(url, headers=headers, timeout=30)
                    response.raise_for_status()
                    html = response.text or ""
                    if self._is_cloudflare_challenge(html):
                        logger.warning(
                            "[%s] Cloudflare challenge detected for query=%r page=%s. "
                            "Set OPTIONCARRIERE_COOKIE (and optionally OPTIONCARRIERE_USER_AGENT) from a browser session.",
                            self.name,
                            query,
                            page,
                        )
                        if self.DEBUG_HTML:
                            self._dump_debug_html(url, html)
                        self.cloudflare_blocked = True
                        return []
                    if self.DEBUG_HTML and query == self.DEFAULT_QUERIES[0] and page == 1:
                        self._dump_debug_html(url, html)
                    page_job_urls.update(self._extract_job_urls(html))
                except Exception as exc:
                    logger.warning(
                        "[%s] Search request failed query=%r page=%s url=%s: %s",
                        self.name,
                        query,
                        page,
                        url,
                        exc,
                    )

            if not page_job_urls:
                logger.warning(
                    "[%s] No cards found for query=%r page=%s",
                    self.name,
                    query,
                    page,
                )
                continue

            for full_url in page_job_urls:
                try:
                    if full_url in seen_in_query:
                        continue
                    seen_in_query.add(full_url)

                    detail = self._fetch_job_details(full_url, headers)
                    jobs.append(
                        {
                            "source": self.name,
                            "external_id": self._extract_external_id(full_url),
                            "title": detail.get("title"),
                            "company": detail.get("company"),
                            "location": detail.get("location"),
                            "url": full_url,
                            "description": detail.get("description"),
                            "full_description": detail.get("full_description"),
                            "requirements": detail.get("requirements"),
                            "profile_sought": detail.get("profile_sought"),
                            "mission": detail.get("mission"),
                            "company_description": detail.get("company_description"),
                            "contract_type": detail.get("contract_type"),
                            "education_level": detail.get("education_level"),
                            "experience_level": detail.get("experience_level"),
                            "skills": detail.get("skills", []),
                            "languages": detail.get("languages", []),
                            "soft_skills": detail.get("soft_skills", []),
                            "posted_at": detail.get("posted_at"),
                        }
                    )
                except Exception as exc:
                    logger.warning("[%s] Failed parsing one listing card: %s", self.name, exc)

        logger.info("[%s] Query=%r collected=%s", self.name, query, len(jobs))
        return jobs

    def _fetch_job_details(self, job_url: str, headers: dict) -> dict:
        default = {
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "full_description": None,
            "requirements": None,
            "profile_sought": None,
            "mission": None,
            "company_description": None,
            "contract_type": None,
            "education_level": None,
            "experience_level": None,
            "skills": [],
            "languages": [],
            "soft_skills": [],
            "posted_at": None,
        }
        try:
            response = requests.get(job_url, headers=headers, timeout=30)
            response.raise_for_status()
            soup = BeautifulSoup(response.text or "", "lxml")

            title_el = soup.select_one("h1")
            source_company_el = soup.select_one("p.source a")
            location_el = soup.select_one(".location, [itemprop='addressLocality']")
            posted_el = soup.select_one("time, .date, .published, .updated")

            section = soup.select_one("section.content")
            if not section:
                section = soup.select_one("article, main, .content")

            raw_text = None
            if section:
                for br in section.select("span.br"):
                    br.replace_with("\n")
                raw_text = section.get_text("\n", strip=True)

            full_description = clean_text(raw_text) if raw_text else None
            company_description = self._extract_block(
                raw_text,
                start_markers=[r"description de l'entreprise"],
                end_markers=[r"description du poste", r"qualifications", r"comp[eé]tences? requises?"],
            )
            mission = self._extract_block(
                raw_text,
                start_markers=[r"description du poste", r"missions? principales? incluent", r"missions?"],
                end_markers=[r"qualifications", r"comp[eé]tences? requises?", r"informations suppl[eé]mentaires"],
            )
            profile_sought = self._extract_block(
                raw_text,
                start_markers=[r"qualifications", r"profil recherch[eé]"],
                end_markers=[r"comp[eé]tences? requises?", r"informations suppl[eé]mentaires"],
            )
            requirements = self._extract_block(
                raw_text,
                start_markers=[r"comp[eé]tences? requises?", r"exigences?", r"requirements?"],
                end_markers=[r"informations suppl[eé]mentaires", r"au plaisir de vous lire"],
            ) or profile_sought

            skills = self._extract_skills(requirements or full_description)
            languages = self._extract_keywords(
                full_description,
                ["francais", "anglais", "arabe", "english", "french"],
            )
            soft_skills = self._extract_keywords(
                full_description,
                [
                    "autonomie", "rigueur", "organisation", "communication",
                    "esprit d equipe", "travail en equipe", "adaptabilite",
                    "proactivite", "leadership",
                ],
            )

            return {
                "title": clean_text(title_el.get_text(" ", strip=True)) if title_el else None,
                "company": clean_text(source_company_el.get_text(" ", strip=True)) if source_company_el else None,
                "location": clean_text(location_el.get_text(" ", strip=True)) if location_el else None,
                "description": mission or requirements or full_description,
                "full_description": full_description,
                "requirements": requirements,
                "profile_sought": profile_sought,
                "mission": mission,
                "company_description": company_description,
                "contract_type": self._extract_contract_type(full_description),
                "education_level": self._extract_education_level(full_description),
                "experience_level": self._extract_experience_level(full_description),
                "skills": skills,
                "languages": languages,
                "soft_skills": soft_skills,
                "posted_at": clean_text(posted_el.get_text(" ", strip=True)) if posted_el else None,
            }
        except Exception as exc:
            logger.warning("[%s] Detail fetch failed for %s: %s", self.name, job_url, exc)
            return default

    def _extract_external_id(self, url: str) -> str:
        match = re.search(r"/jobad/([^/?#]+)", url)
        return match.group(1) if match else url

    def _is_cloudflare_challenge(self, html: str) -> bool:
        if not html:
            return False
        lower = html.lower()
        return (
            "cf-turnstile" in lower
            or "cloudflare" in lower and "turnstile" in lower
            or "trafic inhabituel" in lower
            or "unusual traffic" in lower
            or "/bi-verify" in lower
        )

    def _dump_debug_html(self, url: str, html: str) -> None:
        try:
            os.makedirs("debug", exist_ok=True)
            path = os.path.join("debug", "optioncarriere_page1.html")
            with open(path, "w", encoding="utf-8", errors="ignore") as f:
                f.write(f"<!-- URL: {url} -->\n")
                f.write(html)
            logger.warning("[%s] Debug HTML saved to %s", self.name, path)
        except Exception as exc:
            logger.warning("[%s] Failed to save debug HTML: %s", self.name, exc)

    def _extract_job_urls(self, html: str) -> set[str]:
        urls: set[str] = set()
        soup = BeautifulSoup(html, "lxml")

        # Primary selector based on the real OptionCarriere card structure.
        for article in soup.select("article.job.clicky"):
            href = (article.get("data-url") or "").strip()
            if href:
                urls.add(urljoin(self.BASE_URL, href))
            title_link = article.select_one("header h2 a[href]")
            if title_link:
                href = (title_link.get("href") or "").strip()
                if href:
                    urls.add(urljoin(self.BASE_URL, href))

        for a in soup.select("a[href*='/jobad/']"):
            href = (a.get("href") or "").strip()
            if href:
                urls.add(urljoin(self.BASE_URL, href))

        for node in soup.select("[data-href*='/jobad/'], [data-url*='/jobad/']"):
            href = (node.get("data-href") or node.get("data-url") or "").strip()
            if href:
                urls.add(urljoin(self.BASE_URL, href))

        for match in re.findall(r'https?://(?:www\.)?optioncarriere\.ma/jobad/[a-z0-9]+', html, flags=re.IGNORECASE):
            urls.add(match)

        for match in re.findall(r'/jobad/[a-z0-9]+', html, flags=re.IGNORECASE):
            urls.add(urljoin(self.BASE_URL, match))
        for match in re.findall(r'/job/ma[a-z0-9]+', html, flags=re.IGNORECASE):
            urls.add(urljoin(self.BASE_URL, match))
        for match in re.findall(
            r'https?://(?:www\.)?optioncarriere\.ma/job/ma[a-z0-9]+',
            html,
            flags=re.IGNORECASE,
        ):
            urls.add(match)

        clean_urls = set()
        for url in urls:
            parsed = urlparse(url)
            if "optioncarriere.ma" not in parsed.netloc:
                continue
            if "/jobad/" not in parsed.path and not parsed.path.startswith("/job/ma"):
                continue
            clean_urls.add(url.split("?")[0])

        return clean_urls

    def _extract_block(self, text: str | None, start_markers: list[str], end_markers: list[str]) -> str | None:
        if not text:
            return None
        start = "|".join(start_markers)
        end = "|".join(end_markers) if end_markers else r"$^"
        pattern = rf"(?:{start})\s*[:\-]?\s*(.+?)(?=(?:{end})\s*[:\-]?|$)"
        match = re.search(pattern, text, flags=re.IGNORECASE | re.DOTALL)
        if not match:
            return None
        value = clean_text(match.group(1))
        return value if value and len(value) > 20 else None

    def _extract_keywords(self, text: str | None, vocabulary: list[str]) -> list[str]:
        if not text:
            return []
        corpus = clean_text(text.lower()) or ""
        found = [word for word in vocabulary if word in corpus]
        return list(dict.fromkeys(found))

    def _extract_skills(self, text: str | None) -> list[str]:
        vocab = [
            "python", "django", "flask", "fastapi", "java", "spring", "spring boot",
            "hibernate", "junit", "mockito", "react", "reactjs", "javascript",
            "typescript", "node", "nestjs", "php", "laravel", "symfony",
            "sql", "postgresql", "mysql", "mongodb", "nosql", "microservices",
            "ddd", "tdd", "devops", "gitlab ci cd", "git", "docker", "kubernetes",
            "api", "rest", "graphql", "html", "css",
        ]
        return self._extract_keywords(text, vocab)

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
            r"\d+\s*(?:a|à)\s*\d+\s*ans?",
            r"\d+\+?\s*ans?",
            r"junior",
            r"confirm[eé]",
            r"senior",
            r"d[eé]butant",
        ]
        for pattern in patterns:
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                return clean_text(match.group(0))
        return None
