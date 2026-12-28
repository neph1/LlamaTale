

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
