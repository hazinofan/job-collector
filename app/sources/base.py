from abc import ABC, abstractmethod

class BaseSource(ABC):
    name: str

    @abstractmethod
    def fetch_jobs(self) -> list[dict]:
        pass