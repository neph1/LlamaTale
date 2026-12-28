"""Curated image library for story resources.

A library lives inside a story's resources folder as a tree plus a JSON
manifest (``<story>/resources/library/library.json``)::

    <story>/resources/library/
    ├── library.json
    ├── npc/
    │   └── dwarven_blacksmith.jpg
    └── location/
        └── tavern_common_room.jpg

The manifest indexes every image with a stable ``id``, a human-readable
``name``, a ``category`` (the top-level folder of ``file``) and free-form
``tags``. :class:`ImageLibrary` loads and validates the manifest once and
builds indexes for exact lookup (by id or normalized name) and fuzzy lookup
(by tags and/or name, stdlib ``difflib`` only).

The library is consulted before any image-generation backend is called (see
``LlmUtil.generate_image``), and is also exposed to the GM through the MCP
server (see ``tale.story_manager`` / ``tale.mcp.server``).
"""

import difflib
import json
import os
import shutil
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

__all__ = [
    "KNOWN_CATEGORIES",
    "MANIFEST_NAME",
    "DEFAULT_LIBRARY_DIR",
    "LibraryImage",
    "ImageLibrary",
    "normalize_name",
]

# Closed vocabulary of categories: each one is a top-level folder in the
# library tree. Adding a category means adding a folder.
KNOWN_CATEGORIES = ("npc", "location", "character", "item")

MANIFEST_NAME = "library.json"

# Default location of the library inside the story's resources folder
# (relative to the game path, which is the driver's working directory).
DEFAULT_LIBRARY_DIR = os.path.join("resources", "library")

# Fuzzy-matching knobs.
NAME_MATCH_CUTOFF = 0.8     # difflib cutoff for name matches
TAG_MATCH_THRESHOLD = 0.5   # minimum average tag score
TAG_STRONG_HIT = 0.8        # at least one query tag must score this high


def normalize_name(name: str) -> str:
    """Normalize an entity/library name the same way image files are named:
    lowercase, spaces to underscores."""
    return name.strip().lower().replace(" ", "_")


@dataclass
class LibraryImage:
    """One manifest entry."""
    id: str
    name: str
    category: str
    file: str
    tags: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "file": self.file,
            "tags": list(self.tags),
        }


class ImageLibrary:
    """Loads and indexes a story's image library manifest.

    An empty (or missing) manifest is a valid, empty library; malformed
    manifests raise :class:`ValueError` with a clear message.
    """

    def __init__(self, root: str) -> None:
        self.root = root
        self._entries: List[LibraryImage] = []
        self._by_id: Dict[str, LibraryImage] = {}
        self._by_name: Dict[str, LibraryImage] = {}
        self._by_category: Dict[str, List[LibraryImage]] = {}
        self._tag_index: Dict[str, List[LibraryImage]] = {}
        self._load()

    @classmethod
    def load_if_present(cls, root: str) -> Optional["ImageLibrary"]:
        """Return an :class:`ImageLibrary` for ``root``, or None when the root
        has no manifest (no library configured)."""
        if not root or not os.path.isfile(os.path.join(root, MANIFEST_NAME)):
            return None
        return cls(root)

    # -- loading / validation ------------------------------------------------

    def _load(self) -> None:
        manifest_path = os.path.join(self.root, MANIFEST_NAME)
        if not os.path.isfile(manifest_path):
            return
        with open(manifest_path, "r") as f:
            data = json.load(f)
        entries = data.get("images") if isinstance(data, dict) else data
        if not isinstance(entries, list):
            raise ValueError("library manifest must be an object with an 'images' list: %s" % manifest_path)
        seen_ids = set()
        for raw in entries:
            entry = self._validate_entry(raw, manifest_path)
            if entry.id in seen_ids:
                raise ValueError("duplicate image id in %s: %s" % (manifest_path, entry.id))
            seen_ids.add(entry.id)
            self._entries.append(entry)
            self._by_id[entry.id] = entry
            # first entry wins on normalized-name collisions across categories
            self._by_name.setdefault(normalize_name(entry.name), entry)
            self._by_category.setdefault(entry.category, []).append(entry)
            for tag in entry.tags:
                self._tag_index.setdefault(tag.lower(), []).append(entry)

    def _validate_entry(self, raw, manifest_path: str) -> LibraryImage:
        if not isinstance(raw, dict):
            raise ValueError("library entries must be objects: %r in %s" % (raw, manifest_path))
        for key in ("id", "name", "category", "file"):
            if not raw.get(key):
                raise ValueError("library entry is missing '%s': %r in %s" % (key, raw, manifest_path))
        entry = LibraryImage(
            id=str(raw["id"]),
            name=str(raw["name"]),
            category=str(raw["category"]).lower(),
            file=str(raw["file"]),
            tags=[str(t) for t in raw.get("tags", [])],
        )
        if not entry.category:
            raise ValueError("library entry has an empty category: %r in %s" % (raw, manifest_path))
        if entry.category not in KNOWN_CATEGORIES:
            raise ValueError("unknown library category %r (known: %s) in %s"
                             % (entry.category, ", ".join(KNOWN_CATEGORIES), manifest_path))
        if entry.file.split("/")[0].split("\\")[0] != entry.category:
            raise ValueError("category/folder mismatch: file %r is not under %r in %s"
                             % (entry.file, entry.category, manifest_path))
        if not os.path.isfile(os.path.join(self.root, entry.file)):
            raise ValueError("missing image file %r for id %r in %s" % (entry.file, entry.id, manifest_path))
        return entry

    # -- exact lookup ----------------------------------------------------------

    def get_by_id(self, id: str) -> Optional[LibraryImage]:
        """O(1) exact lookup by manifest id."""
        return self._by_id.get(id)

    def get_by_name(self, name: str, category: str = None) -> Optional[LibraryImage]:
        """O(1) exact lookup by normalized name, optionally within a category."""
        if category:
            for entry in self._by_category.get(category.lower(), []):
                if normalize_name(entry.name) == normalize_name(name):
                    return entry
            return None
        return self._by_name.get(normalize_name(name))

    def list_entries(self, category: str = None) -> List[LibraryImage]:
        """All entries, optionally filtered by category."""
        if category:
            return list(self._by_category.get(category.lower(), []))
        return list(self._entries)

    # -- fuzzy search ----------------------------------------------------------

    @staticmethod
    def _tag_score(query_tags: List[str], image_tags: List[str]) -> Tuple[float, float]:
        """Score a query tag list against an image's tags: each query tag gets
        1.0 for an exact match, otherwise the difflib ratio against the best
        image tag. Returns (average score, best single-tag score)."""
        image_tags_lower = [t.lower() for t in image_tags]
        if not query_tags:
            return 0.0, 0.0
        scores = []
        for query in query_tags:
            q = query.lower()
            best = 0.0
            for tag in image_tags_lower:
                if q == tag:
                    best = 1.0
                    break
                best = max(best, difflib.SequenceMatcher(None, q, tag).ratio())
            scores.append(best)
        return sum(scores) / len(scores), max(scores)

    def search(self, category: str = None, name: str = None, tags: List[str] = None,
               limit: int = 5) -> List[dict]:
        """Fuzzy lookup. Returns a list of entry dicts with a ``score`` field,
        ranked descending (ties broken by name similarity, then name)."""
        if category:
            candidates = self._by_category.get(category.lower(), [])
        else:
            candidates = self._entries
        tags = tags or []
        results: List[Tuple[LibraryImage, float, float]] = []
        for entry in candidates:
            name_sim = 1.0
            if name:
                name_sim = difflib.SequenceMatcher(None, normalize_name(name),
                                                   normalize_name(entry.name)).ratio()
            if tags:
                tag_score, strong = self._tag_score(tags, entry.tags)
                if tag_score < TAG_MATCH_THRESHOLD or strong < TAG_STRONG_HIT:
                    continue
                score = tag_score if not name else (tag_score + name_sim) / 2.0
            elif name:
                if name_sim < NAME_MATCH_CUTOFF:
                    continue
                score = name_sim
            else:
                score = 1.0
            results.append((entry, score, name_sim))
        results.sort(key=lambda r: (-r[1], -r[2], r[0].name))
        return [{**entry.to_dict(), "score": round(score, 4)} for entry, score, _ in results[:limit]]

    def match(self, entity_name: str, category: str = None, tags: List[str] = None) -> Optional[LibraryImage]:
        """Resolve an entity to a library image: exact id, then exact name
        (within the category when given), then fuzzy search. Returns the best
        match above threshold, or None."""
        entry = self.get_by_id(entity_name)
        if entry is not None:
            return entry
        entry = self.get_by_name(entity_name, category)
        if entry is not None:
            return entry
        results = self.search(category=category, name=entity_name, tags=tags, limit=1)
        if results:
            return self.get_by_id(results[0]["id"])
        return None

    # -- applying an entry to the web resources / an entity ------------------

    def copy_to_web(self, entry: LibraryImage, dest_filename: str) -> str:
        """Copy a library image into the web resources folder under
        ``dest_filename`` (the entity's expected filename). Returns the path
        written."""
        from tale.web import web_utils
        dest_dir = os.path.join(web_utils.web_resources_path, web_utils.resource_folder)
        os.makedirs(dest_dir, exist_ok=True)
        dest_path = os.path.join(dest_dir, dest_filename)
        shutil.copy(os.path.join(self.root, entry.file), dest_path)
        return dest_path

    def apply_to_entity(self, entry: LibraryImage, entity) -> str:
        """Apply the avatar contract: copy the image into the web resources
        under the entity's expected filename (``<normalized name>.jpg``) and
        set ``entity.avatar`` to that filename. Returns the avatar filename."""
        avatar = normalize_name(entity.name) + ".jpg"
        self.copy_to_web(entry, avatar)
        entity.avatar = avatar
        return avatar
