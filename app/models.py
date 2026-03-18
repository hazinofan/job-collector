from sqlalchemy import Column, Integer, String, Text, Float, DateTime
from datetime import datetime
from app.db import Base


class Job(Base):
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, index=True)
    source = Column(String(100), nullable=False)
    external_id = Column(String(255), nullable=True)
    title = Column(String(255), nullable=False)
    company = Column(String(255), nullable=True)
    location = Column(String(255), nullable=True)
    url = Column(String(700), unique=True, nullable=False)
    description = Column(Text, nullable=True)
    score = Column(Float, nullable=True)
    posted_at = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)