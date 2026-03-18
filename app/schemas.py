from pydantic import BaseModel
from typing import Optional
from datetime import datetime

class JobBase(BaseModel):
    source: str
    external_id: Optional[str] = None
    title: str
    company: Optional[str] = None
    location: Optional[str] = None
    url: str
    description: Optional[str] = None
    score: float = 0
    posted_at: Optional[str] = None

class JobCreate(JobBase):
    pass

class JobRead(JobBase):
    id: int
    created_at: datetime

    class Config:
        from_attributes = True