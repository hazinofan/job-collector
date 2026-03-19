from dotenv import load_dotenv
import os

load_dotenv()

class Settings:
    APP_NAME = "Dev Jobs Collector"
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./jobs.db")
    INDEED_MODE = os.getenv("INDEED_MODE", "auto")
    SERPAPI_API_KEY = os.getenv("SERPAPI_API_KEY", "")
    INDEED_PROXY_URL = os.getenv("INDEED_PROXY_URL", "")

settings = Settings()
