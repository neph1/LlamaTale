
from typing import Tuple
from tale import zone
from tale.base import Exit
from tale.coord import Coord
from tale.dungeon.DungeonEntrance import DungeonEntrance
from tale.load_items import load_item
from tale.parse_utils import location_from_json, opposite_direction, _maybe_attach_trap


def _attach_saved_trap(mudobj, data: dict) -> None:
    """Attach a saved "trap" block to a rebuilt object. Traps that no longer
    validate are skipped with a warning instead of aborting the whole load
    (e.g. an OPEN trap saved on a Door exit that is rebuilt as a plain Exit)."""
    try:
        _maybe_attach_trap(mudobj, data)
    except ValueError as exc:
        print("warning: skipping trap that no longer validates on load: %s" % exc)


def parse_zone_locations(json_file: dict) -> Tuple[dict, dict, dict]:
    """Parse one zone's JSON into ``(zones, locations, temp_exits)`` without
    connecting any exits. Exit pairing is deferred to :func:`connect_zone_exits`
    so that exits may target locations parsed from *other* zones (cross-zone
    exits); callers loading multiple zones merge the returned dicts and connect
    once at the end."""
    locations = {}
    temp_exits = {}
    zones = {}
    zone1 = zone.Zone.from_json(json_file)
    zones[json_file['name']] = zone1
    for loc in json_file['locations']:
        name = loc['name']
        location = location_from_json(loc)
        if loc.get('world_location', None):
            location.world_location = Coord(loc['world_location'][0], loc['world_location'][1], loc['world_location'][2])
        locations[name] = location
        zone1.add_location(location)
        for loc_exit in loc.get('exits', []):
            # key by (target name, direction) so that multiple distinct exits
            # from one location to the same target (different directions) all
            # survive the load instead of overwriting each other
            key = (loc_exit['name'], loc_exit.get('direction', ''))
            temp_exits.setdefault(name, {})[key] = loc_exit

        if loc.get('items', None):
            for item in loc['items']:
                loaded_item = load_item(item)
                location.insert(loaded_item, None)
    return zones, locations, temp_exits


def connect_zone_exits(locations: dict, temp_exits: dict) -> list:
    """Pair up raw exit dicts collected by :func:`parse_zone_locations` and bind
    them. ``locations`` and ``temp_exits`` may span several zones (merged by the
    caller), which is what makes cross-zone exits loadable. Raises ValueError
    with a clear message when an exit references an unknown location or lacks a
    reverse exit, instead of a bare KeyError."""
    exits = []
    parsed_exits = []
    for from_name, exits_dict in temp_exits.items():
        from_loc = locations.get(from_name)
        if from_loc is None:
            raise ValueError("exit source location '%s' not found" % from_name)
        for (to_name, _key_direction), exit_to in exits_dict.items():
            to_loc = locations.get(to_name)
            if to_loc is None:
                raise ValueError("exit from '%s' targets unknown location '%s'" % (from_name, to_name))
            # find the reverse exit: prefer the one whose direction is the
            # opposite of this exit's direction, then a directionless one,
            # then any reverse exit to from_name (legacy saves may not mirror
            # directions exactly)
            reverse = temp_exits.get(to_name, {})
            direction = exit_to.get('direction', '')
            exit_from = None
            if direction:
                exit_from = reverse.get((from_name, opposite_direction(direction)))
            if exit_from is None:
                exit_from = reverse.get((from_name, ''))
            if exit_from is None:
                exit_from = next((e for (n, _d), e in reverse.items() if n == from_name), None)
            if exit_from is None:
                raise ValueError("exit from '%s' to '%s' has no reverse exit" % (from_name, to_name))
            if [exit_from, exit_to] in parsed_exits or [exit_to, exit_from] in parsed_exits:
                continue

            directions = [to_name]

            return_directions = [from_name]
            direction = exit_to.get('direction', '')
            return_direction = exit_from.get('direction', '')
            # doing opposite since exit_to has direction
            if direction or return_direction:
                directions.append(direction or opposite_direction(return_direction))
                return_directions.append(opposite_direction(direction) or return_direction)
            # multiple exits to the same target: the target-name alias is
            # already bound on the source location, so name this exit by its
            # direction only -- bind() would otherwise collide on the name
            if direction and to_name.lower() in from_loc.exits:
                directions = [direction]
            if return_direction and from_name.lower() in to_loc.exits:
                return_directions = [return_direction]

            if exit_to.get('type', '') == 'DungeonEntrance':
                exit1 = DungeonEntrance(directions=directions,
                                        target_location=to_loc,
                                        short_descr=exit_to['short_descr'],
                                        long_descr=exit_to['long_descr'],
                                        enter_msg=exit_to.get('enter_msg', 'You enter a dungeon.'))
                exits.append(exit1)
                exit1.bind(from_loc)
                _attach_saved_trap(exit1, exit_to)
                exit2 = Exit(directions=return_directions,
                             target_location=from_loc,
                             short_descr=exit_from['short_descr'],
                             long_descr=exit_from['long_descr'])
                exits.append(exit2)
                exit2.bind(to_loc)
                _attach_saved_trap(exit2, exit_from)

            else:
                exit1, exit2 = Exit.connect(from_loc=from_loc,
                                        directions=directions,
                                        short_descr=exit_to['short_descr'],
                                        long_descr=exit_to['long_descr'],
                                        to_loc=to_loc,
                                        return_short_descr=exit_from['short_descr'],
                                        return_long_descr=exit_from['long_descr'],
                                        return_directions=return_directions)
                exits.append((exit1, exit2))
                _attach_saved_trap(exit1, exit_to)
                _attach_saved_trap(exit2, exit_from)
            parsed_exits.append([exit_from, exit_to])
    return exits


def load_locations(json_file: dict) -> Tuple[dict, list]:
    """
        Loads locations from supplied json file and generates exits connecting them
        Returns dict of locations, list of exits

        Single-zone convenience wrapper. Stories spanning multiple zones should
        call :func:`parse_zone_locations` per zone and then
        :func:`connect_zone_exits` once with the merged results, so cross-zone
        exits resolve.
    """
    zones, locations, temp_exits = parse_zone_locations(json_file)
    exits = connect_zone_exits(locations, temp_exits)
    return zones, exits
