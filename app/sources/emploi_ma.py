import logging
import re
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

    def _get_headers(self) -> dict:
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

    def _fetch_jobs_for_query(self, query: str) -> list[dict]:
        encoded_query = quote(query.strip())
        jobs = []
        seen = set()
        headers = self._get_headers()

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
                        sector = None
                        function = None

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

                        if not title:
                            logger.warning(
                                "[%s] Query=%r page=%s card #%s skipped: no title",
                                self.name, query, page, index
                            )
                            continue

                        detail_data = self._fetch_job_details(full_url)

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

                        jobs.append({
                            "source": self.name,
                            "external_id": full_url,
                            "title": title,
                            "company": company,
                            "location": location,
                            "url": full_url,
                            "description": description,
                            "full_description": detail_data.get("full_description") or description,
                            "requirements": detail_data.get("requirements"),
                            "profile_sought": detail_data.get("profile_sought"),
                            "mission": detail_data.get("mission"),
                            "company_description": detail_data.get("company_description"),
                            "posted_at": posted_at,
                            "contract_type": contract_type or detail_data.get("contract_type"),
                            "education_level": education_level or detail_data.get("education_level"),
                            "experience_level": experience_level or detail_data.get("experience_level"),
                            "sector": sector or detail_data.get("sector"),
                            "function": function or detail_data.get("function"),
                            "skills": list(dict.fromkeys(skills + detail_data.get("skills", []))),
                            "languages": detail_data.get("languages", []),
                            "soft_skills": detail_data.get("soft_skills", []),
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

    def _fetch_job_details(self, job_url: str) -> dict:
        headers = self._get_headers()

        default_data = {
            "full_description": None,
            "requirements": None,
            "profile_sought": None,
            "mission": None,
            "company_description": None,
            "contract_type": None,
            "education_level": None,
            "experience_level": None,
            "sector": None,
            "function": None,
            "skills": [],
            "languages": [],
            "soft_skills": [],
        }

        try:
            logger.info("[%s] Fetching details for %s", self.name, job_url)

            response = requests.get(job_url, headers=headers, timeout=30)
            logger.info("[%s] Detail page status for %s: %s", self.name, job_url, response.status_code)
            response.raise_for_status()

            soup = BeautifulSoup(response.text or "", "lxml")
            page_text = clean_text(soup.get_text(" ", strip=True)) or ""

            full_description = self._extract_main_content(soup)
            profile_sought = self._extract_section_text(
                soup,
                ["profil recherché", "profil", "candidate profile"]
            )
            mission = self._extract_section_text(
                soup,
                ["mission", "missions", "responsabilités", "responsabilites"]
            )
            company_description = self._extract_section_text(
                soup,
                ["entreprise", "présentation de l'entreprise", "notre client"]
            )

            requirements = self._merge_texts(profile_sought, mission)

            skills = self._extract_keywords(
                texts=[full_description, profile_sought, mission, page_text],
                vocabulary=[
                    "python", "django", "flask", "fastapi", "java", "spring",
                    "php", "laravel", "symfony", "javascript", "typescript",
                    "react", "next.js", "vue", "nuxt", "angular", "node js",
                    "node.js", "nestjs", "express", "sql", "mysql", "postgresql",
                    "mongodb", "docker", "kubernetes", "git", "github", "gitlab",
                    "api", "rest", "graphql", "html", "css", "tailwind",
                    "bootstrap", "linux", "azure", "aws", "gcp", "figma",
                    "scrum", "agile", "microservices", "rpa"
                ],
            )

            languages = self._extract_keywords(
                texts=[full_description, profile_sought, page_text],
                vocabulary=[
                    "français", "anglais", "arabe", "espagnol", "allemand",
                    "french", "english", "arabic"
                ],
            )

            soft_skills = self._extract_keywords(
                texts=[full_description, profile_sought, page_text],
                vocabulary=[
                    "autonomie", "rigueur", "organisation", "communication",
                    "travail en équipe", "esprit d'équipe", "analyse",
                    "adaptabilité", "proactivité", "leadership", "teamwork"
                ],
            )

            contract_type = self._extract_label_value(page_text, [
                "Contrat proposé",
                "Type de contrat",
                "Contrat",
            ])

            education_level = self._extract_label_value(page_text, [
                "Niveau d'études requis",
                "Niveau d´études requis",
                "Formation",
            ])

            experience_level = self._extract_label_value(page_text, [
                "Niveau d'expérience",
                "Expérience requise",
                "Experience",
            ])

            sector = self._extract_label_value(page_text, [
                "Secteur d'activité",
                "Secteur",
            ])

            function = self._extract_label_value(page_text, [
                "Fonction",
                "Métier",
                "Metier",
            ])

            return {
                "full_description": full_description,
                "requirements": requirements,
                "profile_sought": profile_sought,
                "mission": mission,
                "company_description": company_description,
                "contract_type": contract_type,
                "education_level": education_level,
                "experience_level": experience_level,
                "sector": sector,
                "function": function,
                "skills": skills,
                "languages": languages,
                "soft_skills": soft_skills,
            }

        except Exception as e:
            logger.exception("[%s] Failed fetching detail page %s: %s", self.name, job_url, e)
            return default_data

    def _extract_main_content(self, soup: BeautifulSoup) -> str | None:
        selectors = [
            "div.job-ad-contents",
            "div.job-details",
            "div.panel-body",
            "article",
            "main",
        ]

        for selector in selectors:
            node = soup.select_one(selector)
            if node:
                text = clean_text(node.get_text(" ", strip=True))
                if text and len(text) > 80:
                    return text

        body_text = clean_text(soup.get_text(" ", strip=True))
        return body_text if body_text and len(body_text) > 80 else None

    def _extract_section_text(self, soup: BeautifulSoup, keywords: list[str]) -> str | None:
        keyword_set = [k.lower() for k in keywords]

        for tag in soup.find_all(["h1", "h2", "h3", "h4", "strong", "b", "div", "p", "span"]):
            title = clean_text(tag.get_text(" ", strip=True)) or ""
            lower_title = title.lower()

            if any(k in lower_title for k in keyword_set):
                texts = []

                next_node = tag
                for _ in range(6):
                    next_node = next_node.find_next_sibling()
                    if not next_node:
                        break

                    txt = clean_text(next_node.get_text(" ", strip=True))
                    if not txt or len(txt) < 3:
                        continue

                    texts.append(txt)

                    if len(" ".join(texts)) > 1200:
                        break

                merged = self._merge_texts(*texts)
                if merged:
                    return merged

        return None

    def _extract_keywords(self, texts: list[str | None], vocabulary: list[str]) -> list[str]:
        corpus = " ".join([t for t in texts if t]).lower()
        found = []

        for word in vocabulary:
            if word.lower() in corpus:
                found.append(word)

        return list(dict.fromkeys(found))

    def _extract_label_value(self, text: str, labels: list[str]) -> str | None:
        if not text:
            return None

        for label in labels:
            pattern = rf"{re.escape(label)}\s*:\s*(.{1,120})"
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                value = clean_text(match.group(1))
                if value:
                    return value.split("Publication")[0].strip()

        return None

    def _merge_texts(self, *parts: str | None) -> str | None:
        cleaned = []
        for p in parts:
            p = clean_text(p) if p else None
            if p and p not in cleaned:
                cleaned.append(p)
        return " ".join(cleaned) if cleaned else None