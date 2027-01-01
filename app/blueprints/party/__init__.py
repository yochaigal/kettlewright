"""The party pages: the party itself, its shared storage, procedures, calendar and journal, and the shared whiteboard.

One blueprint (endpoints stay party.*), its routes split by area. Importing a module registers its routes.
"""

from . import articles, board, journal, page, sections, storage, procedures  # noqa: F401
from .common import party

__all__ = ['party']
