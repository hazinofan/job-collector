def clean_text(value: str | None) -> str | None:
    if not value:
        return None
    return " ".join(value.split()).strip()