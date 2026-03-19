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
    full_description = Column(Text, nullable=True)     
    requirements = Column(Text, nullable=True)
    profile_sought = Column(Text, nullable=True)
    mission = Column(Text, nullable=True)
    company_description = Column(Text, nullable=True)
    contract_type = Column(String(255), nullable=True)
    education_level = Column(String(255), nullable=True)
    experience_level = Column(String(255), nullable=True)
    sector = Column(String(255), nullable=True)
    function = Column(String(255), nullable=True)
    skills = Column(Text, nullable=True)
    languages = Column(Text, nullable=True)
    soft_skills = Column(Text, nullable=True)
    score = Column(Float, nullable=True)
    posted_at = Column(String(100), nullable=True)
    culture_description = Column(Text, nullable=True)
    address = Column(Text, nullable=True)
    culture_values = Column(Text, nullable=True)
    personality_traits = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)