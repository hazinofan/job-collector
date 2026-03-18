DEV_KEYWORDS = [
    "developer", "developpeur", "développeur",
    "frontend", "front-end", "backend", "back-end",
    "full stack", "fullstack", "software engineer",
    "web developer", "python", "javascript", "typescript",
    "react", "vue", "angular", "node", "nestjs",
    "php", "laravel", "java", "spring", "dotnet", ".net"
]

MOROCCO_LOCATIONS = [
    "maroc", "morocco", "casablanca", "rabat",
    "marrakech", "agadir", "tanger", "fes", "fès", "meknes"
]

def score_job(title: str, description: str | None, location: str | None) -> float:
    text = f"{title or ''} {description or ''}".lower()
    location_text = (location or "").lower()

    score = 0.0

    for keyword in DEV_KEYWORDS:
        if keyword in text:
            score += 10

    if any(city in location_text for city in MOROCCO_LOCATIONS):
        score += 20

    if "remote" in location_text or "hybrid" in location_text:
        score += 10

    return min(score, 100)

def is_dev_job(title: str, description: str | None) -> bool:
    text = f"{title or ''} {description or ''}".lower()
    return any(keyword in text for keyword in DEV_KEYWORDS)