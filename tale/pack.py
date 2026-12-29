"""
Story pack export and install.

A story pack is a zip of a story folder (the same folder that lives in
``stories/``), with a few extra metadata fields in ``story_config.json``.
Exporting writes a fresh save of the current story and zips the story folder;
installing unzips a pack into the stories folder, validates it and reports
whether it contains Python code.

'Tale' mud driver, mudlib and interactive fiction framework
Copyright by Irmen de Jong (irmen@razorvine.net)
"""
import json
import os
import pathlib
import shutil
import tempfile
import zipfile
from typing import List, Optional, Sequence

from . import __version__ as tale_version_str
from . import parse_utils, util
from .errors import StoryConfigError


def default_stories_dir() -> pathlib.Path:
    """The directory with the stories bundled with (or installed into) this LlamaTale."""
    return pathlib.Path(__file__).resolve().parent.parent / "stories"


def story_contains_code(story_dir) -> bool:
    """Scan a story folder for Python files. This is the source of truth for
    the trust gate; the ``contains_code`` flag in story_config.json is only
    informational and is never trusted."""
    story_dir = pathlib.Path(story_dir)
    return any(story_dir.rglob("*.py"))


PACK_MARKER = ".llamatale_pack"


def is_bundled_story(gamepath) -> bool:
    """Bundled stories ship with LlamaTale itself and are exempt from the
    --allow_python gate: they are part of the application. Stories installed
    from a pack carry a marker file and are not bundled."""
    stories_dir = default_stories_dir().resolve()
    try:
        path = pathlib.Path(gamepath).resolve()
        path.relative_to(stories_dir)
    except ValueError:
        return False
    return not (path / PACK_MARKER).exists()


def pack_filename(story_name: str, version: str) -> str:
    """The canonical pack file name, e.g. ``my-story-v1.0.zip``."""
    return "%s-v%s.zip" % (util.storyname_to_filename(story_name), version)


def _strip_npc_memories(world: dict) -> None:
    npcs = world.get('world', {}).get('npcs', {})
    if isinstance(npcs, dict):
        for npc in npcs.values():
            if isinstance(npc, dict):
                npc.pop('memory', None)


def export_story(story, out_dir: Optional[str] = None, description: str = "",
                 tags: Optional[Sequence[str]] = None, include_memories: bool = False,
                 include_llm_cache: bool = False, story_dir: Optional[str] = None) -> str:
    """Export ``story`` as a story pack zip and return the zip path.

    Writes a fresh save of the story, zips the story folder, and produces
    ``<name>-v<version>.zip`` in ``out_dir`` (default: the folder next to the
    story folder, where ``!save_story`` also writes). ``story_dir`` defaults to
    the current working directory (the driver chdir's into the story folder).
    """
    story_dir = pathlib.Path(story_dir or os.getcwd()).resolve()
    if out_dir is None:
        out_dir = str(story_dir.parent)
    config = story.config
    if description:
        config.description = description
    if tags:
        config.tags = list(tags)
    config.include_memories = include_memories

    slug = util.storyname_to_filename(config.name)
    staging = pathlib.Path(tempfile.mkdtemp(prefix="llamatale-export-")) / slug
    try:
        shutil.copytree(story_dir, staging)
        # overwrite the saved state files with a fresh save of the live story;
        # extra files (story.py, resources/) are sourced from story_dir as well,
        # not from the process working directory
        story.save(str(staging), allow_absolute=True, source_dir=str(story_dir))
        config_path = staging / 'story_config.json'
        saved_config = parse_utils.load_json(str(config_path))
        saved_config['description'] = config.description
        saved_config['tags'] = config.tags
        saved_config['include_memories'] = include_memories
        saved_config['contains_code'] = story_contains_code(staging)
        with open(config_path, "w") as fp:
            json.dump(saved_config, fp, indent=4)
        if not include_llm_cache:
            cache_path = staging / 'llm_cache.json'
            if cache_path.exists():
                cache_path.unlink()
        if not include_memories:
            world_path = staging / 'world.json'
            world = parse_utils.load_json(str(world_path))
            _strip_npc_memories(world)
            with open(world_path, "w") as fp:
                json.dump(world, fp, indent=4)
        zip_path = pathlib.Path(out_dir) / pack_filename(config.name, config.version)
        zip_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(str(zip_path), "w", zipfile.ZIP_DEFLATED) as zf:
            for path in sorted(staging.rglob("*")):
                zf.write(str(path), str(path.relative_to(staging.parent)))
        return str(zip_path)
    finally:
        shutil.rmtree(staging.parent, ignore_errors=True)


def _safe_members(zf: zipfile.ZipFile) -> List[str]:
    """Return the member names of a zip, refusing path traversal (zip slip)."""
    members = []
    for name in zf.namelist():
        normalized = os.path.normpath(name)
        if not normalized or normalized in (".", "..") or normalized.startswith("..") \
                or os.path.isabs(normalized):
            raise StoryConfigError("pack contains an unsafe path: %s" % name)
        members.append(name)
    return members


def install_pack(zip_path: str, stories_dir: Optional[str] = None) -> dict:
    """Install a story pack zip into the stories folder. Returns a report dict
    with the story name/author, validation results and whether the pack
    contains Python code (which then requires --allow_python at launch)."""
    stories_dir = pathlib.Path(stories_dir) if stories_dir else default_stories_dir()
    report = {"zip": str(zip_path), "installed": False, "contains_code": False,
              "warnings": [], "error": ""}
    try:
        with zipfile.ZipFile(str(zip_path)) as zf:
            members = _safe_members(zf)
            roots = {os.path.normpath(m).split(os.sep)[0] for m in members if m.strip()}
            root = roots.pop() if len(roots) == 1 else pathlib.Path(zip_path).stem
            if root in ("", ".", ".."):
                root = pathlib.Path(zip_path).stem
            target = stories_dir / root
            with tempfile.TemporaryDirectory(prefix="llamatale-install-") as tmp:
                zf.extractall(tmp)   # members were validated above
                extracted = pathlib.Path(tmp) / root
                if extracted.is_dir():
                    source = extracted
                else:
                    # pack has no single top-level folder: use the zip name
                    root = pathlib.Path(zip_path).stem
                    source = pathlib.Path(tmp)
                target = stories_dir / root
                config_json = parse_utils.load_json(str(source / 'story_config.json'))
                if not config_json.get('name') or not config_json.get('author'):
                    raise StoryConfigError("pack is missing required keys in story_config.json (name, author)")
                world = parse_utils.load_json(str(source / 'world.json'))
                if not world:
                    raise StoryConfigError("pack has no parsable world.json")
                min_version = config_json.get('llamatale_min_version', '')
                if min_version:
                    from packaging.version import Version
                    if Version(tale_version_str) < Version(min_version):
                        report["warnings"].append(
                            "This story wants LlamaTale >= %s; you have %s." % (min_version, tale_version_str))
                if source != target:
                    if target.exists():
                        shutil.rmtree(target)
                    shutil.copytree(source, target)
                # mark the folder as installed from a pack (not bundled with the app)
                with open(target / PACK_MARKER, "w") as fp:
                    json.dump({"pack": os.path.basename(str(zip_path))}, fp)
        report["name"] = config_json.get('name', '')
        report["author"] = config_json.get('author', '')
        report["version"] = config_json.get('version', '')
        report["contains_code"] = story_contains_code(target)
        report["installed"] = True
        report["path"] = str(target)
    except (StoryConfigError, zipfile.BadZipFile, OSError, KeyError, ValueError) as x:
        report["error"] = str(x)
    return report


def list_stories(stories_dir: Optional[str] = None) -> List[dict]:
    """List installed stories (folders with a story_config.json) in the stories
    folder, with name, author, version, description and a code marker."""
    stories_dir = pathlib.Path(stories_dir) if stories_dir else default_stories_dir()
    stories = []
    if not stories_dir.is_dir():
        return stories
    for folder in sorted(stories_dir.iterdir()):
        if not folder.is_dir():
            continue
        config_json = parse_utils.load_json(str(folder / 'story_config.json'))
        if not config_json:
            continue
        stories.append({
            "folder": folder.name,
            "name": config_json.get('name', folder.name),
            "author": config_json.get('author', ''),
            "version": config_json.get('version', ''),
            "description": config_json.get('description', ''),
            "contains_code": story_contains_code(folder),
        })
    return stories
