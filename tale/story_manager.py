"""
StoryManager - a single modification layer over a DynamicStory.

Both the MCP server (the agent) and the LLM path (via tale.llm.WorldBuilding)
route story modifications through this class. It exposes a JSON-friendly
mutation API: plain dicts in, dicts/bools out.

This module lives in the tale/ root (not tale/llm/) because it is about story
*state*, not about LLM generation, and it is the stable hook that the MCP
server depends on.

'Tale' mud driver, mudlib and interactive fiction framework
"""

import enum
import os
import random
import threading
import weakref
from typing import Optional

from tale import pubsub, mud_context
from tale.base import Item, Living, Location, Exit, Door
from tale.combat import lethality_guidance, parse_combat_type
from tale.effects import EffectRunner
from tale.errors import LocationIntegrityError
from tale.items.basic import Note
from tale.llm.LivingNpc import LivingNpc
from tale.llm.dynamic_story import DynamicStory
from tale.llm.responses.ActionResponse import ActionResponse
from tale.llm.schemas import ActionSchema
from tale.npc_defs import StationaryNpc
from tale.quest import quest_from_dict
from tale.story import GameMode, coerce_random_event_chance
from tale.story_context import StoryContext
from tale.zone import Zone

import tale.parse_utils as parse_utils
from tale import traps
from tale.load_items import load_item, load_items
from tale.traps import TrapState
from tale.mcp.validation import validate_zone, validate_location, validate_npc, validate_item
from tale.mcp.events import StoryEvents
from tale.scenario import STORY_EVENTS_TOPIC, StoryEvent

__all__ = ["StoryManager", "register", "current", "get"]


class _BeatEventListener(pubsub.Listener):
    """Forwards typed story events (the "story-events" pubsub topic) to the
    live story's beat context, which completes goal-beats from them. The
    context is resolved lazily on every event, so savegame loads that swap
    out ``story.config`` keep working."""

    def __init__(self, manager: "StoryManager") -> None:
        self._manager_ref = weakref.ref(manager)

    def pubsub_event(self, topicname, event) -> None:
        if topicname != STORY_EVENTS_TOPIC or not isinstance(event, StoryEvent):
            return
        manager = self._manager_ref()
        if manager is None:
            return
        context = manager._story.config.context
        if isinstance(context, StoryContext):
            context.on_story_event(event)


# --- module-level registry for in-process access ------------------------------

_current: Optional["StoryManager"] = None


def register(manager: "StoryManager") -> None:
    """Register the live StoryManager so in-process code can obtain it."""
    global _current
    _current = manager


def current() -> "StoryManager":
    """Return the live StoryManager (raises if none has been registered)."""
    if _current is None:
        raise RuntimeError("no StoryManager is registered; the driver has not created one yet")
    return _current


def get() -> "StoryManager":
    """Alias for :func:`current`."""
    return current()


# --- prompt templates ---------------------------------------------------------

_TEMPLATES_DIR = os.path.join(os.path.dirname(__file__), "llm", "prompt_templates")


def _read_template(filename: str) -> str:
    """Return the raw contents of a prompt template file.

    Templates live in ``tale/llm/prompt_templates``. Returns an empty string
    when the file is missing rather than raising, so a removed template degrades
    gracefully instead of crashing the tool.
    """
    path = os.path.join(_TEMPLATES_DIR, filename)
    try:
        with open(path, "r") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _coerce_enum_field(field: str, value: str, enum_type) -> enum.Enum:
    """Coerce a string to the enum type of a config field. Accepts the member
    name or value, case-insensitive, so JSON/MCP clients can set enum-typed
    fields (``money_type``, ``server_tick_method``, ``server_mode``) without
    poisoning the config with a plain string. Raises ValueError for unknown
    values."""
    for member in enum_type:
        if value.upper() == member.name or value.lower() == str(member.value).lower():
            return member
    raise ValueError("invalid value %r for config field %r (expected one of: %s)"
                     % (value, field, ", ".join(m.name for m in enum_type)))


class StoryManager:
    """Modification layer over a :class:`~tale.llm.dynamic_story.DynamicStory`.

    Wraps a DynamicStory and exposes a JSON-friendly mutation API. All state
    mutations are guarded by a lock so that calls arriving on other threads
    (for instance the MCP server's threads) are safe.
    """

    def __init__(self, story: DynamicStory, llm_util=None, driver=None) -> None:
        from tale.llm.dynamic_story import WorldInfo, Catalogue
        self._story = story
        # folder the story was last loaded from via load(); None when the story
        # came from the driver launch (then the process cwd is the story folder).
        # Used as the source folder for saves and story pack exports, so files
        # from an unrelated working directory cannot leak into them.
        self._story_dir: Optional[str] = None
        self._llm_util = llm_util
        self._driver = driver
        self._lock = threading.RLock()  # reentrant: beat effects run under set_beat's lock and call back into the manager
        # make sure the story has the live-world and catalogue objects it needs
        # (a bare DynamicStory creates them in __init__, but a reconstructed one
        # may not have them yet).
        if not hasattr(story, "_world") or story._world is None:
            story._world = WorldInfo()
        if not hasattr(story, "_catalogue") or story._catalogue is None:
            story._catalogue = Catalogue()
        # Stage 2: a manager-owned ring buffer of wiretap events, subscribed to
        # the live world's wiretap topics so an agent can poll what is happening.
        self._events = StoryEvents(maxlen=500)
        self._wiretap_topics = set()  # names of the wiretap topics we subscribed to
        self._subscribe_events()
        # typed story events drive beat goal completion (tale/scenario.py)
        self._beat_events = _BeatEventListener(self)
        pubsub.topic(STORY_EVENTS_TOPIC).subscribe(self._beat_events)
        # beat boundary effects (tale/effects.py) run through this manager; if the
        # story was initialized before this manager existed, run the pending ones now
        context = story.config.context
        if isinstance(context, StoryContext):
            context.effect_runner = EffectRunner(self, story_context=context)
            context.run_pending_effects()

    # -- helpers ----------------------------------------------------------------

    @property
    def story(self):
        """The wrapped DynamicStory."""
        return self._story

    # -- event polling (Stage 2) ------------------------------------------------
    # A manager-owned :class:`StoryEvents` listener is subscribed to the wiretap
    # pubsub topic of every known location, live NPC and connected player. It
    # buffers the structured messages the LLM reasons over (see
    # Location.tell / Living.tell), so an agent can poll what is happening in
    # the live world without touching base.py.

    def _subscribe_events(self) -> None:
        """(Re)subscribe the event listener to every known wiretap topic.

        Subscribes to the wiretap of every location in the live world, every
        live NPC in the world store, and (if a driver is present) every
        connected player. Re-subscribing is idempotent (a topic keeps a single
        weakref to the listener), so this is safe to call whenever new
        locations/NPCs appear.
        """
        for location in self._story._world._locations.values():
            tap = location.get_wiretap()
            tap.subscribe(self._events)
            self._wiretap_topics.add(tap.name)
        for npc in self._story.world.npcs.values():
            tap = npc.get_wiretap()
            tap.subscribe(self._events)
            self._wiretap_topics.add(tap.name)
        driver = self._driver
        if driver:
            for conn in driver.all_players.values():
                tap = conn.player.get_wiretap()
                tap.subscribe(self._events)
                self._wiretap_topics.add(tap.name)

    def poll_events(self, since: int = 0) -> list:
        """Wiretap events with ``index > since`` (newest last).

        Each event is ``{"index", "time", "kind", "source", "text"}`` where
        ``kind`` is ``"wiretap-location"`` or ``"wiretap-living"``. Poll with
        the highest ``index`` you have seen to avoid re-reading old events.

        Pending events on the subscribed wiretap topics are delivered first:
        ``Location.tell``/``Living.tell`` send store-and-forward, and without
        a driver tick loop calling ``pubsub.sync()`` they would never reach
        the listener (e.g. in the driver-less in-process MCP server). Only
        the wiretap topics are synced here -- never the ``driver-*`` topics,
        whose events may only be executed by the driver loop.
        """
        for name in list(self._wiretap_topics):
            tap = pubsub.all_topics.get(name)
            if tap is not None:
                tap.sync()
        return self._events.since(since)

    def reset_events(self) -> None:
        """Drop the buffered events and reset the cursor (fresh start)."""
        self._events = StoryEvents(maxlen=500)
        self._subscribe_events()

    # -- case-insensitive lookups ------------------------------------------------
    # Location names are stored with whatever case they were created with, but
    # the serialized form (save_locations) capitalizes them. To keep the API
    # stable across save/load and so an agent can use the names it sees in the
    # list/get tools, all lookups below are case-insensitive.

    def _zone(self, name: str):
        """Find a zone by name, case-insensitively."""
        if name in self._story._zones:
            return self._story._zones[name]
        lower = name.lower()
        for key, zone in self._story._zones.items():
            if key.lower() == lower:
                return zone
        return None

    def _zone_location(self, zone: str, name: str):
        """Find a location in a zone, case-insensitively. Returns (zone_obj, location)."""
        zone_obj = self._zone(zone)
        if not zone_obj:
            return None, None
        if name in zone_obj.locations:
            return zone_obj, zone_obj.locations[name]
        lower = name.lower()
        for key, loc in zone_obj.locations.items():
            if key.lower() == lower:
                return zone_obj, loc
        return zone_obj, None

    def _find_location(self, name: str):
        """Find a location in any zone, case-insensitively."""
        lower = name.lower()
        for zone in self._story._zones.values():
            for key, loc in zone.locations.items():
                if key.lower() == lower:
                    return loc
        return None

    def _location_dict(self, zone: str, name: str) -> dict:
        _zone_obj, location = self._zone_location(zone, name)
        if location is None:
            return {}
        info = parse_utils.save_locations([location])[0]
        # tuples are not JSON-friendly; serialize the coord as a list
        info['world_location'] = list(info['world_location'])
        return info

    # -- config -----------------------------------------------------------------

    def get_config(self) -> dict:
        """Return the story config as a JSON-friendly dict."""
        config = self._story.config
        context = config.context
        return dict(
            name=config.name,
            author=config.author,
            author_address=config.author_address,
            version=config.version,
            supported_modes=[m.name for m in config.supported_modes],
            player_name=config.player_name,
            player_gender=config.player_gender,
            player_race=config.player_race,
            player_money=config.player_money,
            money_type=config.money_type.name,
            server_tick_method=config.server_tick_method.name,
            server_tick_time=config.server_tick_time,
            gametime_to_realtime=config.gametime_to_realtime,
            max_wait_hours=config.max_wait_hours,
            display_gametime=config.display_gametime,
            startlocation_player=config.startlocation_player,
            startlocation_wizard=config.startlocation_wizard,
            savegames_enabled=config.savegames_enabled,
            show_exits_in_look=config.show_exits_in_look,
            context=context.to_json(),
            type=config.type,
            world_info=config.world_info,
            world_mood=config.world_mood,
            combat_type=config.combat_type,
            lethal=config.lethal,
            custom_resources=config.custom_resources,
            day_night=config.day_night,
            random_events=config.random_events,
            mud_host=config.mud_host,
            mud_port=config.mud_port,
            zones=list(config.zones),
        )

    def set_config(self, **fields) -> None:
        """Set the given config fields. ``supported_modes`` accepts a list of
        mode names; ``context`` accepts a base-story string. Enum-typed fields
        (``money_type``, ``server_tick_method``, ``server_mode``) accept the
        member name or value as a string, case-insensitive. When
        ``combat_type`` is given without ``lethal``, lethality defaults to the
        tone's ``lethal_by_default`` (True for free text), matching
        :func:`tale.parse_utils.load_story_config`."""
        with self._lock:
            config = self._story.config
            modes = fields.pop("supported_modes", None)
            if modes is not None:
                config.supported_modes = {GameMode(m) if isinstance(m, str) else m for m in modes}
            context = fields.pop("context", None)
            if context is not None:
                config.context = StoryContext(context) if isinstance(context, str) else context
            combat_type = fields.pop("combat_type", None)
            lethal = fields.pop("lethal", None)
            for key, value in fields.items():
                if hasattr(config, key):
                    current = getattr(config, key)
                    if isinstance(current, enum.Enum) and isinstance(value, str):
                        value = _coerce_enum_field(key, value, type(current))
                    if key == "random_events":
                        value = coerce_random_event_chance(value)
                    setattr(config, key, value)
            if combat_type is not None:
                ok, error = self._apply_combat_type(combat_type, lethal)
                if not ok:
                    raise ValueError(error)
            elif lethal is not None:
                if not isinstance(lethal, bool):
                    raise ValueError("lethal must be a boolean")
                config.lethal = lethal

    def get_combat_config(self) -> dict:
        """Return the combat settings as a JSON-friendly dict: ``combat_type``
        (named tone or free text), the ``lethal`` flag, the parsed CombatType
        name (``None`` for free text), and the ``lethality_guidance`` sentence
        used in combat prompts."""
        config = self._story.config
        parsed = parse_combat_type(config.combat_type)
        return {
            "combat_type": config.combat_type,
            "lethal": config.lethal,
            "combat_type_parsed": parsed.name if parsed else None,
            "lethality_guidance": lethality_guidance(config.combat_type, config.lethal),
        }

    def set_combat_type(self, combat_type: str, lethal: Optional[bool] = None) -> tuple:
        """Set the combat tone and lethality. ``combat_type`` is one of the
        named CombatType values (non-lethal, sparring, cartoony, historical,
        ultra-violent; matched case-insensitively) or any free-text tone. When
        ``lethal`` is omitted it defaults to the tone's ``lethal_by_default``
        (True for free text), matching :func:`tale.parse_utils.load_story_config`.

        Returns ``(success, error_message)``: ``(True, "")`` on success, or
        ``(False, "what went wrong")`` on failure.
        """
        with self._lock:
            return self._apply_combat_type(combat_type, lethal)

    def _apply_combat_type(self, combat_type, lethal) -> tuple:
        """Validate and apply combat_type/lethal. The caller must hold ``self._lock``."""
        if not isinstance(combat_type, str) or not combat_type.strip():
            return False, "combat_type must be a non-empty string"
        if lethal is not None and not isinstance(lethal, bool):
            return False, "lethal must be a boolean"
        config = self._story.config
        config.combat_type = combat_type.strip()
        if lethal is not None:
            config.lethal = lethal
        else:
            parsed = parse_combat_type(config.combat_type)
            config.lethal = parsed.lethal_by_default if parsed else True
        return True, ""

    # -- zones ------------------------------------------------------------------

    def add_zone(self, zone: dict) -> tuple:
        """Add a zone (given as a dict) to the story.

        Returns ``(success, error_message)``: ``(True, "")`` on success, or
        ``(False, "what went wrong")`` on failure.
        """
        with self._lock:
            z, error = validate_zone(zone)
            if error:
                return False, error
            if not self._story.add_zone(z):
                return False, f"zone '{z.name}' already exists"
            return True, ""

    def get_zone(self, name: str) -> dict:
        """Return the info dict for a zone (or an empty dict if not found)."""
        zone = self._zone(name)
        return zone.get_info() if zone else {}

    def list_zones(self) -> list:
        """Return info dicts for all zones."""
        return [z.get_info() for z in self._story._zones.values()]

    def remove_zone(self, name: str) -> bool:
        """Remove a zone by name."""
        with self._lock:
            zone = self._zone(name)
            if zone is None:
                return False
            del self._story._zones[zone.name]
            return True

    def link_zones(self, a: str, b: str, direction: str) -> bool:
        """Link zone ``a`` to zone ``b`` in ``direction`` (and back the other way)."""
        with self._lock:
            za = self._zone(a)
            zb = self._zone(b)
            if za is None or zb is None:
                return False
            direction = parse_utils.validate_direction(direction) or direction
            za.neighbors[direction] = zb
            zb.neighbors[parse_utils.opposite_direction(direction)] = za
            return True

    # -- locations --------------------------------------------------------------

    def add_location(self, location: dict, zone: str = '') -> tuple:
        """Add a location (given as a dict) to a zone.

        The dict needs at least a ``name`` and optionally ``descr``,
        ``short_descr``, ``world_location`` (a 3-tuple), ``indoors``,
        ``concealment``, ``items``, ``npcs`` and ``exits``. ``npcs`` are built
        like add_world_npc dicts and placed in the location; ``exits`` are bound
        like set_exits (missing targets are created). These fields are advertised
        by the location template and were previously silently ignored.

        By setting ``built`` to ``False`` in the dict, the location is 'open ended' and LlamaTale
        can generate new content and exits for it as a player enters. Consider doing this for
        'leaf' locations where you plan on the story to extend but haven't decided on yet.

        Returns ``(success, error_message)``: ``(True, "")`` on success, or
        ``(False, "what went wrong")`` on failure.
        """
        with self._lock:
            loc, error = validate_location(location)
            if error:
                return False, error
            npcs = []
            seen = set()
            for npc_dict in location.get('npcs', []):
                npc, npc_error = validate_npc(npc_dict, world_items=self._story.catalogue.get_items())
                if npc_error:
                    return False, npc_error
                # live NPCs are keyed by name; refuse duplicates up front so a
                # failed call adds nothing (same ghost-NPC class as spawn_npc)
                if npc.name in seen or self.get_npc(npc.name):
                    return False, f"a live npc named '{npc.name}' already exists"
                seen.add(npc.name)
                npcs.append(npc)
            if zone and self._zone(zone) is None:
                return False, f"zone '{zone}' not found"
            if not self._story.add_location(loc, zone):
                return False, f"location '{loc.name}' already exists"
            for npc in npcs:
                loc.insert(npc, None)
                self._story.world.add_npc(npc)
            if location.get('exits'):
                zone_name = zone or next(iter(self._story._zones), '')
                if not self.set_exits(zone_name, loc.name, location['exits']):
                    return False, f"failed to bind exits for location '{loc.name}'"
            self._subscribe_events()   # subscribe to the new location's wiretap
            return True, ""

    def get_location(self, zone: str, name: str) -> dict:
        """Return the serialized dict for a location."""
        return self._location_dict(zone, name)

    def list_locations(self, zone: str) -> list:
        """Return serialized dicts for all locations in a zone (or [] if the zone is missing)."""
        zone_obj = self._zone(zone)
        if not zone_obj:
            return []
        return parse_utils.save_locations(zone_obj.locations.values())

    def remove_location(self, zone: str, name: str) -> bool:
        """Remove a location from a zone (and from the live world)."""
        with self._lock:
            zone_obj, loc = self._zone_location(zone, name)
            if not zone_obj or loc is None:
                return False
            zone_obj.remove_location(loc.name)
            self._story._world._locations.pop(loc.name, None)
            self._story._world._grid.pop(loc.world_location.as_tuple(), None)
            return True

    def set_exits(self, zone: str, name: str, exits: list) -> bool:
        """Set exits on a location.

        Each exit is a dict with ``direction``, ``name`` (target location name)
        and optional ``short_descr``/``long_descr``. If the target location does
        not exist yet, a new (empty) location is created for it so the exit is
        always fully bound. Exits follow the same convention as the rest of the
        codebase (see ``parse_generated_exits``): an exit is named after the
        target location (with the direction as an alias), and the target gets a
        return exit in the opposite direction. This is also the format that
        ``save_locations``/``load_locations`` round-trip.
        """
        try:
            return self._set_exits(zone, name, exits)
        except LocationIntegrityError as exc:
            # e.g. a self-loop exit or a colliding exit alias: respond with a
            # warning instead of raising through the MCP tool
            print("warning: set_exits on '%s' in zone '%s' failed: %s" % (name, zone, exc))
            return False

    def _set_exits(self, zone: str, name: str, exits: list) -> bool:
        with self._lock:
            if self._zone(zone) is None:
                return False
            _zone_obj, location = self._zone_location(zone, name)
            if location is None:
                return False
            new_exits = []
            for exit in exits:
                direction = parse_utils.validate_direction(exit.get('direction', ''))
                if not direction:
                    continue
                target_name = exit.get('name')
                if not target_name:
                    continue
                if target_name.lower() in location.exits or direction in location.exits:
                    continue
                target = self._find_location(target_name)
                if target is None:
                    new_loc = Location(target_name)
                    new_loc.world_location = parse_utils.coordinates_from_direction(
                        location.world_location, direction)
                    new_loc.built = False
                    self._story.add_location(new_loc, zone)
                    target = new_loc
                short_descr = exit.get('short_descr', f"To the {direction} you see {target_name}.")
                long_descr = exit.get('long_descr', short_descr)
                new_exits.append(Exit(directions=[target.name, direction], target_location=target,
                                      short_descr=short_descr, long_descr=long_descr))
                # give the target a return exit in the opposite direction, if it doesn't have one yet
                opposite = parse_utils.opposite_direction(direction)
                if opposite and location.name not in target.exits and opposite not in target.exits:
                    target.add_exits([Exit(directions=[location.name, opposite], target_location=location,
                                           short_descr=f"To the {opposite} you see {location.name}.")])
            if new_exits:
                location.add_exits(new_exits)
                self._subscribe_events()   # new target locations were created above
            return True

    # -- prompt templates (raw file contents from tale/llm/prompt_templates) ----

    def npc_template(self) -> str:
        """Return the NPC template from prompt_templates/NPC_TEMPLATE.txt."""
        return _read_template("NPC_TEMPLATE.txt")

    def item_template(self) -> str:
        """Return the item template from prompt_templates/ITEM_TEMPLATE.txt."""
        return _read_template("ITEM_TEMPLATE.txt")

    def creature_template(self) -> str:
        """Return the creature template from prompt_templates/CREATURE_TEMPLATE.txt."""
        return _read_template("CREATURE_TEMPLATE.txt")

    def zone_template(self) -> str:
        """Return the zone template from prompt_templates/ZONE_TEMPLATE.txt."""
        return _read_template("ZONE_TEMPLATE.txt")

    def location_template(self) -> str:
        """Return the location template from prompt_templates/LOCATION_TEMPLATE.txt."""
        return _read_template("LOCATION_TEMPLATE.txt")

    def add_item(self, item: dict) -> bool:
        """Add a world item to the catalogue (as a dict)."""
        with self._lock:
            return self._story.catalogue.add_item(item)

    def add_creature(self, creature: dict) -> bool:
        """Add a world creature to the catalogue (as a dict)."""
        with self._lock:
            return self._story.catalogue.add_creature(creature)

    def list_items(self) -> list:
        """Return all catalogue items as dicts."""
        return list(self._story.catalogue.get_items())

    def list_creatures(self) -> list:
        """Return all catalogue creatures as dicts."""
        return list(self._story.catalogue.get_creatures())

    def remove_item(self, name: str) -> bool:
        """Remove an item from the catalogue by name."""
        with self._lock:
            items = self._story.catalogue._items
            for i, item in enumerate(items):
                if item.get('name') == name:
                    del items[i]
                    return True
            return False

    def remove_creature(self, name: str) -> bool:
        """Remove a creature from the catalogue by name."""
        with self._lock:
            creatures = self._story.catalogue._creatures
            for i, creature in enumerate(creatures):
                if creature.get('name') == name:
                    del creatures[i]
                    return True
            return False

    # -- world contents (live objects) ------------------------------------------

    def spawn_npc(self, creature_name: str, zone: str, location_name: str) -> bool:
        """Spawn a live NPC (from the catalogue) in a location.

        Returns False when a live NPC with the same name already exists:
        names are the identity of live NPCs (world.add_npc refuses duplicate
        registrations), and spawning one anyway would leave an unregistered
        ghost NPC in the location."""
        with self._lock:
            creature = self._story.catalogue.get_creature(creature_name)
            if not creature:
                return False
            _zone_obj, location = self._zone_location(zone, location_name)
            if location is None:
                return False
            npcs = parse_utils.load_npcs([creature], world_items=self._story.catalogue.get_items())
            npc = next(iter(npcs.values()))
            if not self._story.world.add_npc(npc):
                return False
            location.insert(npc, None)
            self._subscribe_events()   # subscribe to the new NPC's wiretap
            return True

    def spawn_item(self, item_name: str, zone: str, location_name: str) -> bool:
        """Spawn a live item (from the catalogue) in a location."""
        with self._lock:
            item = self._story.catalogue.get_item(item_name)
            if not item:
                return False
            _zone_obj, location = self._zone_location(zone, location_name)
            if location is None:
                return False
            loaded = load_item(item)
            location.insert(loaded, None)
            self._story.world.add_item(loaded)
            return True

    def list_world_npcs(self) -> dict:
        """Return all live NPCs in the world as a dict keyed by name."""
        npcs = parse_utils.save_npcs(self._story.world.npcs.values())
        return {info['name']: info for info in npcs.values()}

    def list_world_items(self) -> list:
        """Return all live items found in world locations as dicts."""
        items = []
        for location in self._story.world._locations.values():
            items.extend(parse_utils.save_items(location.items))
        return items

    # -- world live-object store (real Living/Item objects, not catalogue dicts) --
    # The WorldInfo object holds real Living/Item objects (with stats, inventory,
    # etc.), unlike the Catalogue which holds plain dicts. These methods let an
    # agent populate that live store directly, which is about *preparing* a story
    # before it is played rather than mutating a running one. The objects are not
    # inserted into a location (use spawn_npc/spawn_item for that).

    def add_world_npc(self, npc: dict) -> tuple:
        """Add a live NPC (given as a dict) to the world's live-object store.

        Creates a real Living object (unlike the catalogue's plain dicts) and
        adds it to the world store without inserting it into a location.

        Returns ``(success, error_message)``: ``(True, "")`` on success, or
        ``(False, "what went wrong")`` on failure.
        """
        with self._lock:
            npc_obj, error = validate_npc(npc, world_items=self._story.catalogue.get_items())
            if error:
                return False, error
            if not self._story.world.add_npc(npc_obj):
                return False, f"npc '{npc_obj.name}' already exists"
            self._subscribe_events()   # subscribe to the new NPC's wiretap
            return True, ""

    def add_world_item(self, item: dict) -> tuple:
        """Add a live item (given as a dict) to the world's live-object store.

        Creates a real Item object (unlike the catalogue's plain dicts) and adds
        it to the world store without inserting it into a location.

        Returns ``(success, error_message)``: ``(True, "")`` on success, or
        ``(False, "what went wrong")`` on failure.
        """
        with self._lock:
            item_obj, error = validate_item(item)
            if error:
                return False, error
            if not self._story.world.add_item(item_obj):
                return False, f"item '{item_obj.name}' already exists"
            return True, ""

    def get_world_npc(self, name: str) -> dict:
        """Return the serialized dict for a live NPC in the world's store (or an
        empty dict if not found)."""
        try:
            npc = self._story.world.get_npc(name)
        except KeyError:
            return {}
        npcs = parse_utils.save_npcs([npc])
        return next(iter(npcs.values()))

    def get_world_item(self, name: str) -> dict:
        """Return the serialized dict for a live item in the world's store (or an
        empty dict if not found)."""
        try:
            item = self._story.world.get_item(name)
        except KeyError:
            return {}
        items = parse_utils.save_items([item])
        return items[0]

    # -- live state reads (Stage 1) --------------------------------------------
    # Read-only views of the *live* world (players, NPCs, locations, story
    # progress, and a world map). These follow the existing read convention:
    # no lock, JSON-friendly dicts/lists out. They mirror the structured state
    # the LLM reasons over (see tale.llm.contexts.ActionContext) so an agent's
    # decisions stay coherent with the narrative.

    def _location_zone_name(self, location) -> dict:
        """Map a live Location to ``{"zone": zone_name, "name": location_name}``
        (or an empty dict for a None location)."""
        if location is None:
            return {}
        zone = self._story.find_zone(location.name)
        return {"zone": zone.name, "name": location.name} if zone else {"zone": None, "name": location.name}

    def _stats_dict(self, stats) -> dict:
        """JSON-friendly dict of the numeric attributes of a :class:`Stats`."""
        return {
            "level": stats.level,
            "hp": stats.hp,
            "max_hp": stats.max_hp,
            "xp": stats.xp,
            "ac": stats.ac,
            "wc": stats.wc,
            "race": stats.race,
            "gender": stats.gender,
            "strength": stats.strength,
            "dexterity": stats.dexterity,
            "perception": stats.perception,
            "intelligence": stats.intelligence,
        }

    def _player_names(self) -> set:
        """The set of player names connected via the driver (empty if no driver)."""
        driver = self._driver
        if not driver:
            return set()
        return {conn.player.name for conn in driver.all_players.values()}

    def list_players(self) -> list:
        """[{name, location:{zone,name}|None, hp:int, alive:bool, idle_time:float}]

        One entry per connected player. Returns an empty list when there is no
        driver. Note: combat is transient (a single round via ``start_attack``),
        so there is no persistent ``in_combat`` flag to expose.
        """
        players = []
        driver = self._driver
        if not driver:
            return players
        for conn in driver.all_players.values():
            player = conn.player
            players.append({
                "name": player.name,
                "location": self._location_zone_name(player.location),
                "hp": player.stats.hp,
                "alive": player.alive,
                "idle_time": getattr(player, "idle_time", 0.0),
            })
        return players

    def get_player(self, name: str) -> dict:
        """Full player state (case-insensitive name lookup): name, title,
        location, inventory, stats, hp, alive, idle_time. Returns an empty dict
        if the player is not found or there is no driver."""
        driver = self._driver
        if not driver:
            return {}
        lower = name.lower()
        for conn in driver.all_players.values():
            player = conn.player
            if player.name.lower() == lower:
                return {
                    "name": player.name,
                    "title": player.title,
                    "location": self._location_zone_name(player.location),
                    "inventory": sorted(item.name for item in player.inventory),
                    "stats": self._stats_dict(player.stats),
                    "hp": player.stats.hp,
                    "alive": player.alive,
                    "idle_time": getattr(player, "idle_time", 0.0),
                }
        return {}

    def get_npc(self, name: str) -> dict:
        """Full state of a live NPC in the world's store (or an empty dict if
        not found): name, title, short_description, description,
        location:{zone,name}, alive, visible, hidden, goal, level, stats,
        action_history, planned_actions."""
        try:
            npc = self._story.world.get_npc(name)
        except KeyError:
            return {}
        return {
            "name": npc.name,
            "title": npc.title,
            "short_description": npc.short_description,
            "description": npc.description,
            "location": self._location_zone_name(npc.location),
            "alive": npc.alive,
            "visible": npc.visible,
            "hidden": npc.hidden,
            "goal": getattr(npc, "goal", None),
            "level": npc.stats.level,
            "stats": self._stats_dict(npc.stats),
            "action_history": getattr(npc, "action_history", []),
            "planned_actions": getattr(npc, "planned_actions", []),
        }

    def get_location_live(self, zone: str, name: str) -> dict:
        """The structured live state of a location (mirrors ActionContext):
        name, description, short_descr, indoors, world_location:[x,y,z],
        exits:{direction: target_name},
        livings:[{name, short_descr, alive, visible, hidden, is_player}],
        items:[{name, look_description, visible}]. Returns an empty dict if the
        location is not found."""
        _zone_obj, location = self._zone_location(zone, name)
        if location is None:
            return {}
        player_names = self._player_names()
        livings = []
        for living in location.livings:
            livings.append({
                "name": living.name,
                "short_descr": living.short_description,
                "alive": living.alive,
                "visible": living.visible,
                "hidden": living.hidden,
                "is_player": living.name in player_names,
            })
        items = []
        for item in location.items:
            items.append({
                "name": item.name,
                "look_description": item.look_description,
                "visible": item.visible,
            })
        world_location = location.world_location
        neighbors = self._story.neighbors_for_location(location)
        neighbor_info = {}
        for direction, neighbor in neighbors.items():
            neighbor_zone = self._story.find_zone(neighbor.name)
            neighbor_info[direction] = {
                "zone": neighbor_zone.name if neighbor_zone else "",
                "name": neighbor.name,
            }
        return {
            "name": location.name,
            "description": location.description,
            "short_descr": location.short_description,
            "indoors": location.indoors,
            "world_location": list(world_location.as_tuple()) if world_location else [0, 0, 0],
            "exits": {direction: exit.target.name
                      for exit in set(location.exits.values())
                      for direction in (exit.aliases or {exit.name})},
            "livings": livings,
            "items": items,
            "neighbors": neighbor_info,
        }

    def get_story_state(self) -> dict:
        """The story's narrative state: story (the context string rendered from
        beats), beats (id, description, status, match, goals per beat), progress,
        length, name, type, world_info, world_mood, combat_type, lethal.
        current_section and past_sections are kept as derived legacy fields
        (active/completed beat descriptions)."""
        config = self._story.config
        context = config.context
        if isinstance(context, StoryContext):
            active = context.active_beat()
            return {
                "story": context.to_context_with_past(),
                "beats": [beat.to_json() for beat in context.beats],
                "current_section": active.description if active else "",
                "past_sections": [beat.description for beat in context.completed_beats()],
                "progress": context.progress,
                "length": context.length,
                "name": config.name,
                "type": config.type,
                "world_info": config.world_info,
                "world_mood": config.world_mood,
                "combat_type": config.combat_type,
                "lethal": config.lethal,
            }
        # the context may be a bare base-story string (not yet a StoryContext)
        return {
            "story": context if isinstance(context, str) else str(context),
            "beats": [],
            "current_section": "",
            "past_sections": [],
            "progress": 0.0,
            "length": 0.0,
            "name": config.name,
            "type": config.type,
            "world_info": config.world_info,
            "world_mood": config.world_mood,
            "combat_type": config.combat_type,
            "lethal": config.lethal,
        }

    def get_world_map(self) -> dict:
        """{zone_name: {location_name: {indoors, npc_count, item_count,
        exits:[directions]}}} - a compact map of the whole world.

        Exits are listed once per exit by their direction aliases (an exit
        whose only direction is its name lists that name); previously the raw
        exits-dict keys were listed, which included the target-name alias of
        every exit alongside its direction."""
        result = {}
        for zone_name, zone in self._story._zones.items():
            locations = {}
            for loc_name, location in zone.locations.items():
                locations[loc_name] = {
                    "indoors": location.indoors,
                    "npc_count": len(location.livings),
                    "item_count": len(location.items),
                    "exits": sorted({direction
                                     for exit in set(location.exits.values())
                                     for direction in (exit.aliases or {exit.name})}),
                }
            result[zone_name] = locations
        return result

    # -- story progression ------------------------------------------------------

    def set_story_context(self, base_story: str) -> None:
        """Set the base plot of the story context."""
        with self._lock:
            context = StoryContext(base_story)
            context.effect_runner = EffectRunner(self, story_context=context)
            self._story.config.context = context

    def set_beat(self, beat_id: str, description: str = "") -> Optional[dict]:
        """Set the active story beat by id. If no beat with that id exists, a
        new beat with the given description is added and selected. The
        previously active beat is marked completed. Returns the beat as a dict
        ({id, description, status}), or None if the story has no beat context."""
        with self._lock:
            context = self._story.config.context
            if not isinstance(context, StoryContext):
                return None
            return context.set_beat(beat_id, description).to_json()

    def set_start_location(self, zone: str, name: str) -> None:
        """Set the player/wizard start location to ``zone.name``.

        Uses the location's stored name (case as created) so the driver's
        start-location lookup finds it after a save/load round-trip.
        Warns (but still sets) when the location does not exist yet -- it may
        be created later, so this is not treated as an error.
        """
        with self._lock:
            _zone_obj, location = self._zone_location(zone, name)
            if location is None:
                print("warning: start location '%s.%s' not found; setting it anyway" % (zone, name))
            location_name = location.name if location else name
            location = f"{zone}.{location_name}"
            self._story.config.startlocation_player = location
            self._story.config.startlocation_wizard = location

    # -- persistence ------------------------------------------------------------

    def save(self, path: str) -> None:
        """Save the story to disk (see :meth:`DynamicStory.save`).

        This API is used by the MCP server, so absolute paths are allowed;
        they are still validated by ``DynamicStory.save``.
        """
        self._story.save(path, allow_absolute=True, source_dir=self._story_dir)

    def export_story(self, out_dir: Optional[str] = None, description: str = "",
                     tags: Optional[list] = None, include_memories: bool = False,
                     include_llm_cache: bool = False) -> str:
        """Export the current story as a shareable story pack zip and return the
        zip path (see :func:`tale.pack.export_story`). The pack is built from the
        folder the story was loaded from (or the process cwd when the driver
        launched the story), never from an unrelated working directory."""
        from tale import pack
        with self._lock:
            return pack.export_story(self._story, out_dir=out_dir, description=description, tags=tags,
                                     include_memories=include_memories, include_llm_cache=include_llm_cache,
                                     story_dir=self._story_dir)

    def load(self, path: str) -> None:
        """Load a story from a saved directory, replacing the current state.

        Reads ``world.json``, ``story_config.json`` and (if present) ``llm_cache.json``
        from ``path`` and rebuilds the story's zones, locations, catalogue, live
        NPCs/items and spawners in place. Raises ValueError with a clear message
        when ``path`` does not contain a saved story (previously this surfaced
        as a cryptic KeyError from the silent empty-dict load_json), or when the
        saved data is invalid; a failed load leaves the current state untouched.
        """
        if not (os.path.isfile(os.path.join(path, 'world.json'))
                and os.path.isfile(os.path.join(path, 'story_config.json'))):
            raise ValueError("no saved story found at '%s' (expected world.json and story_config.json)" % path)
        with self._lock:
            world = parse_utils.load_json(os.path.join(path, 'world.json'))
            config = parse_utils.load_story_config(parse_utils.load_json(os.path.join(path, 'story_config.json')))

            # snapshot the current state so a failed load leaves it untouched
            previous = (self._story._zones, self._story._world,
                        self._story._catalogue, self._story.config)
            try:
                self._load_world(world, config, path)
            except Exception as exc:
                self._story._zones, self._story._world, \
                    self._story._catalogue, self._story.config = previous
                raise ValueError("failed to load story from '%s': %s" % (path, exc)) from exc
            self._story_dir = os.path.abspath(path)

    def _load_world(self, world: dict, config, path: str) -> None:
        """Rebuild the story state in place from parsed world/config dicts.

        Resets zones/world/catalogue/config first, so any exception leaves the
        story partially rebuilt; :meth:`load` snapshots the previous state and
        rolls back around this call."""
        from tale.llm.dynamic_story import WorldInfo, Catalogue, load_authored_beats
        from tale.parse import parse_locations
        import tale.llm.llm_cache as llm_cache

        # reset state and rebuild from the saved files
        self._story._zones = dict()
        self._story._world = WorldInfo()
        self._story._catalogue = Catalogue()
        self._story.config = config

        # parse all zones first, then connect exits once across the merged
        # locations, so exits may target locations in other zones
        parsed_zones = {}
        all_locations = {}
        all_temp_exits = {}
        for zone_json in world.get('zones', {}).values():
            zones, locations, temp_exits = parse_locations.parse_zone_locations(zone_json)
            parsed_zones.update(zones)
            all_locations.update(locations)
            for from_name, exits_dict in temp_exits.items():
                all_temp_exits.setdefault(from_name, {}).update(exits_dict)
        parse_locations.connect_zone_exits(all_locations, all_temp_exits)
        for zname, z in parsed_zones.items():
            self._story.add_zone(z)
            for loc in z.locations.values():
                self._story.add_location(loc, zname)

        catalogue = world.get('catalogue', {})
        if catalogue.get('creatures'):
            self._story._catalogue._creatures = catalogue['creatures']
        if catalogue.get('items'):
            self._story._catalogue._items = catalogue['items']

        worldinfo = world.get('world', {})
        if worldinfo.get('items'):
            self._story._world.items = load_items(worldinfo['items'].values(), self._story.locations)
        if worldinfo.get('npcs'):
            self._story._world.npcs = parse_utils.load_npcs(
                worldinfo['npcs'].values(), locations=self._story.locations,
                world_items=self._story.catalogue.get_items())
        # WorldInfo.to_json() saves mob spawners under 'mob_spawners';
        # some older files (and JsonStory) use 'spawners'
        mob_spawners = worldinfo.get('mob_spawners') or worldinfo.get('spawners')
        if mob_spawners:
            self._story._world.mob_spawners = parse_utils.load_mob_spawners(
                mob_spawners, self._story.locations,
                self._story.catalogue.get_creatures(), self._story.catalogue.get_items())
        if worldinfo.get('item_spawners'):
            self._story._world.item_spawners = parse_utils.load_item_spawners(
                worldinfo['item_spawners'], self._story._zones, self._story.catalogue.get_items())

        llm_cache_path = os.path.join(path, 'llm_cache.json')
        if os.path.exists(llm_cache_path):
            llm_cache.load(parse_utils.load_json(llm_cache_path))
        self._subscribe_events()   # the world was rebuilt; subscribe to its wiretaps

        # install the authored beats only now that the world is rebuilt, so
        # beat-boundary effects run against the new world (not the stale
        # one); wire the runner and flush any effects that stayed pending
        load_authored_beats(config)
        if isinstance(config.context, StoryContext):
            config.context.effect_runner = EffectRunner(self, story_context=config.context)
            config.context.run_pending_effects()

    # -- LLM-backed generation (optional; delegates to WorldBuilding, then
    #    applies the result to the story via the mutation API above) -----------

    def generate_world_items(self, count: int = 7) -> list:
        """Generate world items via the LLM, add them to the catalogue, and
        return them as dicts."""
        if not self._llm_util:
            raise RuntimeError("generate_world_items requires an llm_util")
        response = self._llm_util.generate_world_items(count=count)
        if not getattr(response, 'valid', False):
            return []
        items = list(response.items)
        with self._lock:
            for item in items:
                self._story.catalogue.add_item(item)
        return items

    def generate_world_creatures(self, count: int = 5) -> list:
        """Generate world creatures via the LLM, add them to the catalogue, and
        return them as dicts."""
        if not self._llm_util:
            raise RuntimeError("generate_world_creatures requires an llm_util")
        response = self._llm_util.generate_world_creatures(count=count)
        if not getattr(response, 'valid', False):
            return []
        creatures = list(response.creatures)
        with self._lock:
            for creature in creatures:
                self._story.catalogue.add_creature(creature)
        return creatures

    def generate_start_zone(self, location_desc: str) -> dict:
        """Generate a starting zone via the LLM, add it to the story, and return
        it as an info dict (or an empty dict if generation failed)."""
        if not self._llm_util:
            raise RuntimeError("generate_start_zone requires an llm_util")
        story = self._story
        world_info = {
            'world_description': story.config.world_info,
            'world_mood': story.config.world_mood,
            'world_items': list(story.catalogue.get_items()),
            'world_creatures': list(story.catalogue.get_creatures()),
        }
        zone = self._llm_util.generate_start_zone(
            location_desc=location_desc,
            story_type=story.config.type,
            story_context=story.config.context,
            world_info=world_info,
        )
        if zone is None:
            return {}
        with self._lock:
            self._story.add_zone(zone)
            for loc in zone.locations.values():
                self._story.add_location(loc, zone.name)
        return zone.get_info()

    def generate_location(self, zone: str, name: str, exit_name: str) -> dict:
        """Generate a location (via the LLM) adjacent to the existing location
        ``zone.name``, and apply the result to the story.

        Returns the serialized source location dict (with its new exits), or an
        empty dict if the location was not found or generation failed.
        """
        if not self._llm_util:
            raise RuntimeError("generate_location requires an llm_util")
        zone_obj, location = self._zone_location(zone, name)
        if location is None:
            return {}
        with self._lock:
            zone_info = zone_obj.get_info()
            neighbors = self._story.neighbors_for_location(location)
            response, _spawner = self._llm_util.build_location(
                location, exit_name, zone_info,
                neighbors=neighbors, zone=zone_obj,
            )
            if not getattr(response, 'valid', False):
                return {}
            for new_loc in response.new_locations:
                self._story.add_location(new_loc, zone)
            location.add_exits(response.exits)
            for npc in response.npcs:
                self._story.world.add_npc(npc)
            return self._location_dict(zone, location.name)

    # -- live mutations (Stage 3) -----------------------------------------------
    # These mutate the *running* story (descriptions, exits, NPC movement and
    # actions). All are guarded by the manager lock, reuse the case-insensitive
    # lookups above, and re-subscribe the event listener when new wiretap
    # topics (locations/NPCs) appear. The MCP wrappers convert any
    # (success, error) tuple into the JSON {"success", "error"} dict.

    def _find_living(self, name: str):
        """Find a live living (NPC or player) by name, case-insensitively.

        Checks the world NPC store first (by name, then by title or alias),
        then (if a driver is present) the connected players. Returns the
        Living object or None.
        """
        try:
            return self._story.world.get_npc(name)
        except KeyError:
            pass
        lower = name.lower()
        for npc in self._story.world.npcs.values():
            if npc.title.lower() == lower or lower in npc.aliases:
                return npc
        driver = self._driver
        if driver:
            for conn in driver.all_players.values():
                player = conn.player
                if player.name.lower() == lower or player.title.lower() == lower or lower in player.aliases:
                    return player
        return None

    def _location_exit(self, location, direction: str):
        """Find an exit on ``location`` by direction (case-insensitive),
        checking the direction and all of its aliases."""
        if direction in location.exits:
            return location.exits[direction]
        lower = direction.lower()
        for name, exit in location.exits.items():
            if name.lower() == lower or any(alias.lower() == lower for alias in exit.aliases):
                return exit
        return None

    def set_location_description(self, zone: str, name: str, description: str,
                                 short_descr: str = '') -> tuple:
        """Set the description (and optionally short description) of a live
        location. Returns ``(success, error_message)``."""
        with self._lock:
            if self._zone(zone) is None:
                return False, f"zone '{zone}' not found"
            _zone_obj, location = self._zone_location(zone, name)
            if location is None:
                return False, f"location '{name}' not found in zone '{zone}'"
            location.description = description
            if short_descr:
                location.short_description = short_descr
            return True, ""

    def add_exit(self, zone: str, name: str, direction: str, target: str,
                 short_descr: str = '') -> tuple:
        """Add a single exit from ``zone.name`` in ``direction`` to ``target``.

        If the target location does not exist yet, a new (empty) location is
        created for it (following the ``set_exits`` convention): the exit is
        named after the target (with the direction as an alias), and the target
        gets a return exit in the opposite direction. Returns
        ``(success, error_message)``.
        """
        with self._lock:
            if self._zone(zone) is None:
                return False, f"zone '{zone}' not found"
            _zone_obj, location = self._zone_location(zone, name)
            if location is None:
                return False, f"location '{name}' not found in zone '{zone}'"
            direction = parse_utils.validate_direction(direction) or direction
            if not target:
                return False, "target location name is required"
            if target.lower() in location.exits or direction in location.exits:
                return False, f"exit to '{target}' already exists in direction '{direction}'"
            target_loc = self._find_location(target)
            created = False
            if target_loc is None:
                target_loc = Location(target)
                target_loc.world_location = parse_utils.coordinates_from_direction(
                    location.world_location, direction)
                target_loc.built = False
                if not self._story.add_location(target_loc, zone):
                    return False, f"location '{target}' already exists"
                created = True
            short = short_descr or f"To the {direction} you see {target}."
            location.add_exits([Exit(directions=[target_loc.name, direction], target_location=target_loc,
                                     short_descr=short, long_descr=short)])
            opposite = parse_utils.opposite_direction(direction)
            if opposite and location.name not in target_loc.exits and opposite not in target_loc.exits:
                target_loc.add_exits([Exit(directions=[location.name, opposite], target_location=location,
                                           short_descr=f"To the {opposite} you see {location.name}.")])
            if created:
                self._subscribe_events()   # subscribe to the new location's wiretap
            return True, ""

    def remove_exit(self, zone: str, name: str, direction: str) -> tuple:
        """Remove an exit (and its target-name alias) from ``zone.name``.
        Returns ``(success, error_message)``."""
        with self._lock:
            if self._zone(zone) is None:
                return False, f"zone '{zone}' not found"
            _zone_obj, location = self._zone_location(zone, name)
            if location is None:
                return False, f"location '{name}' not found in zone '{zone}'"
            exit = self._location_exit(location, direction)
            if exit is None:
                return False, f"no exit in direction '{direction}' from '{name}'"
            for key in list(exit.names):
                if location.exits.get(key) is exit:
                    del location.exits[key]
            return True, ""

    def set_exit_state(self, zone: str, name: str, direction: str, open: bool) -> tuple:
        """Open or close an exit from ``zone.name`` in ``direction``.

        For a :class:`Door` this sets ``door.opened`` (and the linked door's
        ``opened``). For a plain :class:`Exit` (which is always open),
        ``open=False`` removes the exit and ``open=True`` re-adds it to the same
        target. Returns ``(success, error_message)``.
        """
        with self._lock:
            if self._zone(zone) is None:
                return False, f"zone '{zone}' not found"
            _zone_obj, location = self._zone_location(zone, name)
            if location is None:
                return False, f"location '{name}' not found in zone '{zone}'"
            exit = self._location_exit(location, direction)
            if exit is None:
                return False, f"no exit in direction '{direction}' from '{name}'"
            if isinstance(exit, Door):
                exit.opened = open
                if exit.linked_door:
                    exit.linked_door.opened = open
                return True, ""
            # plain Exit: it is always open, so 'close' = remove it
            if open:
                return True, ""   # nothing to do; it is already open
            target = exit.target
            for key in list(exit.names):
                if location.exits.get(key) is exit:
                    del location.exits[key]
            return True, ""

    def move_npc(self, name: str, zone: str, location_name: str) -> tuple:
        """Move a live NPC to ``zone.location_name``.

        The NPC is moved directly (transactionally) into the target location.
        Returns ``(success, error_message)``.
        """
        with self._lock:
            npc = self._find_living(name)
            if npc is None:
                return False, f"npc '{name}' not found"
            if self._zone(zone) is None:
                return False, f"zone '{zone}' not found"
            _zone_obj, target = self._zone_location(zone, location_name)
            if target is None:
                return False, f"location '{location_name}' not found in zone '{zone}'"
            npc.move(target, actor=npc)
            return True, ""

    def npc_say(self, name: str, text: str, target: str = '') -> tuple:
        """Make a live NPC say ``text`` to the room, or to a specific living
        if ``target`` is given (a living in the same location).
        Returns ``(success, error_message)``.
        """
        with self._lock:
            npc = self._find_living(name)
            if npc is None:
                return False, f"npc '{name}' not found"
            if not text:
                return False, "text is required"
            if target:
                living = self._find_living(target)
                if living is None:
                    return False, f"target '{target}' not found"
                if living.location is not npc.location:
                    return False, f"target '{target}' is not in the same location as '{name}'"
                npc.tell_others(text, target=living, evoke=False)
            else:
                npc.tell_others(text, evoke=False)
            return True, ""

    def npc_attack(self, name: str, target_name: str) -> tuple:
        """Make a live NPC attack another living (one combat round).
        Returns ``(success, error_message)``.
        """
        with self._lock:
            npc = self._find_living(name)
            if npc is None:
                return False, f"npc '{name}' not found"
            if not target_name:
                return False, "target_name is required"
            target = self._find_living(target_name)
            if target is None:
                return False, f"target '{target_name}' not found"
            if mud_context.driver is None:
                return False, "combat requires a running driver (none is installed in this process)"
            npc.start_attack(target)
            return True, ""

    def npc_do(self, name: str, action: dict) -> tuple:
        """Force a live NPC to perform a specific action (say/move/take/give/
        attack/wear/hide/search) by building an :class:`ActionResponse` from
        ``action`` and running it through :meth:`LivingNpc._parse_action`.

        ``action`` may contain ``goal``, ``thoughts``, ``text``, ``action``,
        ``target`` and ``item``. Returns ``(success, error_message)``.
        """
        with self._lock:
            npc = self._find_living(name)
            if npc is None:
                return False, f"npc '{name}' not found"
            if not isinstance(npc, LivingNpc):
                return False, f"npc '{name}' is not an LLM NPC (LivingNpc)"
            try:
                response = ActionResponse(ActionSchema.model_validate(action or {}))
            except Exception:
                return False, "action dict needs an 'action' field"
            if not response.action:
                return False, "action dict needs an 'action' field"
            if response.action == 'take':
                # respond with a clear error instead of silently doing nothing
                # when the item is nowhere to be found (mirrors the executor's
                # own lookup: item or target, location only, not inventory)
                item_name = response.item or response.target
                if item_name and npc.search_item(item_name, include_inventory=False,
                                                 include_location=True) is None:
                    return False, f"item '{item_name}' not found in '{npc.location.name}'"
            npc._parse_action(response)
            return True, ""

    def set_npc_goal(self, name: str, goal: str) -> tuple:
        """Set the free-form goal of a live NPC.
        Returns ``(success, error_message)``.
        """
        with self._lock:
            npc = self._find_living(name)
            if npc is None:
                return False, f"npc '{name}' not found"
            npc.goal = goal
            return True, ""

    def set_npc_quest(self, name: str, quest: dict) -> tuple:
        """Attach a quest to a live NPC (by name).

        ``quest`` is a dict with 'type' ('give', 'talk' or 'kill') and
        'target'; 'name', 'reason', 'giver', 'reward' and 'status' are
        optional (see :func:`tale.quest.quest_from_dict`). A 'give' quest
        completes when the player gives the target item to that NPC. The
        quest persists in world.json on save. Returns
        ``(success, error_message)``.
        """
        with self._lock:
            npc = self._find_living(name)
            if npc is None:
                return False, f"npc '{name}' not found"
            if not isinstance(npc, LivingNpc):
                return False, f"npc '{name}' is not an LLM NPC (LivingNpc)"
            try:
                new_quest = quest_from_dict(quest or {}, default_giver=npc.name)
            except ValueError as exc:
                return False, str(exc)
            npc.quest = new_quest
            return True, ""

    # -- beat-effect support ------------------------------------------------------
    # These back the declarative scenario effects (tale/effects.py): add_item,
    # remove_item, remove_npc (spawn_npc / move_npc / set_goal above are reused
    # directly). They resolve "player" to the connected player and accept npc
    # and location names case-insensitively, like the rest of the live mutations.

    def _first_player(self):
        """The first connected player (the single player in IF mode), or None."""
        driver = self._driver
        if driver:
            for conn in driver.all_players.values():
                return conn.player
        return None

    def resolve_holder(self, name: str):
        """Resolve a holder name to a live object: ``"player"`` is the connected
        player, otherwise an npc/player name, otherwise a location name.
        Returns None when nothing matches."""
        if not name:
            return None
        if name.lower() == "player":
            return self._first_player()
        living = self._find_living(name)
        if living is not None:
            return living
        return self._find_location(name)

    def _build_item(self, item_name: str, item_def: dict = None):
        """Build a fresh item instance: from ``item_def`` if given, else from the
        catalogue template with that name (case-insensitive, like spawn_item),
        else a plain ad-hoc Item with that name."""
        if item_def is None:
            item_def = next((item for item in self._story.catalogue.get_items()
                             if item.get("name", "").lower() == item_name.lower()), None)
        if item_def is not None:
            return load_item(dict(item_def))
        return Item(item_name)

    def give_item(self, item_name: str, to: str = "player", item_def: dict = None) -> tuple:
        """Create an item (a catalogue template by name, an explicit item dict,
        or a plain ad-hoc item) and place it with ``to``: "player", an npc name,
        or a location name. Items placed in a location are also registered in the
        world store (like spawn_item). Returns ``(success, error_message)``."""
        with self._lock:
            holder = self.resolve_holder(to)
            if holder is None:
                return False, f"no player, npc or location named '{to}'"
            item = self._build_item(item_name, item_def)
            if isinstance(holder, Location):
                holder.insert(item, None)
                self._story.world.add_item(item)
            else:
                item.move(holder, actor=holder)
            return True, ""

    def remove_item_from(self, item_name: str, frm: str = "player") -> tuple:
        """Remove an item (by name, alias- or title-aware) from a holder's
        inventory or a location's items. ``frm`` is "player", an npc name, or a
        location name. Returns ``(success, error_message)``."""
        with self._lock:
            holder = self.resolve_holder(frm)
            if holder is None:
                return False, f"no player, npc or location named '{frm}'"
            collection = holder.inventory if isinstance(holder, Living) else holder.items
            item = Item.search_item(item_name, collection)
            if item is None:
                return False, f"no item '{item_name}' found with '{frm}'"
            if isinstance(holder, Living):
                holder.remove(item, holder)
            else:
                holder.remove(item, None)
            if self._story.world.items.get(item.name) is item:
                del self._story.world.items[item.name]
            return True, ""

    def remove_world_npc(self, name: str) -> tuple:
        """Remove a live NPC from its location and from the world store.
        Only world-store NPCs qualify; a connected player that happens to match
        the name is refused. Returns ``(success, error_message)``."""
        with self._lock:
            npc = self._find_living(name)
            if npc is None or self._story.world.npcs.get(npc.name) is not npc:
                return False, f"npc '{name}' not found"
            if npc.location is not None and npc in npc.location.livings:
                npc.location.remove(npc, None)
            self._story.world.npcs.pop(npc.name, None)
            return True, ""

    # -- traps -----------------------------------------------------------------

    def _find_trappable(self, zone: str, location_name: str, object_name: str):
        """Resolve a trappable object in a live location: the location itself
        (``object_name`` empty or 'room'/'location'/'here'), an item by name in
        the location, or an exit by direction/name. Returns ``(object, error)``."""
        if self._zone(zone) is None:
            return None, f"zone '{zone}' not found"
        _zone_obj, location = self._zone_location(zone, location_name)
        if location is None:
            return None, f"location '{location_name}' not found in zone '{zone}'"
        object_name = (object_name or '').strip().lower()
        if object_name in ('', 'room', 'location', 'here'):
            return location, ""
        item = Item.search_item(object_name, location.items)
        if item is not None:
            return item, ""
        exit = self._location_exit(location, object_name)
        if exit is not None:
            return exit, ""
        return None, f"object '{object_name}' not found in '{location_name}'"

    def add_trap(self, zone: str, location: str, object: str, trap: dict) -> tuple:
        """Attach a trap (given as a dict) to an object in a live location.

        ``object`` is 'room' (or empty) for the location itself, an item name
        in the location, or an exit direction. The trap dict is validated
        (level clamped 1..10, known effect, trigger valid for the object type),
        so malformed traps are rejected here. Returns ``(success, error)``.
        """
        with self._lock:
            obj, err = self._find_trappable(zone, location, object)
            if obj is None:
                return False, err
            try:
                traps.attach(obj, trap)
            except (ValueError, TypeError) as e:
                return False, str(e)
            return True, ""

    def get_trap(self, zone: str, location: str, object: str) -> dict:
        """Return the trap dict attached to the object (empty dict if none or
        the object is not found)."""
        with self._lock:
            obj, _err = self._find_trappable(zone, location, object)
            if obj is None:
                return {}
            trap = traps.get(obj)
            return trap.to_json() if trap is not None else {}

    def remove_trap(self, zone: str, location: str, object: str) -> tuple:
        """Remove the trap from the object. Returns ``(success, error)``."""
        with self._lock:
            obj, err = self._find_trappable(zone, location, object)
            if obj is None:
                return False, err
            if traps.get(obj) is None:
                return False, f"no trap attached to '{object}'"
            traps.remove(obj)
            return True, ""

    def arm_trap(self, zone: str, location: str, object: str) -> tuple:
        """(Re-)arm the trap on the object: state -> ARMED.
        Returns ``(success, error)``."""
        with self._lock:
            obj, err = self._find_trappable(zone, location, object)
            if obj is None:
                return False, err
            if traps.set_state(obj, TrapState.ARMED) is None:
                return False, f"no trap attached to '{object}'"
            return True, ""

    def disarm_trap(self, zone: str, location: str, object: str) -> tuple:
        """Disarm the trap on the object: state -> DISARMED (direct state change,
        no skill throw -- this is a world-building tool, unlike the in-game
        'disarm' command). Returns ``(success, error)``."""
        with self._lock:
            obj, err = self._find_trappable(zone, location, object)
            if obj is None:
                return False, err
            if traps.set_state(obj, TrapState.DISARMED) is None:
                return False, f"no trap attached to '{object}'"
            return True, ""

    # -- LLM-driven / narrative (Stage 4) --------------------------------------
    # These delegate to the LLM path rather than driving the world directly:
    # one nudges a live NPC to plan and perform an idle action (the LLM chooses
    # from the location's ActionContext), the other has the LLM narrate a short
    # event into a room. Both require an ``llm_util`` on the manager and return
    # plain values (a dict / a string) instead of (success, error) tuples.

    def npc_act(self, name: str) -> dict:
        """Have a live LLM NPC (a :class:`LivingNpc`) plan and perform an idle
        action.

        Delegates to :meth:`LivingNpc.idle_action`, which asks the LLM (from the
        location's ActionContext) what the NPC does while idle. Requires an
        ``llm_util`` to have been supplied to the manager. Returns a dict with
        the performed ``action`` (or an empty dict if there is no NPC, the NPC
        is not a LivingNpc, no llm_util is available, or the LLM planned no
        action).
        """
        npc = self._find_living(name)
        if npc is None or not isinstance(npc, LivingNpc):
            return {}
        if not self._llm_util:
            return {}
        action = npc.idle_action()
        if not action:
            return {}
        return {"action": action}

    def trigger_narrative_event(self, zone: str, name: str) -> str:
        """Have the LLM narrate an event in the location (zone, name).

        Delegates to ``llm_util.generate_narrative_event(location)``, which asks
        the LLM for a short narration and tells it to the room. Requires an
        ``llm_util``. Returns the narrated text, or "" if the location was not
        found or no llm_util is available.
        """
        if not self._llm_util:
            return ""
        _zone_obj, location = self._zone_location(zone, name)
        if location is None:
            return ""
        return self._llm_util.generate_narrative_event(location)

    # -- LLM handoff (Phase 3) -------------------------------------------------
    # The LLM path (WorldBuilding) is a *generator*: it produces a
    # LocationResponse (and an optional MobSpawner). The story-level
    # *application* of that output is routed through the manager here, so the
    # LLM path modifies the story through the same layer as MCP. The methods
    # below take real objects (Zone / Location / LocationResponse) rather than
    # plain dicts, because they apply already-constructed LLM output; they are
    # not exposed as MCP tools (the agent-facing API stays dict-based).

    def apply_location_response(self, response, zone, source_location, spawner=None) -> bool:
        """Apply a :class:`LocationResponse` (from ``WorldBuilding.build_location``)
        to the story.

        Adds the response's new locations to the zone, adds its exits to the
        ``source_location``, generates quests for stationary NPCs and note
        text for Note items, and registers the mob ``spawner`` (if any) with
        the world.

        ``zone`` is the :class:`Zone` the locations belong to. Returns True if
        new locations were added, False otherwise (mirroring
        ``Driver.build_location``).
        """
        with self._lock:
            new_locations = response.new_locations
            exits = response.exits
            npcs = response.npcs
            items = response.items
            if not new_locations:
                return False
            for location in new_locations:
                # try to add location, and if it fails, remove exit to it
                result = self._story.add_location(location, zone=zone.name)
                if not result:
                    for exit in exits:
                        if exit.name == location.name:
                            exits.remove(exit)
            for exit in exits:
                try:
                    source_location.add_exits([exit])
                except LocationIntegrityError:
                    # fail silently
                    pass
            for npc in npcs:
                if isinstance(npc, StationaryNpc) and random.random() < 0.2:
                    new_quest = self._story.generate_quest(npc)
                    new_quest.giver = npc
                    npc.quest = new_quest
            for item in items:
                if isinstance(item, Note) and self._llm_util:
                    if random.random() < 0.5:
                        new_quest = self._llm_util.generate_note_quest(zone_info=zone.get_info())
                        new_quest.giver = item
                        item.text = new_quest.reason
                    else:
                        text = self._llm_util.generate_note_lore(zone_info=zone.get_info())
                        item.text = text
            if spawner:
                self._story.world.add_mob_spawner(spawner)
            return True

    def add_zone_object(self, zone: Zone) -> bool:
        """Add a :class:`Zone` object directly to the story (LLM handoff).

        Unlike :meth:`add_zone` (which takes a dict and constructs a new
        Zone), this adds the given Zone object as-is, so the caller keeps a
        reference to the same object (and can keep mutating it). Returns True
        if it was added, False if a zone with the same name already exists.
        """
        with self._lock:
            return self._story.add_zone(zone)

    def add_location_object(self, location: Location, zone: str = '') -> bool:
        """Add a :class:`Location` object directly to the story (LLM handoff).

        Unlike :meth:`add_location` (which takes a dict and constructs a new
        Location), this adds the given Location object as-is (to the world and
        to the named zone). Returns True if it was added, False if a location
        with the same name already exists in the zone.
        """
        with self._lock:
            result = self._story.add_location(location, zone=zone)
            if result:
                self._subscribe_events()
            return result

    def add_world_npc_object(self, npc) -> bool:
        """Add a live NPC object directly to the world's store (LLM handoff).

        Unlike :meth:`add_world_npc` (which takes a dict and constructs a new
        Living), this adds the given Living object as-is. Returns True if it
        was added, False if an NPC with the same name already exists.
        """
        with self._lock:
            result = self._story.world.add_npc(npc)
            if result:
                self._subscribe_events()
            return result

    def add_world_item_object(self, item) -> bool:
        """Add a live item object directly to the world's store (LLM handoff).

        Unlike :meth:`add_world_item` (which takes a dict and constructs a new
        Item), this adds the given Item object as-is. Returns True if it was
        added, False if an item with the same name already exists.
        """
        with self._lock:
            return self._story.world.add_item(item)
