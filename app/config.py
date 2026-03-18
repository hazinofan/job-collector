from dotenv import load_dotenv
import os

load_dotenv()

class Settings:
    APP_NAME = "Dev Jobs Collector"
    DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./jobs.db")

settings = Settings()