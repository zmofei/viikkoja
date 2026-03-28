from abc import ABC, abstractmethod

from newsbot.models import RawArticle, Source


class Collector(ABC):
    @abstractmethod
    async def fetch(self, source: Source) -> list[RawArticle]:
        ...
