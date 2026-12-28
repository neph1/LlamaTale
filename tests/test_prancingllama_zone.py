""" Structural tests for The Prancing Llama's dungeon entrance.

The story save/load round-trip requires every exit target to be part of the
zone's saved locations and every exit to have a reverse exit. The dungeon
entrance previously violated both: the same DungeonEntrance object was bound
to the cellar and the (unsaved) cave entrance placeholder while always
targeting the placeholder, so the save could not be loaded back.
"""
import os
import sys

import pytest

STORY_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "stories", "prancingllama"))


@pytest.fixture(scope="module")
def zone_module():
    sys.path.insert(0, STORY_DIR)
    try:
        import zones.prancingllama as zone_mod
        yield zone_mod
    finally:
        sys.path.remove(STORY_DIR)
        # purge the story's modules so they don't collide with other stories'
        # identically-named packages (zones, npcs) in later tests; namespace
        # packages have no __file__, so check __path__ as well
        for m in list(sys.modules.keys()):
            mod = sys.modules[m]
            paths = [getattr(mod, "__file__", None) or ""]
            paths.extend(getattr(mod, "__path__", None) or [])
            if any(p.startswith(STORY_DIR) for p in paths):
                del sys.modules[m]


class TestPrancingllamaDungeonEntrance():

    def test_dungeon_start_is_in_all_locations(self, zone_module):
        # locations not in all_locations are never added to the zone and
        # therefore never saved
        assert zone_module.dungeon_start in zone_module.all_locations

    def test_dungeon_entrance_is_a_proper_exit_pair(self, zone_module):
        cellar = zone_module.cellar
        cave = zone_module.dungeon_start
        down = [e for e in set(cellar.exits.values()) if e.target is cave]
        up = [e for e in set(cave.exits.values()) if e.target is cellar]
        assert down, "cellar must have an exit down to the cave entrance"
        assert up, "cave entrance must have a return exit up to the cellar"

    def test_all_exit_targets_are_saved_locations(self, zone_module):
        names = {loc.name for loc in zone_module.all_locations}
        for loc in zone_module.all_locations:
            for exit in set(loc.exits.values()):
                target = exit.target
                tname = getattr(target, "name", None)
                if tname:
                    assert tname in names, \
                        "exit from '%s' targets '%s' which is not in all_locations" % (loc.name, tname)
