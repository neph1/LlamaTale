"""
In-process MCP server exposing the live StoryManager as MCP tools.

An agent can build and modify a LlamaTale story/world by calling these tools
against a running story. The server runs on a background thread using the
streamable-HTTP transport on ``127.0.0.1:<port>`` (started by the driver with
the ``--mcp`` flag).

Each tool is a thin wrapper: it calls the corresponding
:meth:`~tale.story_manager.StoryManager` method (which guards state mutations
with its own lock) and returns the result as JSON.

'Tale' mud driver, mudlib and interactive fiction framework
"""
import json
import threading
from typing import Optional

from mcp.server.fastmcp import FastMCP

from tale import story_manager
from tale.story_manager import StoryManager

__all__ = ["create_server", "start_server", "DEFAULT_MCP_PORT", "MCP_PATH"]

DEFAULT_MCP_PORT = 8765

# URL path of the streamable-HTTP endpoint; clients must connect here
# (e.g. http://127.0.0.1:8765/llamatale-mcp). Kept as a constant so clients
# (tests, tools) can reference it instead of hardcoding a drifting string.
MCP_PATH = "/llamatale-mcp"


def _json(value) -> str:
    """Serialize a value to a single JSON string.

    FastMCP turns a *list* return value into one content item per element, which
    would fragment a JSON array across many content blocks. Returning a JSON
    string instead keeps the whole result in a single text content for the agent.
    """
    return json.dumps(value, indent=2, default=str)


def _result(success, error) -> dict:
    """Convert a StoryManager ``(success, error)`` tuple into the JSON-friendly
    ``{"success": bool, "error": str}`` dict the agent sees. Named fields keep
    the outcome self-documenting (a positional tuple would be ambiguous)."""
    return {"success": success, "error": error}


def create_server(manager: StoryManager, port: int = DEFAULT_MCP_PORT) -> FastMCP:
    """Create a :class:`FastMCP` server exposing the given ``manager`` as tools."""
    mcp = FastMCP(
        "LlamaTale StoryManager",
        instructions=(
            "Tools for building and modifying a LlamaTale story/world. "
            "Cover story config, zones, locations, catalogue items/creatures, "
            "live world contents, read-only live state (players, NPCs, "
            "locations, story progress, world map), event polling (observe "
            "the live world as it happens), story progression, persistence, "
            "and LLM-backed generation. Locations and zones are identified by "
            "name; a location is addressed as (zone, name)."
        ),
        host="127.0.0.1",
        stateless_http=True, 
        streamable_http_path=MCP_PATH,
        port=port,
    )

    # -- config ----------------------------------------------------------------

    @mcp.tool()
    def get_config() -> dict:
        """Return the story config as a JSON-friendly dict."""
        return manager.get_config()

    @mcp.tool()
    def set_config(fields: dict) -> None:
        """Set story config fields. Pass a dict of fields to change, e.g.
        ``{"name": "...", "world_mood": 3, "type": "..."}``. Supported fields
        include name, author, type, world_info, world_mood, combat_type, lethal,
        context, startlocation_player, startlocation_wizard, and more.
        When combat_type is given without lethal, lethality defaults to the
        tone's lethal_by_default (True for free text)."""
        manager.set_config(**fields)

    @mcp.tool()
    def get_combat_config() -> dict:
        """Return the combat settings as a JSON-friendly dict: combat_type
        (named tone or free text), the lethal flag, the parsed CombatType name
        (null for free text), and the lethality guidance sentence used in
        combat prompts."""
        return manager.get_combat_config()

    @mcp.tool()
    def set_combat_type(combat_type: str, lethal: Optional[bool] = None) -> dict:
        """Set the combat tone and lethality. combat_type is one of the named
        CombatType values (non-lethal, sparring, cartoony, historical,
        ultra-violent; case-insensitive) or any free-text tone. When lethal is
        omitted it defaults to the tone's lethal_by_default (True for free
        text). Returns {"success": bool, "error": str}."""
        return _result(*manager.set_combat_type(combat_type, lethal))

    # -- zones -----------------------------------------------------------------

    @mcp.tool()
    def add_zone(zone: dict) -> dict:
        """
        Add a zone (given as a dict) to the story.
        Returns {"success": bool, "error": str}: success is True when the zone
        was added; error describes what went wrong otherwise (e.g. a missing
        field or a duplicate zone name).
        Required fields: name, description. 
        
        Optional fields:
        description = description
        locations = dict()  # type: dict[str, Location]
        level = 1 # average level of the zone
        races = [] # type list[str] # common races to be encountered in the zone
        items = [] # type list[str] # common items to find in the zone
        mood = 0 # defines friendliness or hostility of the zone. > 0 is friendly
        size = 5 # roughly the 'radius' of the zone.
        size_z = 3 # height of the zone
        neighbors = dict() # type: dict[str, Zone] # north, east, south or west
        center = Coord(0,0,0) # The world coordinates of the center of the zone.
        name = name
        lore = "" # Any lore or backstory for the zone.
        dungeon_config = None  # type: DungeonConfig # If this zone is a dungeon, the config for generating it.
        dungeon = None  # type: Dungeon
        
        """
        return _result(*manager.add_zone(zone))

    @mcp.tool()
    def get_zone(name: str) -> dict:
        """Return the info dict for a zone by name."""
        return manager.get_zone(name)

    @mcp.tool()
    def list_zones() -> str:
        """Return info dicts for all zones in the story (as a JSON array)."""
        return _json(manager.list_zones())

    @mcp.tool()
    def remove_zone(name: str) -> bool:
        """Remove a zone by name. Returns True if removed."""
        return manager.remove_zone(name)

    @mcp.tool()
    def link_zones(a: str, b: str, direction: str) -> bool:
        """Link zone ``a`` to zone ``b`` in ``direction`` (and back the other
        way). Returns True if both zones exist and were linked."""
        return manager.link_zones(a, b, direction)

    # -- locations -------------------------------------------------------------

    @mcp.tool()
    def add_location(location: dict, zone: str = '') -> dict:
        """Add a location (given as a dict) to a zone. The dict needs at least a
        ``name`` and optionally ``descr``, ``short_descr``, ``world_location``
        (x, y, z coordinates in a 3-tuple), ``indoors`` (bool or "true"/"false"),
        ``concealment`` (0-4 tier), ``items``, ``npcs`` (built like add_world_npc
        dicts, placed in the location) and ``exits`` (bound like set_exits;
        missing targets are created).
        Template: {"name": "", "description":"", "exits":[], "items":[], "npcs":[], "indoors":"true or false"}
        Returns {"success": bool, "error": str}: success is True when the
        location was added; error describes what went wrong otherwise (e.g. a
        missing field, an unknown zone, or a duplicate location name)."""
        return _result(*manager.add_location(location, zone))

    @mcp.tool()
    def get_location(zone: str, name: str) -> dict:
        """Return the serialized dict for a location in a zone."""
        return manager.get_location(zone, name)

    @mcp.tool()
    def list_locations(zone: str) -> str:
        """Return serialized dicts for all locations in a zone (as a JSON array)."""
        return _json(manager.list_locations(zone))

    @mcp.tool()
    def remove_location(zone: str, name: str) -> bool:
        """Remove a location from a zone (and from the live world). Returns True
        if removed."""
        return manager.remove_location(zone, name)

    @mcp.tool()
    def set_exits(zone: str, name: str, exits: list) -> bool:
        """Set exits on a location. Each exit is a dict with ``direction``,
        ``name`` (target location name) and optional ``short_descr``/
        ``long_descr``. Missing target locations are created so exits are always
        Template: [{"direction":"", "name":"name of new location", "short_descr":"exit description"}]
        bound. Returns True on success."""
        return manager.set_exits(zone, name, exits)

    # -- catalogue (world items & creatures) -----------------------------------

    @mcp.tool()
    def add_item(item: dict) -> bool:
        """
        Add a world item (as a dict) to the catalogue. Returns True if added.
        Template: {"name":"", "type":"", "short_descr":"", "level":int, "value":int}
        """
        return manager.add_item(item)

    @mcp.tool()
    def add_creature(creature: dict) -> bool:
        """
        Add a world creature (as a dict) to the catalogue. Returns True if
        added.
        Template: {"name":"", "body":"", "mass":int(kg), "hp":int, "type":"Npc or Mob", "level":int, "aggressive":bool, "unarmed_attack":One of [FISTS, CLAWS, BITE, TAIL, HOOVES, HORN, TUSKS, BEAK, TALON], "short_descr":""}
        """
        return manager.add_creature(creature)

    @mcp.tool()
    def list_items() -> str:
        """Return all catalogue items as dicts (as a JSON array)."""
        return _json(manager.list_items())

    @mcp.tool()
    def list_creatures() -> str:
        """Return all catalogue creatures as dicts (as a JSON array)."""
        return _json(manager.list_creatures())

    @mcp.tool()
    def remove_item(name: str) -> bool:
        """Remove an item from the catalogue by name. Returns True if removed."""
        return manager.remove_item(name)

    @mcp.tool()
    def remove_creature(name: str) -> bool:
        """Remove a creature from the catalogue by name. Returns True if
        removed."""
        return manager.remove_creature(name)

    # -- world contents (live objects) -----------------------------------------

    @mcp.tool()
    def spawn_npc(creature_name: str, zone: str, location_name: str) -> bool:
        """Spawn a live NPC (from the catalogue) in a location. Returns True on
        success."""
        return manager.spawn_npc(creature_name, zone, location_name)

    @mcp.tool()
    def spawn_item(item_name: str, zone: str, location_name: str) -> bool:
        """Spawn a live item (from the catalogue) in a location. Returns True on
        success."""
        return manager.spawn_item(item_name, zone, location_name)

    @mcp.tool()
    def list_world_npcs() -> dict:
        """Return all live NPCs in the world as a dict keyed by name."""
        return manager.list_world_npcs()

    @mcp.tool()
    def list_world_items() -> str:
        """Return all live items found in world locations as dicts (as a JSON array)."""
        return _json(manager.list_world_items())

    # -- world live-object store (real Living/Item objects, not catalogue dicts) --

    @mcp.tool()
    def add_world_npc(npc: dict) -> dict:
        """Add a live NPC (given as a dict) to the world's live-object store.
        Creates a real Living object (unlike the catalogue's plain dicts) and
        adds it to the world store without inserting it into a location. This is
        for *preparing* a story before it is played. Template:
        {"name":"", "type":"Npc or Mob", "race":"", "gender":"m or f", "level":int,
        "description":"", "short_descr":""}
        Returns {"success": bool, "error": str}: success is True when the NPC
        was added; error describes what went wrong otherwise (e.g. a missing
        field or a duplicate NPC name)."""
        return _result(*manager.add_world_npc(npc))

    @mcp.tool()
    def add_world_item(item: dict) -> dict:
        """Add a live item (given as a dict) to the world's live-object store.
        Creates a real Item object (unlike the catalogue's plain dicts) and adds
        it to the world store without inserting it into a location. This is for
        *preparing* a story before it is played. Template:
        {"name":"", "type":"", "description":"", "short_descr":"", "value":int}
        Returns {"success": bool, "error": str}: success is True when the item
        was added; error describes what went wrong otherwise (e.g. a missing
        field or a duplicate item name)."""
        return _result(*manager.add_world_item(item))

    @mcp.tool()
    def get_world_npc(name: str) -> dict:
        """Return the serialized dict for a live NPC in the world's store (or an
        empty dict if not found)."""
        return manager.get_world_npc(name)

    @mcp.tool()
    def get_world_item(name: str) -> dict:
        """Return the serialized dict for a live item in the world's store (or an
        empty dict if not found)."""
        return manager.get_world_item(name)

    # -- live state (read-only views of the running world) ---------------------

    @mcp.tool()
    def list_players() -> str:
        """Return the connected players as a JSON array of
        {name, location:{zone,name}|None, hp, alive, idle_time}. Empty array if
        there is no driver."""
        return _json(manager.list_players())

    @mcp.tool()
    def get_player(name: str) -> dict:
        """Return the full state of a connected player by (case-insensitive)
        name: name, title, location, inventory, stats, hp, alive, idle_time.
        Empty dict if not found or there is no driver."""
        return manager.get_player(name)

    @mcp.tool()
    def get_npc(name: str) -> dict:
        """Return the full state of a live NPC in the world by (case-insensitive)
        name: name, title, short_description, description, location, alive,
        visible, hidden, goal, level, stats, action_history, planned_actions.
        Empty dict if not found."""
        return manager.get_npc(name)

    @mcp.tool()
    def get_location_live(zone: str, name: str) -> dict:
        """Return the structured live state of a location (zone, name): name,
        description, short_descr, indoors, world_location, exits, livings and
        items. Mirrors the state the LLM reasons over. Empty dict if not
        found."""
        return manager.get_location_live(zone, name)

    @mcp.tool()
    def get_story_state() -> dict:
        """Return the story's narrative state: story (context string rendered from
        beats), beats (id, description, status, match, goals per beat), progress,
        length, name, type, world_info, world_mood, combat_type, lethal.
        current_section and past_sections are derived from the beats
        (active/completed descriptions) and deprecated."""
        return manager.get_story_state()

    @mcp.tool()
    def get_world_map() -> dict:
        """Return a compact map of the whole world:
        {zone_name: {location_name: {indoors, npc_count, item_count,
        exits:[directions]}}}."""
        return manager.get_world_map()

    # -- event polling (observe the live world as it happens) ------------------

    @mcp.tool()
    def poll_events(since: int = 0) -> str:
        """Return wiretap events from the live world with ``index > since``
        (newest last) as a JSON array. Each event is {index, time, kind,
        source, text} where kind is "wiretap-location" or "wiretap-living".
        Poll with the highest index you have seen to avoid re-reading old
        events. This lets you *observe* the story as it happens."""
        return _json(manager.poll_events(since))

    @mcp.tool()
    def reset_events() -> None:
        """Drop the buffered events and reset the cursor (fresh start)."""
        manager.reset_events()

    # -- story progression -----------------------------------------------------

    @mcp.tool()
    def set_story_context(base_story: str) -> None:
        """Set the base plot of the story context."""
        manager.set_story_context(base_story)

    @mcp.tool()
    def set_beat(beat_id: str, description: str = "") -> dict:
        """
        Set the active story beat by id. If no beat with that id exists, a new
        beat with the given description is added and selected. The previously
        active beat is marked completed. Replaces advance_story_section.
        Returns the beat: {id, description, status}. Empty dict if the story
        has no beat context.
        """
        return manager.set_beat(beat_id, description) or {}

    @mcp.tool()
    def set_start_location(zone: str, name: str) -> None:
        """Set the player/wizard start location to ``zone.name``."""
        manager.set_start_location(zone, name)

    # -- persistence -----------------------------------------------------------

    @mcp.tool()
    def save(path: str) -> None:
        """Save the story to disk at ``path``."""
        manager.save(path)

    @mcp.tool()
    def load(path: str) -> None:
        """Load a story from a saved directory at ``path``, replacing the current
        state."""
        manager.load(path)

    @mcp.tool()
    def export_story(path: str = '', description: str = '', tags: Optional[list] = None,
                     include_memories: bool = False, include_llm_cache: bool = False) -> dict:
        """Export the current story as a shareable story pack zip
        (``<name>-v<version>.zip``). Writes a fresh save and zips the story
        folder. ``path`` optionally sets the output directory (default: next to
        the story folder). ``include_memories``/``include_llm_cache`` are off
        by default so receivers get a fresh world. Returns the zip path."""
        zip_path = manager.export_story(out_dir=path or None, description=description, tags=tags,
                                        include_memories=include_memories, include_llm_cache=include_llm_cache)
        return {"path": zip_path}

    # -- live mutations (affect the story as it happens) -----------------------

    @mcp.tool()
    def set_location_description(zone: str, name: str, description: str, short_descr: str = '') -> dict:
        """Set the description (and optionally short description) of a live
        location (zone, name). Returns {"success": bool, "error": str}."""
        return _result(*manager.set_location_description(zone, name, description, short_descr))

    @mcp.tool()
    def add_exit(zone: str, name: str, direction: str, target: str, short_descr: str = '') -> dict:
        """Add a single exit from location (zone, name) in ``direction`` to
        ``target``. Missing target locations are created (with a return exit in
        the opposite direction). Returns {"success": bool, "error": str}."""
        return _result(*manager.add_exit(zone, name, direction, target, short_descr))

    @mcp.tool()
    def remove_exit(zone: str, name: str, direction: str) -> dict:
        """Remove an exit (and its target-name alias) from location (zone, name)
        in ``direction``. Returns {"success": bool, "error": str}."""
        return _result(*manager.remove_exit(zone, name, direction))

    @mcp.tool()
    def set_exit_state(zone: str, name: str, direction: str, open: bool) -> dict:
        """Open or close an exit from location (zone, name) in ``direction``.
        For a door this sets its opened state; for a plain exit, open=False
        removes it. Returns {"success": bool, "error": str}."""
        return _result(*manager.set_exit_state(zone, name, direction, open))

    @mcp.tool()
    def move_npc(name: str, zone: str, location_name: str) -> dict:
        """Move a live NPC (by name) to location (zone, location_name).
        Returns {"success": bool, "error": str}."""
        return _result(*manager.move_npc(name, zone, location_name))

    @mcp.tool()
    def npc_say(name: str, text: str, target: str = '') -> dict:
        """Make a live NPC say ``text`` to the room, or to a specific living in
        the same location if ``target`` is given. Returns
        {"success": bool, "error": str}."""
        return _result(*manager.npc_say(name, text, target))

    @mcp.tool()
    def npc_attack(name: str, target_name: str) -> dict:
        """Make a live NPC attack another living (one combat round).
        Returns {"success": bool, "error": str}."""
        return _result(*manager.npc_attack(name, target_name))

    @mcp.tool()
    def npc_do(name: str, action: dict) -> dict:
        """Force a live NPC to perform a specific action (say/move/take/give/
        attack/wear/hide/search). ``action`` may contain goal, thoughts, text,
        action, target and item. Returns {"success": bool, "error": str}."""
        return _result(*manager.npc_do(name, action))

    @mcp.tool()
    def set_npc_goal(name: str, goal: str) -> dict:
        """Set the free-form goal of a live NPC (by name).
        Returns {"success": bool, "error": str}."""
        return _result(*manager.set_npc_goal(name, goal))

    @mcp.tool()
    def set_npc_quest(name: str, quest: dict) -> dict:
        """Attach a quest to a live NPC (by name). The quest dict needs 'type'
        ('give', 'talk' or 'kill') and 'target'; 'name', 'reason', 'giver',
        'reward' and 'status' are optional. A 'give' quest completes when the
        player gives the target item to that NPC. The quest persists in
        world.json on save. Returns {"success": bool, "error": str}."""
        return _result(*manager.set_npc_quest(name, quest))

    # -- traps -------------------------------------------------------------------

    @mcp.tool()
    def add_trap(zone: str, location: str, object: str, trap: dict) -> dict:
        """Attach a trap to an object in a live location (zone, location).

        ``object`` is "room" (or "") for the location itself, an item name in
        the location, or an exit direction. ``trap`` is a dict:
        {"level": 1-10, "trigger": "ENTER|OPEN|MOVE|TOUCH",
         "effect": "DAMAGE|RESTRAIN|HOBBLE|DOOR|ALARM|SPELL",
         "effect_params": {...}, "hidden": bool, "reset": bool, "owner": str,
         "descr": str, "llm_hint": str, "effect_hint": str}
        The trigger must be valid for the object type (ENTER only on the room,
        OPEN on containers/doors, MOVE on items, TOUCH anywhere); malformed
        traps are rejected. Returns {"success": bool, "error": str}."""
        return _result(*manager.add_trap(zone, location, object, trap))

    @mcp.tool()
    def get_trap(zone: str, location: str, object: str) -> dict:
        """Return the trap dict attached to the object in a live location
        (zone, location), or an empty dict if there is no trap (or the object
        is not found). ``object``: "room"/"" for the location, an item name, or
        an exit direction."""
        return manager.get_trap(zone, location, object)

    @mcp.tool()
    def remove_trap(zone: str, location: str, object: str) -> dict:
        """Remove the trap from an object in a live location (zone, location).
        Returns {"success": bool, "error": str}."""
        return _result(*manager.remove_trap(zone, location, object))

    @mcp.tool()
    def arm_trap(zone: str, location: str, object: str) -> dict:
        """(Re-)arm the trap on an object in a live location: state -> ARMED.
        Returns {"success": bool, "error": str}."""
        return _result(*manager.arm_trap(zone, location, object))

    @mcp.tool()
    def disarm_trap(zone: str, location: str, object: str) -> dict:
        """Disarm the trap on an object in a live location: state -> DISARMED.
        This is a direct world-building state change (no skill throw, unlike the
        in-game 'disarm' command). Returns {"success": bool, "error": str}."""
        return _result(*manager.disarm_trap(zone, location, object))

    # -- LLM-driven / narrative (Stage 4) --------------------------------------

    @mcp.tool()
    def npc_act(name: str) -> dict:
        """Have a live LLM NPC (a LivingNpc) plan and perform an idle action:
        the LLM chooses what the NPC does from the location's context. Returns
        a dict with the performed ``action``, or an empty dict if nothing was
        performed (unknown NPC, not an LLM NPC, or no action planned)."""
        return manager.npc_act(name)

    @mcp.tool()
    def trigger_narrative_event(zone: str, name: str) -> str:
        """Have the LLM narrate a short event in the location (zone, name) and
        return the narrated text. Empty string if the location is not found."""
        return manager.trigger_narrative_event(zone, name)

    # -- LLM-backed generation -------------------------------------------------

    @mcp.tool()
    def generate_world_items(count: int = 7) -> str:
        """Generate world items via the LLM, add them to the catalogue, and
        return them as a JSON array of dicts."""
        return _json(manager.generate_world_items(count=count))

    @mcp.tool()
    def generate_world_creatures(count: int = 5) -> str:
        """Generate world creatures via the LLM, add them to the catalogue, and
        return them as a JSON array of dicts."""
        return _json(manager.generate_world_creatures(count=count))

    @mcp.tool()
    def generate_start_zone(location_desc: str) -> dict:
        """Generate a starting zone via the LLM, add it to the story, and return
        it as an info dict."""
        return manager.generate_start_zone(location_desc)

    @mcp.tool()
    def generate_location(zone: str, name: str, exit_name: str) -> dict:
        """Generate a location (via the LLM) adjacent to the existing location
        ``zone.name``, apply it to the story, and return the serialized source
        location dict (with its new exits)."""
        return manager.generate_location(zone, name, exit_name)

    # -- prompt templates ------------------------------------------------------

    @mcp.tool()
    def npc_template() -> str:
        """Return the NPC template (prompt_templates/NPC_TEMPLATE.txt)."""
        return manager.npc_template()

    @mcp.tool()
    def item_template() -> str:
        """Return the item template (prompt_templates/ITEM_TEMPLATE.txt)."""
        return manager.item_template()

    @mcp.tool()
    def creature_template() -> str:
        """Return the creature template (prompt_templates/CREATURE_TEMPLATE.txt)."""
        return manager.creature_template()

    @mcp.tool()
    def zone_template() -> str:
        """Return the zone template (prompt_templates/ZONE_TEMPLATE.txt)."""
        return manager.zone_template()

    @mcp.tool()
    def location_template() -> str:
        """Return the location template (prompt_templates/LOCATION_TEMPLATE.txt)."""
        return manager.location_template()

    return mcp


def start_server(port: int = DEFAULT_MCP_PORT) -> Optional[threading.Thread]:
    """Start the MCP server on a background daemon thread.

    Obtains the live :class:`StoryManager` from the module registry, creates the
    FastMCP server, and runs it on ``127.0.0.1:<port>``. Returns the started
    thread, or ``None`` if no manager is registered.
    """
    try:
        manager = story_manager.current()
    except RuntimeError as e:
        print("MCP server: %s; not starting the MCP server" % e)
        return None
    mcp = create_server(manager, port)

    def _run() -> None:
        try:
            import asyncio
            import uvicorn
            app = mcp.streamable_http_app()
            config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
            server = uvicorn.Server(config)
            asyncio.run(server.serve())
        except Exception as e:   # pragma: no cover - defensive
            print("MCP server thread crashed: %s" % e)

    thread = threading.Thread(target=_run, name="mcp-server", daemon=True)
    thread.start()
    print("MCP server started on 127.0.0.1:%d/llama-tale-mcp (streamable-HTTP)" % port)
    return thread
