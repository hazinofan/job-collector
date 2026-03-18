import requests
from bs4 import BeautifulSoup
from app.sources.base import BaseSource
from app.services.normalizer import clean_text

class IndeedSource(BaseSource):
    name = "indeed"

    def fetch_jobs(self) -> list[dict]:
        url = "https://ma.indeed.com/jobs?q=developpeur&l=Morocco"
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9,fr;q=0.8",
            "Accept-Encoding": "gzip, deflate, br",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9",
            "Connection": "keep-alive"
        }

        response = requests.get(url, headers=headers, timeout=20)
        response.raise_for_status()

        soup = BeautifulSoup(response.text, "lxml")
        jobs = []

        cards = soup.select("div.job_seen_beacon")
        for card in cards:
            title_el = card.select_one("h2.jobTitle")
            company_el = card.select_one("[data-testid='company-name']")
            location_el = card.select_one("[data-testid='text-location']")
            link_el = card.select_one("h2.jobTitle a")

            title = clean_text(title_el.get_text()) if title_el else None
            company = clean_text(company_el.get_text()) if company_el else None
            location = clean_text(location_el.get_text()) if location_el else None

            href = link_el.get("href") if link_el else None
            full_url = f"https://ma.indeed.com{href}" if href and href.startswith("/") else href

            if title and full_url:
                jobs.append({
                    "source": self.name,
                    "external_id": href,
                    "title": title,
                    "company": company,
                    "location": location,
                    "url": full_url,
                    "description": None,
                    "posted_at": None,
                })

        return jobs