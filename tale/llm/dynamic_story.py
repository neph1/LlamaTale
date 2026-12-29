import json
import os
import random
import shutil
from typing import List, Optional
from tale import parse_utils
from tale.base import Item, Living, Location
from tale.errors import SecurityViolation
from tale.coord import Coord
from tale.day_cycle.day_cycle import DayCycle
from tale.day_cycle.llm_day_cycle_listener import LlmDayCycleListener
from tale.item_spawner import ItemSpawner
from tale.llm.LivingNpc import LivingNpc
from tale.quest import Quest, QuestType
from tale.mob_spawner import MobSpawner
from tale.random_event import RandomEvent
from tale.scenario import Beat
from tale.story import GameMode, StoryBase, StoryConfig

from tale.story_context import StoryContext
from tale.zone import Zone
import tale.llm.llm_cache as llm_cache

# System directories that must never be used as a save target, neither
# directly nor as a parent of one.
_FORBIDDEN_SAVE_DIRS = (
    '/bin', '/boot', '/dev', '/etc', '/lib', '/lib64', '/proc',
    '/run', '/sbin', '/sys', '/usr', '/var',
    # macOS: /etc and /var are symlinks into /private
    '/private/etc', '/private/var', '/System',
)


def load_authored_beats(config: StoryConfig) -> None:
    """Load the config's authored beats (the "beats" key of story_config.json)
    into its StoryContext. A context that already carries beats (a restored
    savegame) keeps its runtime state and is only marked as authored."""
    if not config.beats:
        return
    if isinstance(config.context, str):
        config.context = StoryContext(config.context)
    beats = [beat if isinstance(beat, Beat) else Beat.from_json(beat) for beat in config.beats]
    if config.context.beats:
        config.context.authored = True
    else:
        config.context.set_beats(beats)


def validate_save_path(save_name: str, allow_absolute: bool = False) -> str:
    """ Validate a story save path and return the directory to save into.

    Relative names are confined to the parent of the current working
    directory. Absolute paths are only accepted when ``allow_absolute``
    is True (the MCP server) and must not target a system directory,
    neither directly nor through ``..`` or symlinks.
    """
    if save_name.startswith('/'):
        if not allow_absolute:
            raise SecurityViolation("absolute save paths are not allowed here")
        # check the path both as given and with symlinks and '..' resolved,
        # so neither spelling can bypass the check
        resolved = os.path.realpath(save_name)
        for candidate in (os.path.normpath(save_name), resolved):
            if candidate in ('/', '//') or any(candidate == d or candidate.startswith(d + '/')
                                               for d in _FORBIDDEN_SAVE_DIRS):
                raise SecurityViolation("save path %s targets a system directory" % save_name)
        return resolved
    if save_name:
        normalized = os.path.normpath(save_name)
        if normalized == '..' or normalized.startswith('../'):
            raise SecurityViolation("save name %s must not go above the save directory" % save_name)
        return os.path.join(os.getcwd(), '../', normalized)
    return './'


class DynamicStory(StoryBase):
    """ This is the base for stories with LLM generated content """

    def __init__(self) -> None:
        # A story class that defines its own class-level config (the usual way
        # for code-defined stories) keeps it. Otherwise (a bare DynamicStory, or
        # a JsonStory that receives its config via the constructor) every
        # instance would share the single StoryBase.config object; give this
        # instance its own config instead.
        if not self._class_defines_config(type(self)):
            self.config = StoryConfig()
        self._zones = dict() # type: dict[str, Zone]
        self._world = WorldInfo()
        self._catalogue = Catalogue()
        if isinstance(self.config.context, str):
            self.config.context = StoryContext(self.config.context)

    @staticmethod
    def _class_defines_config(cls) -> bool:
        """ True if the class (or an intermediate base, other than StoryBase)
        defines a class-level config attribute."""
        for klass in cls.__mro__:
            if klass is StoryBase:
                continue
            if 'config' in klass.__dict__:
                return True
        return False

    def init(self, driver) -> None:
        if self.config.day_night:
            self.day_cycle = DayCycle(driver.game_clock)
            driver.register_periodicals(self.day_cycle)
            if self.config.server_mode == GameMode.IF:
                self.day_cycle.register_observer(LlmDayCycleListener(driver.llm_util, driver.all_players.values()))
        
        if self.config.random_events:
            self.random_events = RandomEvent(driver.llm_util, driver.all_players.values())

        load_authored_beats(self.config)

    def get_zone(self, name: str) -> Zone:
        """ Find a zone by name."""
        return self._zones[name]
    
    def add_zone(self, zone: Zone) -> bool:
        if zone.name in self._zones:
            return False
        self._zones[zone.name] = zone
        return True
    
    def get_location(self, zone: str, name: str) -> Location:
        """ Find a location by name in a zone."""
        return self._zones[zone].get_location(name)
    
    def find_location(self, name: str) -> Location:
        """ Find a location by name in any zone."""
        for zone in self._zones.values():
            location = zone.get_location(name)
            if location:
                return location
    
    def find_zone(self, location: str) -> Zone:
        """ Find a zone by location name."""
        for zone in self._zones.values():
            if zone.get_location(location):
                return zone
        return None
    
    def add_location(self, location: Location, zone: str = '', add_to_grid: bool = True) -> bool:
        """ Add a location to the story. 
        If zone is specified, add to that zone, otherwise add to first zone.
        """
        self._world._locations[location.name] = location
        coord = location.world_location
        if add_to_grid:
            self._world._grid[coord.as_tuple()] = location
        if zone:
            return self._zones[zone].add_location(location)
        for zone in self._zones:
            return self._zones[zone].add_location(location)

    def races_for_zone(self, zone: str) -> List[str]:
        return self._zones[zone].races
   
    def items_for_zone(self, zone: str) -> List[str]:
        return self._zones[zone].items

    def zone_info(self, zone_name: str = '', location: str = '') -> dict:
        if not zone_name and location:
            zone = self.find_zone(location)
        else:
            zone = self._zones[zone_name]
        return zone.get_info()

    def get_npc(self, npc: str) -> Living:
        return self._world.get_npc(npc)
    
    @property
    def locations(self) -> dict:
        return self._world._locations
    
    @property
    def world(self) -> 'WorldInfo':
        return self._world
    
    @property
    def grid(self) -> dict:
        return self._world._grid
    
    @property
    def catalogue(self) -> 'Catalogue':
        return self._catalogue

    def neighbors_for_location(self, location: Location) -> dict:
        """ Return a dict of neighboring locations for a given location.

        Only directions that actually contain another location are included.
        """
        neighbors = dict() # type: dict[str, Location]
        for dir in ['north', 'east', 'south', 'west', 'up', 'down']:
            # coordinates_from_direction returns the absolute neighbor coordinate
            coord = parse_utils.coordinates_from_direction(location.world_location, dir)
            neighbor = self._world._grid.get(coord.as_tuple(), None)
            if neighbor is not None and neighbor is not location:
                neighbors[dir] = neighbor
        return neighbors
    
    def save(self, save_name: str = '', allow_absolute: bool = False, source_dir: Optional[str] = None) -> None:
        """ Save the story to disk.

        Relative ``save_name`` values are stored in the parent of the
        current working directory. Absolute paths are only accepted when
        ``allow_absolute`` is True (used by the MCP server) and are
        validated so they cannot target system directories.

        ``source_dir`` is the folder that story.py and resources/ are copied
        from into the save (default: the current working directory, which is
        the story folder when the driver launched the story). Story pack
        export passes the exported story's folder explicitly, so files from
        an unrelated working directory cannot leak into the save.
        """
        save_path = validate_save_path(save_name, allow_absolute)
        story = self.to_json()
        if not os.path.exists(save_path):
            os.makedirs(save_path)
        with open(os.path.join(save_path, 'world.json'), "w") as fp:
            json.dump(story , fp, indent=4)

        with open(os.path.join(save_path, 'story_config.json'), "w") as fp:
            json.dump(parse_utils.save_story_config(self.config), fp, indent=4)

        with open(os.path.join(save_path, 'llm_cache.json'), "w") as fp:
            json.dump(llm_cache.json_dump(), fp, indent=4)

        if save_name:
            resource_path = os.path.join(save_path, 'resources')
            if not os.path.exists(resource_path):
                os.mkdir(resource_path)
            source_dir = source_dir or os.getcwd()
            story_py = os.path.join(source_dir, 'story.py')
            if os.path.exists(story_py):
                shutil.copy(story_py, os.path.join(save_path, 'story.py'))
            if os.path.exists(os.path.join(source_dir, 'resources')):
                shutil.copytree(os.path.join(source_dir, 'resources'), resource_path, dirs_exist_ok=True)

    def to_json(self) -> dict:
        story = dict()
        story["story"] = dict()
        story["story"]["name"] = self.config.name

        story["zones"] = dict()
        story["world"] = self._world.to_json()
        story["catalogue"] = self._catalogue.to_json()
        for zone in self._zones.values():
            story["zones"][zone.name] = zone.get_info()
            story["zones"][zone.name]["name"] = zone.name
            story["zones"][zone.name]["locations"] = parse_utils.save_locations(zone.locations.values())
        return story

    
    def generate_quest(self, npc: LivingNpc, type: QuestType = QuestType.GIVE) -> Quest:
        """ Generate a quest for the npc. """
        if type == QuestType.GIVE:
            target = random.choice(list(self._catalogue.get_items())) # type: dict
            return Quest(name='quest', type=type, target=target['name'], giver=npc.name)
        if type == QuestType.TALK:
            target = random.choice(list(self._world.npcs.values())) # type: LivingNpc
            return Quest(name='quest', type=type, target=target.name, giver=npc.name)
        if type == QuestType.KILL:
            target = random.choice(list(self._catalogue.get_creatures())) # type: dict
            return Quest(name='quest', type=type, target=target['name'], giver=npc.name)
        
    @property
    def get_catalogue(self) -> 'Catalogue':
        return self._catalogue
    

    def check_setting(self, story_type: str):
        if 'fantasy' in story_type:
            return 'fantasy'
        if 'modern' in story_type or 'contemporary' in story_type:
            return 'modern'
        if 'scifi' in story_type or 'sci-fi' in story_type:
            return 'scifi'
        if 'postapoc' in story_type or 'post-apoc' in story_type:
            return 'postapoc'
        return ''


class WorldInfo():

    def __init__(self) -> None:
        self._items = dict() # type: dict[str, Item]
        self._npcs  = dict() # type: dict[str, Living]
        self._locations = dict() # type: dict[str, Location]
        self._grid = dict() # type: dict[Coord, Location]
        self._mob_spawners = [] # type: list[MobSpawner]
        self._item_spawners = [] # type: list[ItemSpawner]

    def get_npc(self, npc: str) -> Living:
        # names are always stored lowercase (MudObject lowercases them)
        return self._npcs[npc.lower()]
    
    def add_npc(self, npc: Living) -> bool:
        if npc.name in self._npcs:
            return False
        self._npcs[npc.name] = npc
        return True
    
    def add_item(self, item: Item) -> bool:
        if item.name in self._items:
            return False
        self._items[item.name] = item
        return True
    
    def add_mob_spawner(self, spawner: MobSpawner) -> bool:
        if spawner in self._mob_spawners or not isinstance(spawner, MobSpawner):
            return False
        self._mob_spawners.append(spawner)
        return True
    
    def remove_mob_spawner(self, spawner: MobSpawner) -> bool:
        if spawner in self._mob_spawners:
            self._mob_spawners.remove(spawner)
            return True
        return False
    
    def add_item_spawner(self, spawner: ItemSpawner) -> bool:
        if spawner in self._item_spawners or not isinstance(spawner, ItemSpawner):
            return False
        self._item_spawners.append(spawner)
        return True
    
    def remove_item_spawner(self, spawner: ItemSpawner) -> bool:
        if spawner in self._item_spawners:
            self._item_spawners.remove(spawner)
            return True
        return False
   
    def get_item(self, item: str) -> Item:
        # names are always stored lowercase (MudObject lowercases them)
        return self._items[item.lower()]
    
    @property
    def npcs(self) -> dict:
        return self._npcs

    @npcs.setter
    def npcs(self, value: dict):
        # normalize: WorldInfo stores npcs keyed by (lowercase) npc.name,
        # even though e.g. parse_utils.load_npcs returns a dict keyed by the
        # original (mixed case) names from the saved json
        self._npcs = {npc.name: npc for npc in value.values()}
 
    @property
    def items(self) -> dict:
        return self._items
    
    @items.setter
    def items(self, value: dict):
        self._items = value

    @property 
    def mob_spawners(self) -> list:
        return self._mob_spawners
    
    @mob_spawners.setter
    def mob_spawners(self, value: list):
        self._mob_spawners = value

    @property
    def item_spawners(self) -> list:
        return self._item_spawners
    
    @item_spawners.setter
    def item_spawners(self, value: list):
        self._item_spawners = value
    
    def to_json(self) -> dict:
        return dict(
            npcs=parse_utils.save_npcs(self._npcs.values()),
            #items=parse_utils.save_items(self._items.values()),
            mob_spawners=[spawner.to_json() for spawner in self._mob_spawners],
            item_spawners=[spawner.to_json() for spawner in self._item_spawners]
        )
    
class Catalogue():
    """ A catalogue of all creatures and items in the world. Used by
    the LLM to generate random creatures and items. All are stored as
    dicts."""
    def __init__(self) -> None:
        self._items = [] # type: list[dict]
        self._creatures =[] # type: list[dict]

    def add_item(self, item: dict) -> bool:
        name = item.get('name')
        if name is not None:
            for world_item in self._items:
                if world_item.get('name') == name:
                    return False
        self._items.append(item)
        return True

    def add_creature(self, creature: dict) -> bool:
        name = creature.get('name')
        if name is not None:
            for world_creature in self._creatures:
                if world_creature.get('name') == name:
                    return False
        self._creatures.append(creature)
        return True
    
    def get_creatures(self) -> List[dict]:
        return self._creatures
    
    def get_items(self) -> List[dict]:
        return self._items
    
    def get_item(self, name: str) -> dict:
        for item in self._items:
            if item.get('name') == name:
                return item
            
    def get_creature(self, name: str) -> dict:
        for creature in self._creatures:
            if creature.get('name') == name:
                return creature
    
    def to_json(self) -> dict:
        return dict(items=self._items, creatures=self._creatures)
