from tale import load_items, wearable
from tale.items import generic
from tale.llm.dynamic_story import DynamicStory
from tale.parse import parse_locations
from tale.player import Player
from tale.story import StoryConfig
import tale.parse_utils as parse_utils
import tale.llm.llm_cache as llm_cache

class JsonStory(DynamicStory):
    
    def __init__(self, path: str, config: StoryConfig):
        super(JsonStory, self).__init__()
        self.config = config
        self.path = path
        
    
    def init(self, driver) -> None:
        super(JsonStory, self).init(driver)
        world = parse_utils.load_json(self.path +'world.json')
        # parse all zones first, then connect exits once across the merged
        # locations: cross-zone exits resolve, and no zone is overwritten by
        # the next loop iteration (the old loop kept only the last zone)
        zones = {}
        all_locations = {}
        all_temp_exits = {}
        for zone_json in world['zones'].values():
            parsed_zones, locations, temp_exits = parse_locations.parse_zone_locations(zone_json)
            zones.update(parsed_zones)
            all_locations.update(locations)
            for from_name, exits_dict in temp_exits.items():
                all_temp_exits.setdefault(from_name, {}).update(exits_dict)
        parse_locations.connect_zone_exits(all_locations, all_temp_exits)
        if len(zones) < 1:
            print("No zones found in story config")
            return
        for name in zones.keys():
            zone = zones[name]
            self.add_zone(zone)
            for loc in zone.locations.values():
                self.add_location(loc, name)
        if world.get('catalogue', None):
            if world['catalogue']['creatures']:
                self._catalogue._creatures = world['catalogue']['creatures']
            if  world['catalogue']['items']:
                self._catalogue._items = world['catalogue']['items']
            if world['catalogue'].get('wearables', None):
                wearable.add_story_wearables(world['catalogue']['wearables'])
        worldinfo = world.get('world', {})
        if worldinfo:
            # read keys defensively (.get): current-format saves from
            # DynamicStory.save omit 'items' (commented out in
            # WorldInfo.to_json), and direct key reads crashed with KeyError
            if worldinfo.get('items'):
                # Keep this so that saved items in worlds will transfer to locations. But don't save them.
                self._world.items = load_items.load_items(worldinfo['items'].values(), self.locations)
            if worldinfo.get('npcs'):
                self._world.npcs = parse_utils.load_npcs(worldinfo['npcs'].values(), locations=self.locations, world_items=self._catalogue._items)
            # WorldInfo.to_json() saves mob spawners under 'mob_spawners';
            # older files used 'spawners'
            mob_spawners = worldinfo.get('mob_spawners') or worldinfo.get('spawners')
            if mob_spawners:
                self._world.mob_spawners = parse_utils.load_mob_spawners(mob_spawners, self.locations, self._catalogue._creatures, self._catalogue._items)
            if worldinfo.get('item_spawners'):
                self._world.item_spawners = parse_utils.load_item_spawners(worldinfo['item_spawners'], self._zones, self._catalogue._items)

        import os
        llm_cache_path = self.path + 'llm_cache.json'
        if os.path.exists(llm_cache_path):
            llm_cache.load(parse_utils.load_json(llm_cache_path))

        # check if there are predefined items for the setting
        extra_items = generic.generic_items.get(self.check_setting(self.config.type), [])
        if extra_items:
            for item in extra_items:
                self._catalogue.add_item(item)


    def welcome(self, player: Player) -> str:
        player.tell("<bright>Welcome to `%s'.</>" % self.config.name, end=True)
        player.tell("\n")
        player.tell("\n")
        return ""

    def welcome_savegame(self, player: Player) -> str:
        return ""  # not supported in demo

    def goodbye(self, player: Player) -> None:
        player.tell("Thanks for trying out LlamaTale!")


