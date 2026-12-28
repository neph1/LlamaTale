

from tale import parse_utils
from tale.dungeon.DungeonEntrance import DungeonEntrance
from tale.parse import parse_locations
import pytest


def _zone_json(name, locations):
    return {"name": name, "description": name + " description", "locations": locations}


def _loc_json(name, exits):
    return {"name": name, "descr": name + " description",
            "exits": [{"name": target, "direction": direction,
                       "short_descr": "to " + target, "long_descr": "to " + target}
                      for target, direction in exits]}


class TestParseLocations():

    def test_load_locations(self):
        room_json = parse_utils.load_json("tests/files/test_locations.json")
        zones, exits = parse_locations.load_locations(room_json)
        room_one = zones['test house'].get_location('test room')
        assert(room_one.name == 'test room')
        assert(room_one.description == 'test room description')
        room_two = zones['test house'].get_location('test room 2')
        assert(room_two.name == 'test room 2')
        assert(room_two.description == 'test room 2 description')
        assert(len(room_two.exits) == 2)
        assert(room_two.exits['north'].target == room_one)
        assert(room_two.exits['test room'].target == room_one)

        assert(exits[0].__repr__().startswith("(<base.Exit to 'test room 2'"))

    def test_load_locations_dungeon_entrance(self):
        room_json = parse_utils.load_json("tests/files/test_dungeon_entrance.json")
        zones, exits = parse_locations.load_locations(room_json)
        room_one = zones['test dungeon entrance'].get_location('test room')
        assert(room_one.name == 'test room')
        assert(room_one.description == 'test room description')
        room_two = zones['test dungeon entrance'].get_location('dungeon')

        assert(isinstance(exits[0], DungeonEntrance))
        assert(isinstance(exits[1], DungeonEntrance) == False)

    def test_cross_zone_exits_connect(self):
        # regression: load_locations paired exits within a single zone's JSON
        # only, so an exit targeting a location in another zone crashed the
        # load with a KeyError. Parsing is now two-phase: parse each zone,
        # then connect once across the merged locations.
        zone_a = _zone_json("zone a", [_loc_json("forest", [("meadow", "east")])])
        zone_b = _zone_json("zone b", [_loc_json("meadow", [("forest", "west")])])

        zones = {}
        locations = {}
        temp_exits = {}
        for zone_json in (zone_a, zone_b):
            parsed_zones, locs, exits = parse_locations.parse_zone_locations(zone_json)
            zones.update(parsed_zones)
            locations.update(locs)
            for from_name, exits_dict in exits.items():
                temp_exits.setdefault(from_name, {}).update(exits_dict)
        parse_locations.connect_zone_exits(locations, temp_exits)

        forest = zones["zone a"].get_location("forest")
        meadow = zones["zone b"].get_location("meadow")
        assert forest.exits["east"].target == meadow
        assert forest.exits["meadow"].target == meadow
        assert meadow.exits["west"].target == forest
        assert meadow.exits["forest"].target == forest

    def test_unknown_exit_target_raises_clear_error(self):
        zone_json = _zone_json("zone a", [_loc_json("forest", [("nowhere", "east")])])
        _zones, locations, temp_exits = parse_locations.parse_zone_locations(zone_json)
        with pytest.raises(ValueError, match="targets unknown location 'nowhere'"):
            parse_locations.connect_zone_exits(locations, temp_exits)

    def test_missing_reverse_exit_raises_clear_error(self):
        zone_json = _zone_json("zone a", [
            _loc_json("forest", [("meadow", "east")]),
            _loc_json("meadow", []),
        ])
        _zones, locations, temp_exits = parse_locations.parse_zone_locations(zone_json)
        with pytest.raises(ValueError, match="has no reverse exit"):
            parse_locations.connect_zone_exits(locations, temp_exits)


class TestExitSaveLoadFidelity():
    """Round-trip tests for exit serialization:
    save_locations -> parse_zone_locations + connect_zone_exits."""

    def _roundtrip(self, locations):
        from tale.base import Location  # noqa: F401
        saved = parse_utils.save_locations(locations)
        zone_json = _zone_json("Z", saved)
        zones, locs, temp_exits = parse_locations.parse_zone_locations(zone_json)
        parse_locations.connect_zone_exits(locs, temp_exits)
        return zones["Z"]

    def test_direction_named_exit_keeps_direction(self):
        # regression: direction-named exits (no aliases) serialized direction
        # '' and loaded back named after the target, silently losing the
        # direction ("go east" stopped working after a save/load cycle)
        from tale.base import Exit, Location
        a = Location("A", "a")
        b = Location("B", "b")
        a.add_exits([Exit(directions="east", target_location=b, short_descr="e")])
        b.add_exits([Exit(directions="west", target_location=a, short_descr="w")])
        zone = self._roundtrip([a, b])
        a2 = zone.get_location("A")
        assert "east" in a2.exits
        assert a2.exits["east"].target.name == "B"

    def test_two_direction_named_exits_to_same_target_both_survive(self):
        # regression: the save deduped exits by target name, collapsing
        # distinct exits that share a target into one
        from tale.base import Exit, Location
        a = Location("A", "a")
        b = Location("B", "b")
        a.add_exits([Exit(directions="east", target_location=b, short_descr="e"),
                     Exit(directions="northeast", target_location=b, short_descr="ne")])
        b.add_exits([Exit(directions="west", target_location=a, short_descr="w"),
                     Exit(directions="southwest", target_location=a, short_descr="sw")])
        zone = self._roundtrip([a, b])
        a2 = zone.get_location("A")
        distinct = set(a2.exits.values())
        assert len(distinct) == 2
        assert "east" in a2.exits and "northeast" in a2.exits
        assert all(e.target.name == "B" for e in distinct)

    def test_dungeon_entrance_type_roundtrips(self):
        # regression: save_locations never wrote the exit type, so a
        # DungeonEntrance loaded back as a plain Exit (no dungeon building)
        from tale.base import Exit, Location
        a = Location("A", "a")
        b = Location("B", "b")
        a.add_exits([DungeonEntrance(directions=["cave", "down"], target_location=b, short_descr="d")])
        b.add_exits([Exit(directions=["a", "up"], target_location=a, short_descr="u")])
        zone = self._roundtrip([a, b])
        a2 = zone.get_location("A")
        down = [e for e in set(a2.exits.values()) if e.target.name == "B"]
        assert len(down) == 1
        assert isinstance(down[0], DungeonEntrance)

    def test_target_named_exit_still_roundtrips(self):
        # the set_exits convention (named after the target, direction as
        # alias) must keep working unchanged
        from tale.base import Exit, Location
        a = Location("A", "a")
        b = Location("B", "b")
        a.add_exits([Exit(directions=["B", "east"], target_location=b, short_descr="e")])
        b.add_exits([Exit(directions=["A", "west"], target_location=a, short_descr="w")])
        zone = self._roundtrip([a, b])
        a2 = zone.get_location("A")
        b2 = zone.get_location("B")
        assert "east" in a2.exits and a2.exits["east"].target is b2
        assert "west" in b2.exits and b2.exits["west"].target is a2
