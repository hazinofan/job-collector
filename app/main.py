from fastapi import FastAPI
from app.db import Base, engine, sync_missing_columns
from app.api.jobs import router as jobs_router

Base.metadata.create_all(bind=engine)
sync_missing_columns()

app = FastAPI(title="Dev Jobs Collector API")

app.include_router(jobs_router)

@app.get("/")
def root():
    return {"message": "Dev Jobs Collector API is running"}
