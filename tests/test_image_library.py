"""Tests for the image library core (tale/image_library.py)."""

import json
import os

import pytest

from tale.image_library import ImageLibrary, LibraryImage, normalize_name


def make_library(tmp_path, entries):
    """Write a library tree + manifest into tmp_path and return the root."""
    root = tmp_path / "library"
    root.mkdir()
    for entry in entries:
        file_path = root / entry["file"]
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_bytes(b"fake image data")
    (root / "library.json").write_text(json.dumps({"images": entries}))
    return str(root)


def sample_entries():
    return [
        {
            "id": "npc-dwarven-blacksmith-01",
            "name": "dwarven blacksmith",
            "category": "npc",
            "file": "npc/dwarven_blacksmith.jpg",
            "tags": ["dwarf", "blacksmith", "forge", "fantasy", "male"],
        },
        {
            "id": "npc-giant-rat-01",
            "name": "giant rat",
            "category": "npc",
            "file": "npc/giant_rat.jpg",
            "tags": ["rat", "vermin", "rodent"],
        },
        {
            "id": "location-tavern-01",
            "name": "tavern common room",
            "category": "location",
            "file": "location/tavern_common_room.jpg",
            "tags": ["tavern", "indoor", "fantasy"],
        },
    ]


class TestNormalizeName:
    def test_lowercase_and_underscores(self):
        assert normalize_name("Dwarven Blacksmith") == "dwarven_blacksmith"

    def test_strips_whitespace(self):
        assert normalize_name("  giant rat ") == "giant_rat"


class TestManifestValidation:
    def test_missing_manifest_is_empty_library(self, tmp_path):
        lib = ImageLibrary(str(tmp_path))
        assert lib.list_entries() == []
        assert lib.get_by_id("anything") is None

    def test_duplicate_ids_rejected(self, tmp_path):
        entries = sample_entries()
        entries.append(dict(entries[0]))
        root = make_library(tmp_path, entries)
        with pytest.raises(ValueError, match="duplicate image id"):
            ImageLibrary(root)

    def test_missing_file_rejected(self, tmp_path):
        entries = sample_entries()
        entries[0]["file"] = "npc/does_not_exist.jpg"
        root = make_library(tmp_path, entries)
        os.remove(os.path.join(root, "npc", "does_not_exist.jpg"))
        with pytest.raises(ValueError, match="missing image file"):
            ImageLibrary(root)

    def test_unknown_category_rejected(self, tmp_path):
        entries = sample_entries()
        entries[0]["category"] = "monster"
        entries[0]["file"] = "monster/dwarven_blacksmith.jpg"
        root = make_library(tmp_path, entries)
        with pytest.raises(ValueError, match="unknown library category"):
            ImageLibrary(root)

    def test_empty_category_rejected(self, tmp_path):
        entries = sample_entries()
        entries[0]["category"] = ""
        root = make_library(tmp_path, entries)
        with pytest.raises(ValueError, match="missing 'category'"):
            ImageLibrary(root)

    def test_category_folder_mismatch_rejected(self, tmp_path):
        entries = sample_entries()
        entries[0]["file"] = "location/dwarven_blacksmith.jpg"
        root = make_library(tmp_path, entries)
        with pytest.raises(ValueError, match="category/folder mismatch"):
            ImageLibrary(root)

    def test_missing_required_key_rejected(self, tmp_path):
        root = tmp_path / "library"
        root.mkdir()
        (root / "npc").mkdir()
        (root / "npc" / "x.jpg").write_bytes(b"x")
        (root / "library.json").write_text(json.dumps({"images": [{"id": "x", "name": "x"}]}))
        with pytest.raises(ValueError, match="missing 'category'"):
            ImageLibrary(str(root))


class TestExactLookup:
    def test_get_by_id(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        entry = lib.get_by_id("npc-giant-rat-01")
        assert entry is not None
        assert entry.name == "giant rat"
        assert entry.category == "npc"

    def test_get_by_id_unknown(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        assert lib.get_by_id("nope") is None

    def test_get_by_name_normalizes(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        entry = lib.get_by_name("Dwarven Blacksmith")
        assert entry is not None
        assert entry.id == "npc-dwarven-blacksmith-01"

    def test_get_by_name_within_category(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        assert lib.get_by_name("giant rat", "npc") is not None
        assert lib.get_by_name("giant rat", "location") is None


class TestFuzzySearch:
    def test_tag_search_ranks_exact_match_first(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        results = lib.search(tags=["dwarf", "forge"])
        assert results
        assert results[0]["id"] == "npc-dwarven-blacksmith-01"
        assert results[0]["score"] >= 0.5
        assert all("score" in r for r in results)

    def test_tag_search_no_match_returns_empty(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        assert lib.search(tags=["spaceship", "laser"]) == []

    def test_category_filter(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        results = lib.search(category="location", tags=["tavern"])
        assert [r["id"] for r in results] == ["location-tavern-01"]
        assert lib.search(category="npc", tags=["tavern"]) == []

    def test_name_fuzzy_search(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        results = lib.search(name="giant ratt")
        assert results
        assert results[0]["id"] == "npc-giant-rat-01"

    def test_name_below_cutoff_returns_empty(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        assert lib.search(name="completely unrelated") == []

    def test_limit(self, tmp_path):
        entries = sample_entries()
        for i in range(8):
            entries.append({
                "id": f"npc-rat-{i}", "name": f"rat {i}", "category": "npc",
                "file": f"npc/rat_{i}.jpg", "tags": ["rat"],
            })
        lib = ImageLibrary(make_library(tmp_path, entries))
        assert len(lib.search(tags=["rat"], limit=3)) == 3

    def test_list_all(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        assert len(lib.search()) == 3
        assert len(lib.search(category="npc")) == 2


class TestMatch:
    def test_exact_id_wins(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        assert lib.match("npc-giant-rat-01", "npc").id == "npc-giant-rat-01"

    def test_exact_name_within_category(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        entry = lib.match("tavern common room", "location")
        assert entry.id == "location-tavern-01"

    def test_fuzzy_fallback(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        entry = lib.match("dwarven blacksmith", "npc", tags=["dwarf", "forge"])
        assert entry is not None
        assert entry.id == "npc-dwarven-blacksmith-01"

    def test_no_match_returns_none(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        assert lib.match("space marine", "npc", tags=["space"]) is None


class TestApplyToEntity:
    def test_copy_to_web_and_avatar_contract(self, tmp_path, monkeypatch):
        from tale.web import web_utils
        web_dir = tmp_path / "web" / "resources"
        monkeypatch.setattr(web_utils, "web_resources_path", str(tmp_path / "web"))
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        entry = lib.get_by_id("npc-dwarven-blacksmith-01")

        class FakeEntity:
            name = "Broin the Smith"
            avatar = None

        entity = FakeEntity()
        avatar = lib.apply_to_entity(entry, entity)
        assert avatar == "broin_the_smith.jpg"
        assert entity.avatar == "broin_the_smith.jpg"
        assert (web_dir / "broin_the_smith.jpg").read_bytes() == b"fake image data"


class TestLoadIfPresent:
    def test_returns_none_without_manifest(self, tmp_path):
        assert ImageLibrary.load_if_present(str(tmp_path)) is None

    def test_loads_when_manifest_exists(self, tmp_path):
        root = make_library(tmp_path, sample_entries())
        lib = ImageLibrary.load_if_present(root)
        assert lib is not None
        assert len(lib.list_entries()) == 3


# --- funnel wiring (LlmUtil.generate_image), StoryManager methods, MCP tools ---

import asyncio
import types

from tale.image_library import DEFAULT_LIBRARY_DIR
from tale.llm.dynamic_story import DynamicStory
from tale.llm.llm_utils import LlmUtil
from tale.mcp.server import create_server
from tale.story_manager import StoryManager
from tale.zone import Zone
from tests.supportstuff import FakeIoUtil


class FakeImageGen:
    """A fake image backend recording whether it was called."""
    generate_in_background = False

    def __init__(self, result=True):
        self.result = result
        self.calls = 0

    def generate_image(self, prompt, save_path, image_name):
        self.calls += 1
        return self.result


def make_llm_util(mode="off", library=None):
    story = DynamicStory()
    story.config.image_library = mode
    llm_util = LlmUtil(FakeIoUtil())
    llm_util.set_story(story)
    if library is not None:
        llm_util._LlmUtil__image_library = library
    return llm_util


class TestFunnelWiring:

    def test_off_mode_never_consults_library(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        llm_util = make_llm_util(mode="off", library=lib)
        gen = FakeImageGen()
        llm_util._image_gen = gen
        target = types.SimpleNamespace(name="Giant Rat", avatar=None)
        assert llm_util.generate_image("giant rat", "a rat", copy_file=False, target=target, category="npc") is True
        assert gen.calls == 1          # backend was called
        assert target.avatar == "giant_rat.jpg"  # set by the generation path

    def test_first_mode_library_hit_skips_backend(self, tmp_path, monkeypatch):
        from tale.web import web_utils
        monkeypatch.setattr(web_utils, "web_resources_path", str(tmp_path / "web"))
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        llm_util = make_llm_util(mode="first", library=lib)
        gen = FakeImageGen()
        llm_util._image_gen = gen
        target = types.SimpleNamespace(name="Giant Rat", avatar=None)
        assert llm_util.generate_image("giant rat", "a rat", target=target, category="npc") is True
        assert gen.calls == 0          # backend never called
        assert target.avatar == "giant_rat.jpg"
        assert (tmp_path / "web" / "resources" / "giant_rat.jpg").exists()

    def test_first_mode_miss_falls_back_to_backend(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        llm_util = make_llm_util(mode="first", library=lib)
        gen = FakeImageGen()
        llm_util._image_gen = gen
        assert llm_util.generate_image("space marine", "a marine", copy_file=False, category="npc") is True
        assert gen.calls == 1

    def test_only_mode_hit_without_backend(self, tmp_path, monkeypatch):
        from tale.web import web_utils
        monkeypatch.setattr(web_utils, "web_resources_path", str(tmp_path / "web"))
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        llm_util = make_llm_util(mode="only", library=lib)
        assert llm_util._image_gen is None   # no backend configured at all
        target = types.SimpleNamespace(name="giant rat", avatar=None)
        assert llm_util.generate_image("giant rat", "a rat", target=target, category="npc") is True
        assert target.avatar == "giant_rat.jpg"

    def test_only_mode_miss_never_calls_backend(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        llm_util = make_llm_util(mode="only", library=lib)
        gen = FakeImageGen()
        llm_util._image_gen = gen
        assert llm_util.generate_image("space marine", "a marine", copy_file=False, category="npc") is False
        assert gen.calls == 0

    def test_lookup_by_id(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        llm_util = make_llm_util(mode="only", library=lib)
        target = types.SimpleNamespace(name="whatever", avatar=None)
        assert llm_util.generate_image("whatever", "x", copy_file=False, target=target,
                                       id="location-tavern-01") is True
        assert target.avatar == "whatever.jpg"

    def test_fuzzy_tags_used_on_miss(self, tmp_path):
        lib = ImageLibrary(make_library(tmp_path, sample_entries()))
        llm_util = make_llm_util(mode="only", library=lib)
        target = types.SimpleNamespace(name="some smith", avatar=None)
        assert llm_util.generate_image("some smith", "x", copy_file=False, target=target,
                                       category="npc", tags=["dwarf", "blacksmith"]) is True
        assert target.avatar == "some_smith.jpg"


def make_manager_with_library(tmp_path, mode="first"):
    from tale import mud_context
    mud_context.driver = None   # avoid stale FakeDriver from other test files breaking NPC creation
    story = DynamicStory()
    story.config.name = "Test Story"
    story.config.image_library = mode
    story.add_zone(Zone("TestZone", "a test zone"))
    manager = StoryManager(story)
    manager.image_library = ImageLibrary(make_library(tmp_path, sample_entries()))
    return manager


class TestStoryManagerLibrary:

    def test_search_returns_ranked_json_dicts(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        results = manager.search_image_library(["dwarf", "forge"])
        assert results[0]["id"] == "npc-dwarven-blacksmith-01"
        assert results[0]["score"] >= 0.5

    def test_search_empty_when_no_library(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        manager.image_library = None
        assert manager.search_image_library(["dwarf"]) == []
        assert manager.get_image_library_entry("x") == {}
        assert manager.list_image_library() == []

    def test_get_entry(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        entry = manager.get_image_library_entry("npc-giant-rat-01")
        assert entry["name"] == "giant rat"
        assert manager.get_image_library_entry("nope") == {}

    def test_list_filtered_by_category(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        assert len(manager.list_image_library()) == 3
        assert len(manager.list_image_library("location")) == 1

    def test_set_location_image(self, tmp_path, monkeypatch):
        from tale.web import web_utils
        monkeypatch.setattr(web_utils, "web_resources_path", str(tmp_path / "web"))
        manager = make_manager_with_library(tmp_path)
        ok, error = manager.add_location({"name": "Tavern", "descr": "A tavern"}, "TestZone")
        assert ok, error
        success, error = manager.set_location_image("TestZone", "Tavern", "location-tavern-01")
        assert success, error
        _zone, loc = manager._zone_location("TestZone", "Tavern")
        assert loc.avatar == "tavern.jpg"
        assert (tmp_path / "web" / "resources" / "tavern.jpg").exists()

    def test_set_location_image_unknown_image(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        manager.add_location({"name": "Tavern", "descr": "A tavern"}, "TestZone")
        success, error = manager.set_location_image("TestZone", "Tavern", "npc-dwarf-01")
        assert not success
        assert "not found in library" in error

    def test_set_location_image_unknown_location(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        success, error = manager.set_location_image("TestZone", "Nowhere", "location-tavern-01")
        assert not success
        assert "not found" in error

    def test_set_npc_image(self, tmp_path, monkeypatch):
        from tale.web import web_utils
        monkeypatch.setattr(web_utils, "web_resources_path", str(tmp_path / "web"))
        manager = make_manager_with_library(tmp_path)
        ok, _ = manager.add_world_npc({"name": "Broin", "type": "Npc", "race": "human", "gender": "m", "level": 1})
        assert ok
        success, error = manager.set_npc_image("Broin", "npc-dwarven-blacksmith-01")
        assert success, error
        npc = manager._story.world.get_npc("broin")
        assert npc.avatar == "broin.jpg"
        assert (tmp_path / "web" / "resources" / "broin.jpg").exists()

    def test_set_npc_image_unknown_npc(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        success, error = manager.set_npc_image("Nobody", "npc-dwarven-blacksmith-01")
        assert not success
        assert "not found" in error


def call_tool(mcp, name, arguments=None):
    result = asyncio.run(mcp.call_tool(name, arguments or {}))
    if isinstance(result, tuple):
        blocks, _structured = result
    else:
        blocks = result
    return [b.text for b in blocks if getattr(b, "type", None) == "text"]


class TestMcpImageLibraryTools:

    def test_tools_exposed(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        mcp = create_server(manager, port=0)
        tools = asyncio.run(mcp.list_tools())
        names = {t.name for t in tools}
        assert {"search_image_library", "get_image_library_entry", "list_image_library",
                "set_location_image", "set_npc_image"} <= names

    def test_search_tool_returns_json_array(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        mcp = create_server(manager, port=0)
        texts = call_tool(mcp, "search_image_library", {"tags": ["dwarf", "forge"]})
        results = json.loads(texts[0])
        assert isinstance(results, list) and results[0]["id"] == "npc-dwarven-blacksmith-01"
        assert "score" in results[0]

    def test_search_tool_no_match_empty_array(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        mcp = create_server(manager, port=0)
        texts = call_tool(mcp, "search_image_library", {"tags": ["spaceship"]})
        assert json.loads(texts[0]) == []

    def test_search_tool_category_and_name_filters(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        mcp = create_server(manager, port=0)
        texts = call_tool(mcp, "search_image_library", {"tags": ["tavern"], "category": "location"})
        assert [r["id"] for r in json.loads(texts[0])] == ["location-tavern-01"]
        texts = call_tool(mcp, "search_image_library", {"tags": ["tavern"], "category": "npc"})
        assert json.loads(texts[0]) == []

    def test_get_entry_tool(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        mcp = create_server(manager, port=0)
        texts = call_tool(mcp, "get_image_library_entry", {"id": "npc-giant-rat-01"})
        assert json.loads(texts[0])["name"] == "giant rat"
        texts = call_tool(mcp, "get_image_library_entry", {"id": "nope"})
        assert json.loads(texts[0]) == {}

    def test_list_tool(self, tmp_path):
        manager = make_manager_with_library(tmp_path)
        mcp = create_server(manager, port=0)
        texts = call_tool(mcp, "list_image_library", {})
        assert len(json.loads(texts[0])) == 3
        texts = call_tool(mcp, "list_image_library", {"category": "npc"})
        assert len(json.loads(texts[0])) == 2

    def test_set_location_image_tool(self, tmp_path, monkeypatch):
        from tale.web import web_utils
        monkeypatch.setattr(web_utils, "web_resources_path", str(tmp_path / "web"))
        manager = make_manager_with_library(tmp_path)
        manager.add_location({"name": "Tavern", "descr": "A tavern"}, "TestZone")
        mcp = create_server(manager, port=0)
        texts = call_tool(mcp, "set_location_image",
                          {"zone": "TestZone", "name": "Tavern", "image_id": "location-tavern-01"})
        assert json.loads(texts[0]) == {"success": True, "error": ""}
        texts = call_tool(mcp, "set_location_image",
                          {"zone": "TestZone", "name": "Tavern", "image_id": "bogus"})
        result = json.loads(texts[0])
        assert result["success"] is False and "not found in library" in result["error"]

    def test_set_npc_image_tool(self, tmp_path, monkeypatch):
        from tale.web import web_utils
        monkeypatch.setattr(web_utils, "web_resources_path", str(tmp_path / "web"))
        manager = make_manager_with_library(tmp_path)
        manager.add_world_npc({"name": "Broin", "type": "Npc", "race": "human", "gender": "m", "level": 1})
        mcp = create_server(manager, port=0)
        texts = call_tool(mcp, "set_npc_image", {"name": "Broin", "image_id": "npc-dwarven-blacksmith-01"})
        assert json.loads(texts[0]) == {"success": True, "error": ""}
        texts = call_tool(mcp, "set_npc_image", {"name": "Nobody", "image_id": "npc-dwarven-blacksmith-01"})
        result = json.loads(texts[0])
        assert result["success"] is False and "not found" in result["error"]

    def test_tools_work_without_image_backend(self, tmp_path):
        manager = make_manager_with_library(tmp_path, mode="only")
        assert manager._llm_util is None
        mcp = create_server(manager, port=0)
        texts = call_tool(mcp, "search_image_library", {"tags": ["rat"]})
        assert json.loads(texts[0])[0]["id"] == "npc-giant-rat-01"
