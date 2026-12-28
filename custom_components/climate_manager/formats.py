"""Keep file upgrades independent of the public WebSocket contract."""

from collections.abc import Callable
from dataclasses import dataclass, field

from .migration import upgrade_house, upgrade_manual


@dataclass(frozen=True, slots=True)
class DocumentFormat:
    """Register one pure document transformation per source version."""

    name: str
    version: int
    upgrades: dict[int, Callable[[dict], dict]] = field(default_factory=dict)

    def read(self, document):
        error = f"Version de {self.name} incompatible."
        if not isinstance(document, dict) or type(document.get("version")) is not int:
            raise ValueError(error)
        version = document["version"]
        if version > self.version:
            raise ValueError(error)
        while version < self.version:
            upgrade = self.upgrades.get(version)
            if upgrade is None:
                raise ValueError(error)
            version += 1
            document = {**upgrade(document), "version": version}
        return document


STORAGE = DocumentFormat("stockage", 6, {4: upgrade_house, 5: upgrade_manual})
YAML = DocumentFormat("fichier Climate Manager", 4)
API_VERSION = 6
