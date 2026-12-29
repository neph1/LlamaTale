"""
Tests for story pack export/install (tale.pack) and the new story_config fields.
"""
import json
import os
import pathlib
import zipfile
from unittest import mock

import pytest

import tale.parse_utils as parse_utils
from tale import pack
from tale.story import StoryConfig


class FakeStory:
    """Minimal stand-in for DynamicStory: pack.export_story only needs config + save()."""

    def __init__(self, config: StoryConfig):
        self.config = config
        self.save_kwargs = {}

    def save(self, save_name: str = '', allow_absolute: bool = False, source_dir: str = None) -> None:
        self.save_kwargs = {"save_name": save_name, "allow_absolute": allow_absolute,
                            "source_dir": source_dir}
        os.makedirs(save_name, exist_ok=True)
        with open(os.path.join(save_name, 'world.json'), "w") as fp:
            json.dump({"zones": {}, "world": {"npcs": {
                "kobo": {"name": "Kobo", "memory": {"events": ["something happened"]}}}}}, fp)
        with open(os.path.join(save_name, 'story_config.json'), "w") as fp:
            json.dump(parse_utils.save_story_config(self.config), fp)
        with open(os.path.join(save_name, 'llm_cache.json'), "w") as fp:
            json.dump({"some": "cache"}, fp)


def make_story_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    story_dir = tmp_path / "stories" / "my_story"
    story_dir.mkdir(parents=True)
    config = StoryConfig()
    config.name = "My Story"
    config.author = "test author"
    config.version = "1.0"
    with open(story_dir / 'story_config.json', "w") as fp:
        json.dump(parse_utils.save_story_config(config), fp)
    with open(story_dir / 'world.json', "w") as fp:
        json.dump({"zones": {}}, fp)
    (story_dir / 'story.py').write_text("# code\n")
    (story_dir / 'characters').mkdir()
    (story_dir / 'characters' / 'npc.png').write_bytes(b"png")
    return story_dir


def make_config() -> StoryConfig:
    config = StoryConfig()
    config.name = "My Story"
    config.author = "test author"
    config.version = "1.0"
    return config


def test_config_new_fields_roundtrip():
    config = make_config()
    config.description = "A haunted lighthouse."
    config.tags = ["mystery", "coastal"]
    config.llamatale_min_version = "0.47"
    config.contains_code = True
    config.include_memories = True
    loaded = parse_utils.load_story_config(parse_utils.save_story_config(config))
    assert loaded.description == "A haunted lighthouse."
    assert loaded.tags == ["mystery", "coastal"]
    assert loaded.llamatale_min_version == "0.47"
    assert loaded.contains_code is True
    assert loaded.include_memories is True


def test_config_new_fields_default_on_old_files():
    old = parse_utils.save_story_config(make_config())
    for key in ('description', 'tags', 'llamatale_min_version', 'contains_code', 'include_memories'):
        del old[key]
    loaded = parse_utils.load_story_config(old)
    assert loaded.description == ""
    assert loaded.tags == []
    assert loaded.llamatale_min_version == ""
    assert loaded.contains_code is False
    assert loaded.include_memories is False


def test_story_contains_code(tmp_path):
    story_dir = make_story_dir(tmp_path)
    assert pack.story_contains_code(story_dir) is True
    (story_dir / 'story.py').unlink()
    assert pack.story_contains_code(story_dir) is False


def test_export_story_creates_pack(tmp_path):
    story_dir = make_story_dir(tmp_path)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    zip_path = pack.export_story(FakeStory(make_config()), out_dir=str(out_dir),
                                description="A test story.", tags=["test"],
                                story_dir=str(story_dir))
    assert zip_path == str(out_dir / "my_story-v1.0.zip")
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert "my_story/story_config.json" in names
        assert "my_story/world.json" in names
        assert "my_story/story.py" in names
        assert "my_story/characters/npc.png" in names
        # llm cache is excluded by default
        assert "my_story/llm_cache.json" not in names
        saved_config = json.loads(zf.read("my_story/story_config.json"))
        assert saved_config["description"] == "A test story."
        assert saved_config["tags"] == ["test"]
        assert saved_config["contains_code"] is True
        assert saved_config["include_memories"] is False
        # npc memories are stripped by default
        world = json.loads(zf.read("my_story/world.json"))
        assert "memory" not in world["world"]["npcs"]["kobo"]


def test_export_story_with_memories_and_cache(tmp_path):
    story_dir = make_story_dir(tmp_path)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    zip_path = pack.export_story(FakeStory(make_config()), out_dir=str(out_dir),
                                include_memories=True, include_llm_cache=True,
                                story_dir=str(story_dir))
    with zipfile.ZipFile(zip_path) as zf:
        assert "my_story/llm_cache.json" in zf.namelist()
        saved_config = json.loads(zf.read("my_story/story_config.json"))
        assert saved_config["include_memories"] is True
        world = json.loads(zf.read("my_story/world.json"))
        assert world["world"]["npcs"]["kobo"]["memory"]["events"] == ["something happened"]


def test_export_sources_save_files_from_story_dir_not_cwd(tmp_path):
    # regression: the fresh save inside the pack copied story.py/resources from
    # the process working directory, so files from an unrelated folder could
    # leak into the pack (and flip the contains_code trust gate)
    story_dir = make_story_dir(tmp_path)
    (story_dir / 'story.py').unlink()   # the exported story itself has no code
    decoy_dir = tmp_path / "decoy"
    decoy_dir.mkdir()
    (decoy_dir / 'story.py').write_text("# decoy code\n")
    (decoy_dir / 'decoy.txt').write_text("decoy\n")
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    old_cwd = os.getcwd()
    os.chdir(decoy_dir)
    try:
        story = FakeStory(make_config())
        zip_path = pack.export_story(story, out_dir=str(out_dir), story_dir=str(story_dir))
    finally:
        os.chdir(old_cwd)
    # the fresh save was told to source its extra files from the story folder
    assert story.save_kwargs["source_dir"] == str(story_dir.resolve())
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        assert not any("decoy" in n for n in names)
        assert "my_story/story.py" not in names
        saved_config = json.loads(zf.read("my_story/story_config.json"))
        assert saved_config["contains_code"] is False


def test_install_pack_and_list_stories(tmp_path):
    story_dir = make_story_dir(tmp_path)
    zip_path = pack.export_story(FakeStory(make_config()), out_dir=str(tmp_path),
                                story_dir=str(story_dir))
    stories_dir = tmp_path / "installed"
    report = pack.install_pack(zip_path, stories_dir=str(stories_dir))
    assert report["installed"] is True
    assert report["error"] == ""
    assert report["name"] == "My Story"
    assert report["author"] == "test author"
    assert report["contains_code"] is True
    assert (stories_dir / "my_story" / "story_config.json").exists()
    assert (stories_dir / "my_story" / pack.PACK_MARKER).exists()
    stories = pack.list_stories(stories_dir=str(stories_dir))
    assert len(stories) == 1
    assert stories[0]["name"] == "My Story"
    assert stories[0]["contains_code"] is True


def test_install_pack_rejects_bad_pack(tmp_path):
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(str(bad), "w") as zf:
        zf.writestr("random/readme.txt", "hello")
    report = pack.install_pack(str(bad), stories_dir=str(tmp_path / "installed"))
    assert report["installed"] is False
    assert report["error"]


def test_install_pack_rejects_zip_slip(tmp_path):
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(str(evil), "w") as zf:
        zf.writestr("../evil.txt", "boom")
    report = pack.install_pack(str(evil), stories_dir=str(tmp_path / "installed"))
    assert report["installed"] is False
    assert "unsafe" in report["error"]


def test_install_pack_warns_on_min_version(tmp_path):
    story_dir = make_story_dir(tmp_path)
    (story_dir / 'story.py').unlink()
    config = make_config()
    config.llamatale_min_version = "999.0"
    zip_path = pack.export_story(FakeStory(config), out_dir=str(tmp_path), story_dir=str(story_dir))
    report = pack.install_pack(zip_path, stories_dir=str(tmp_path / "installed"))
    assert report["installed"] is True
    assert any("999.0" in w for w in report["warnings"])
    assert report["contains_code"] is False


def test_python_gate(tmp_path):
    from tale.driver_if import IFDriver
    from tale.errors import StoryConfigError
    story_dir = tmp_path / "packs" / "my-story"
    story_dir.mkdir(parents=True)
    (story_dir / "story.py").write_text("# code")
    (story_dir / "story_config.json").write_text(json.dumps({"author": "some author"}))
    driver = IFDriver(screen_delay=99, web=True, wizard_override=True)
    with mock.patch.object(pack, "default_stories_dir", return_value=tmp_path / "stories"):
        with pytest.raises(StoryConfigError, match="trust some author"):
            driver._check_python_gate(story_dir)
        driver.allow_python = True
        driver._check_python_gate(story_dir)
        driver.allow_python = False
        os.environ["LLAMATALE_ALLOW_PYTHON"] = "1"
        try:
            driver._check_python_gate(story_dir)
        finally:
            del os.environ["LLAMATALE_ALLOW_PYTHON"]
        # a world pack (no .py files) launches without the flag
        (story_dir / "story.py").unlink()
        driver._check_python_gate(story_dir)


def test_is_bundled_story(tmp_path):
    stories_dir = pack.default_stories_dir()
    assert pack.is_bundled_story(stories_dir / "prancingllama") is True
    assert pack.is_bundled_story("/tmp/somewhere/else") is False
    # an installed pack inside the stories dir is not bundled (marker file)
    installed = tmp_path / "stories" / "packed"
    installed.mkdir(parents=True)
    (installed / pack.PACK_MARKER).write_text("{}")
    with mock.patch.object(pack, "default_stories_dir", return_value=tmp_path / "stories"):
        assert pack.is_bundled_story(installed) is False
        (installed / pack.PACK_MARKER).unlink()
        assert pack.is_bundled_story(installed) is True
