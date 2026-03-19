import logging
import re
import unicodedata
from urllib.parse import quote, urljoin

import requests
from bs4 import BeautifulSoup

from app.sources.base import BaseSource
from app.services.normalizer import clean_text

logger = logging.getLogger(__name__)


class RekruteSource(BaseSource):
    name = "rekrute"
    BASE_URL = "https://www.rekrute.com"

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

        for page in range(1, self.MAX_PAGES + 1):
            try:
                if page == 1:
                    url = f"{self.BASE_URL}/offres.html?s={encoded_query}"
                else:
                    url = f"{self.BASE_URL}/offres.html?s={encoded_query}&p={page}"

                logger.info("[%s] Requesting query=%r page=%s url=%s", self.name, query, page, url)

                response = requests.get(url, headers=headers, timeout=30)
                logger.info("[%s] Response status for query=%r page=%s: %s", self.name, query, page, response.status_code)
                response.raise_for_status()

                html = response.text or ""
                logger.info("[%s] HTML length for query=%r page=%s: %s", self.name, query, page, len(html))

                soup = BeautifulSoup(html, "lxml")
                cards = soup.select("li.post-id")

                logger.info("[%s] Found %s job cards for query=%r page=%s", self.name, len(cards), query, page)

                if not cards:
                    logger.warning("[%s] No cards found for query=%r page=%s", self.name, query, page)
                    continue

                for index, card in enumerate(cards, start=1):
                    try:
                        external_id = (card.get("id") or "").strip() or None

                        title_link = card.select_one("a.titreJob")
                        logo_img = card.select_one("img.photo")
                        description_span = card.select_one("div.holder > div.info span")
                        date_em = card.select_one("em.date")
                        info_items = card.select("div.info ul li")

                        raw_url = (title_link.get("href") or "").strip() if title_link else ""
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
                        company = clean_text(logo_img.get("alt") or logo_img.get("title") or "") if logo_img else None
                        description = clean_text(description_span.get_text(" ", strip=True)) if description_span else None
                        posted_at = clean_text(date_em.get_text(" ", strip=True)) if date_em else None

                        location = None
                        contract_type = None
                        education_level = None
                        experience_level = None
                        sector = None
                        function = None

                        for li in info_items:
                            li_text = clean_text(li.get_text(" ", strip=True)) or ""
                            li_text_normalized = self._normalize_label(li_text)

                            if "secteur d activite" in li_text_normalized:
                                sector = li_text.split(":", 1)[-1].strip() if ":" in li_text else li_text
                            elif "fonction" in li_text_normalized:
                                function = li_text.split(":", 1)[-1].strip() if ":" in li_text else li_text
                            elif "experience requise" in li_text_normalized:
                                experience_level = li_text.split(":", 1)[-1].strip() if ":" in li_text else li_text
                            elif "niveau d etude demande" in li_text_normalized:
                                education_level = li_text.split(":", 1)[-1].strip() if ":" in li_text else li_text
                            elif "type de contrat propose" in li_text_normalized:
                                contract_type = li_text.split(":", 1)[-1].strip() if ":" in li_text else li_text

                        if title and "|" in title:
                            parts = [p.strip() for p in title.split("|")]
                            if len(parts) >= 2:
                                location = parts[-1]

                        if not title:
                            logger.warning(
                                "[%s] Query=%r page=%s card #%s skipped: no title",
                                self.name, query, page, index
                            )
                            continue

                        detail_data = self._fetch_job_details(full_url)

                        jobs.append({
                            "source": self.name,
                            "external_id": external_id or full_url,
                            "title": title,
                            "company": company,
                            "location": location,
                            "url": full_url,
                            "description": description,  # short card summary
                            "full_description": detail_data.get("full_description"),
                            "profile_sought": detail_data.get("profile_sought"),
                            "requirements": detail_data.get("requirements"),
                            "company_description": detail_data.get("company_description"),
                            "mission": detail_data.get("mission"),
                            "posted_at": posted_at,
                            "contract_type": contract_type or detail_data.get("contract_type"),
                            "education_level": education_level or detail_data.get("education_level"),
                            "experience_level": experience_level or detail_data.get("experience_level"),
                            "skills": detail_data.get("skills", []),
                            "languages": detail_data.get("languages", []),
                            "soft_skills": detail_data.get("soft_skills", []),
                            "search_query": query,
                            "sector": sector or detail_data.get("sector"),
                            "function": function or detail_data.get("function"),
                        })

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
            "culture_description": None,
            "address": None,
            "contract_type": None,
            "education_level": None,
            "experience_level": None,
            "sector": None,
            "function": None,
            "skills": [],
            "languages": [],
            "soft_skills": [],
            "culture_values": [],
            "personality_traits": [],
        }

        try:
            logger.info("[%s] Fetching details for %s", self.name, job_url)

            response = requests.get(job_url, headers=headers, timeout=30)
            logger.info("[%s] Detail page status for %s: %s", self.name, job_url, response.status_code)
            response.raise_for_status()

            soup = BeautifulSoup(response.text or "", "lxml")

            result = default_data.copy()

            blocks = soup.select("div.contentbloc div.col-md-12.blc")

            for block in blocks:
                h2 = block.select_one("h2")
                if not h2:
                    continue

                section_title = clean_text(h2.get_text(" ", strip=True) or "").lower()
                section_title_normalized = self._normalize_label(section_title)
                block_text = clean_text(block.get_text(" ", strip=True))

                if "entreprise" in section_title_normalized:
                    result["company_description"] = block_text

                elif "culture" in section_title_normalized and "entreprise" in section_title_normalized:
                    result["culture_description"] = block_text

                    # Extract table values like Coopération, Innovation, etc.
                    culture_values = []
                    for td in block.select("td.classTitretd"):
                        txt = clean_text(td.get_text(" ", strip=True))
                        if txt:
                            culture_values.append(txt.split("Cliquez ici")[0].strip())
                    result["culture_values"] = list(dict.fromkeys(culture_values))

                elif "poste" in section_title_normalized:
                    result["full_description"] = block_text
                    result["mission"] = block_text

                    # Extract technical skills from ul/li under Poste
                    poste_items = [
                        clean_text(li.get_text(" ", strip=True))
                        for li in block.select("li")
                        if clean_text(li.get_text(" ", strip=True))
                    ]

                    skill_vocab = [
                        "java", "kotlin", "spring", "spring batch", "api rest",
                        "angular", "postman", "wiremock", "jira", "xray",
                        "confluence", "python", "django", "flask", "fastapi",
                        "react", "vue", "node.js", "nestjs", "mysql", "sql"
                    ]

                    result["skills"] = self._extract_keywords(
                        texts=[block_text, " ".join(poste_items)],
                        vocabulary=skill_vocab,
                    )

                elif "profil recherche" in section_title_normalized:
                    result["profile_sought"] = block_text
                    result["requirements"] = block_text

                    if "bac+5" in block_text.lower():
                        result["education_level"] = "Bac+5"

                    # Add extra skills from profile section
                    profile_skills = self._extract_keywords(
                        texts=[block_text],
                        vocabulary=[
                            "java", "kotlin", "spring", "angular", "api rest",
                            "postman", "wiremock", "jira", "confluence",
                            "python", "react", "vue", "node.js", "sql"
                        ],
                    )
                    result["skills"] = list(dict.fromkeys(result["skills"] + profile_skills))

                elif "adresse de notre siege" in section_title_normalized:
                    address_el = block.select_one("#address")
                    if address_el:
                        result["address"] = clean_text(address_el.get_text(" ", strip=True))

                elif "traits de personnalite souhaites" in section_title_normalized:
                    traits = [
                        clean_text(span.get_text(" ", strip=True))
                        for span in block.select("span.tagSkills")
                        if clean_text(span.get_text(" ", strip=True))
                    ]
                    result["personality_traits"] = traits
                    result["soft_skills"] = traits

            page_text = clean_text(soup.get_text(" ", strip=True)) or ""

            # Fallback extraction from global page text
            if not result["languages"]:
                result["languages"] = self._extract_keywords(
                    texts=[page_text],
                    vocabulary=["francais", "français", "anglais", "arabe", "espagnol", "allemand", "french", "english"],
                )

            # Sector/function/experience may still come from listing page more reliably
            return result

        except Exception as e:
            logger.exception("[%s] Failed fetching detail page %s: %s", self.name, job_url, e)
            return default_data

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
                    if not txt:
                        continue

                    if len(txt) < 3:
                        continue

                    texts.append(txt)

                    if len(" ".join(texts)) > 1200:
                        break

                merged = self._merge_texts(*texts)
                if merged:
                    return merged

        return None

    def _extract_list_items(self, soup: BeautifulSoup) -> list[str]:
        items = []
        for li in soup.select("li"):
            txt = clean_text(li.get_text(" ", strip=True))
            if txt and len(txt) > 2:
                items.append(txt)
        return items[:200]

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
                    value = value.split("Publication")[0].strip()
                    return value

        return None

    def _merge_texts(self, *parts: str | None) -> str | None:
        cleaned = []
        for p in parts:
            p = clean_text(p) if p else None
            if p and p not in cleaned:
                cleaned.append(p)
        return " ".join(cleaned) if cleaned else None

    def _normalize_label(self, value: str | None) -> str:
        if not value:
            return ""
        text = value.lower().strip()
        text = unicodedata.normalize("NFKD", text)
        text = "".join(ch for ch in text if not unicodedata.combining(ch))
        text = re.sub(r"[^a-z0-9]+", " ", text)
        return text.strip()
