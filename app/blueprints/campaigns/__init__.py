"""Campaign workspaces, party knowledge, and pointcrawl editing.

One blueprint (endpoints stay campaigns.*), its routes split by area. Importing a module registers its routes.
"""

from . import overview, images, modules, jobs, party_knowledge, materials, imports, maps  # noqa: F401
from .common import campaigns

__all__ = ['campaigns']
