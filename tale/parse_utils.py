import datetime
import random
from typing import List, Optional
from tale import lang
from tale import wearable
from tale.base import Living, Location, Exit, Item, Stats, Weapon, _limbo
from tale.coord import Coord
from tale.equip_npcs import equip_npc
from tale.item_spawner import ItemSpawner
from tale.items import generic
from tale.llm.LivingNpc import LivingNpc
from tale.load_items import load_item, _insert
from tale.skills.magic import MagicType
from tale.npc_defs import StationaryMob, StationaryNpc, Trader
from tale.races import BodyType, UnarmedAttack
from tale.mob_spawner import MobSpawner
from tale.quest import quest_from_dict, quest_to_dict
from tale.scenario import Beat, load_beats
from tale.story import GameMode, MoneyType, TickMethod, StoryConfig, coerce_random_event_chance
from tale.combat import parse_combat_type
from tale.story_context import StoryContext
from tale.skills.skills import SkillType
from tale.skills.weapon_type import WeaponType
import json
import re
import os


def load_json(file_path: str):
    """
        Loads json from supplied file path
        Returns dict
        Fails silently and returns an empty dict if file doesn't exist
    """
    if not os.path.isfile(file_path):
        return {}
    
    with open(file_path) as f:
        return json.load(f, strict=False)


def _maybe_attach_trap(mudobj, data: dict):
    """ Attaches a trap from a "trap": {...} block if present. Rejects malformed traps. """
    trap_data = data.get('trap')
    if trap_data:
        from tale.traps import attach, trap_from_dict
        attach(mudobj, trap_from_dict(trap_data, obj=mudobj))

def location_from_json(json_object: dict):
    from tale import stealth
    location = Location(name=json_object['name'], descr=json_object.get('descr', ''))
    location.built = json_object.get('built', True)
    indoors = json_object.get('indoors')
    if isinstance(indoors, bool):
        location.indoors = indoors
    elif isinstance(indoors, str) and indoors.strip().lower() in ('true', 'false'):
        location.indoors = indoors.strip().lower() == 'true'
    short_descr = json_object.get('short_descr')
    if short_descr:
        location.short_description = short_descr
    _maybe_attach_trap(location, json_object)
    location.concealment = stealth.clamp_concealment(json_object.get('concealment', 0))
    return location

def load_npcs(json_npcs: list, locations: list[Location] = [], world_items = [], parse_occupation = False) -> dict:
    """
        Loads npcs and returns a dict from a supplied json dict
        May be custom classes, but be sure the class is available
        Inserts into locations if supplied and has location
    """
    npcs = {}
    for npc in json_npcs: # type dict
        npc_type = npc.get('type', 'Mob')
        if npc_type == 'ignore':
            continue
        if npc['name'].startswith('the') or npc['name'].startswith('The'):
                name = npc['name'].replace('the','').replace('The','').strip()
        else:
            name = npc['name']
        try:
            new_npc = load_npc(npc, name, npc_type, world_items=world_items, parse_occupation=parse_occupation)

            if locations and npc['location']:
                _insert(new_npc, locations, npc['location'])

            npcs[name] = new_npc

        except Exception as exc:
            print(f'Error loading npc {name}')
            print(exc)
        
    return npcs

def load_npc(npc: dict, name: str = None, npc_type: str = 'Mob', roaming = False, world_items = [dict], parse_occupation = False) -> LivingNpc:
    race = npc.get('race', None)
    if not race and npc.get('stats', None):
        race = npc['stats'].get('race', None)
    occupation = npc.get('occupation', '')
    if 'npc' in npc_type.lower():
        gender = lang.validate_gender(npc.get('gender', 'm'))
        if occupation in ['trader', 'bartender', 'merchant', 'shopkeeper', 'barkeep']:
            new_npc = Trader(name=name, 
                            gender=gender[0], 
                            race=race, 
                            title=npc.get('title', name), 
                            descr=npc.get('descr', ''), 
                            short_descr=npc.get('short_descr', npc.get('description', '')), 
                            age=npc.get('age', 0), 
                            personality=npc.get('personality', ''), 
                            occupation=occupation,
                            parse_occupation=parse_occupation or npc.get('parse_occupation', False))
            
            items = npc.get('items', [])
            if not items:
                if occupation in ['bartender', 'barkeep']:
                    food_items = [*generic.generic_drinks, *generic.generic_food]
                    items = random.sample(food_items, random.randint(1, min(npc.get('level', 1) * 3, len(food_items))))
                elif world_items:
                    items = random.sample(world_items, random.randint(1, min(npc.get('level', 1) * 3, len(world_items))))
            
            will_buy = npc.get('will_buy', [])
            if not will_buy and world_items:
                will_buy = random.sample(world_items, random.randint(0, min(npc.get('level', 1) * 3, len(world_items))))
            new_npc.setup_shop_items([load_item(item) for item in items], will_buy=will_buy)
        else:
            new_npc = StationaryNpc(name=name, 
                                gender=gender[0], 
                                race=race, 
                                title=npc.get('title', name), 
                                descr=npc.get('descr', ''), 
                                short_descr=npc.get('short_descr', npc.get('description', '')), 
                                age=npc.get('age', 0), 
                                personality=npc.get('personality', ''), 
                                occupation=occupation,
                                parse_occupation=parse_occupation or npc.get('parse_occupation', False))
        new_npc.aliases.add(name.split(' ')[0].lower())
        if new_npc.stats.weapon_skills.get(WeaponType.UNARMED) < 1:
            new_npc.stats.weapon_skills.set(WeaponType.UNARMED, random.randint(10, 30))
    else:
        gender = lang.validate_gender(npc.get('gender', 'm'))
        new_npc = StationaryMob(name=npc['name'], 
                            gender=gender[0], 
                            race=race, 
                            title=npc.get('title', npc['name']), 
                            descr=npc.get('descr', ''), 
                            short_descr=npc.get('short_descr', npc.get('description', '')),
                            occupation=occupation,
                            parse_occupation=parse_occupation or npc.get('parse_occupation', False))
        new_npc.aliases.add(name.split(' ')[0].lower())
        new_npc.stats.weapon_skills.set(WeaponType.UNARMED, random.randint(10, 30))
        

    if npc.get('stats', None):
        new_npc.stats = load_stats(npc['stats'])
    new_npc.stats.level = npc.get('level', 1)

    if npc.get('memory', None):
        new_npc.load_memory(npc['memory'])

    new_npc.autonomous = npc.get('autonomous', False)
    new_npc.aggressive = npc.get('aggressive', False)

    # traders already received their items as shop stock via setup_shop_items
    # (which fills the inventory); inserting them again would duplicate every
    # item
    if npc.get('items', None) and not isinstance(new_npc, Trader):
        for item in npc['items']:
            loaded_item = None
            if item['name'] in world_items:
                loaded_item = load_item(replace_items_with_world_items([item], world_items)[0])
            else:
                loaded_item = load_item(item)
            new_npc.insert(loaded_item, new_npc)

    if parse_occupation and new_npc.stats.bodytype in wearable.dressable_body_types:
        equip_npc(new_npc, world_items)

    if npc.get('quest', None) and isinstance(new_npc, LivingNpc):
        try:
            new_npc.quest = quest_from_dict(npc['quest'], default_giver=new_npc.name)
        except ValueError as exc:
            print(f"Error loading quest for npc {name}: {exc}")
    return new_npc


def _parse_epoch(value) -> Optional[datetime.datetime]:
    """Parse the story config 'epoch' field into a datetime, or None when unset.

    StoryConfig.epoch is an Optional[datetime]; story_config.json stores it as
    an ISO datetime string (as produced by datetime.isoformat, the same format
    the savegame serializer uses), with 0/None meaning 'unset'. Legacy or
    hand-edited files may hold other values (e.g. the int 100 in old fixture
    files); those used to be passed through raw and crash the game clock at
    launch, so anything that is not a parseable datetime string is treated as
    'unset' instead of raising.
    """
    if not value:
        return None
    if isinstance(value, datetime.datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.datetime.fromisoformat(value)
        except ValueError:
            return None
    return None


def load_story_config(json_file: dict):
    config = StoryConfig()
    config.name = json_file['name']
    config.author = json_file['author']
    config.author_address = json_file['author_address']
    config.version = str(json_file.get('version', config.version))
    supported_modes = []
    for mode in json_file['supported_modes']:
        supported_modes.append(GameMode[mode])
    config.supported_modes = set(supported_modes)
    config.player_name = json_file['player_name']
    config.player_gender = json_file['player_gender']
    config.player_race = json_file['player_race']
    config.playable_races = {"human"}
    config.player_money = json_file['player_money']
    config.money_type = MoneyType[json_file['money_type']]
    config.server_tick_method = TickMethod[json_file['server_tick_method']]
    config.server_tick_time = json_file['server_tick_time']
    config.gametime_to_realtime = json_file['gametime_to_realtime']
    config.display_gametime = json_file['display_gametime']
    config.startlocation_player = json_file['startlocation_player']
    config.startlocation_wizard = json_file['startlocation_wizard']
    config.zones = json_file['zones']
    config.server_mode = GameMode[json_file['server_mode']]
    config.npcs = json_file.get('npcs', '')
    config.items = json_file.get('items', '')
    context = json_file.get('context', '')
    if isinstance(context, dict):
        config.context = StoryContext().from_json(context)
    else:
        config.context = context
    config.beats = load_beats(json_file['beats']) if json_file.get('beats') else []
    config.type = json_file.get('type', '')
    config.world_info = json_file.get('world_info', '')
    config.world_mood = json_file.get('world_mood', config.world_mood)
    config.combat_type = json_file.get('combat_type', config.combat_type)
    parsed_combat_type = parse_combat_type(config.combat_type)
    config.lethal = json_file.get('lethal', parsed_combat_type.lethal_by_default if parsed_combat_type else True)
    config.custom_resources = json_file.get('custom_resources', config.custom_resources)
    config.image_gen = json_file.get('image_gen', config.image_gen)
    config.epoch = _parse_epoch(json_file.get('epoch'))
    config.day_night = json_file.get('day_night', config.day_night)
    config.random_events = coerce_random_event_chance(json_file.get('random_events', config.random_events))
    config.description = json_file.get('description', '')
    config.tags = json_file.get('tags', [])
    config.llamatale_min_version = json_file.get('llamatale_min_version', '')
    config.contains_code = json_file.get('contains_code', False)
    config.include_memories = json_file.get('include_memories', False)
    return config

def save_story_config(config: StoryConfig) -> dict:
    json_file = {}
    json_file['name'] = config.name
    json_file['author'] = config.author
    json_file['author_address'] = config.author_address
    json_file['version'] = config.version
    json_file['supported_modes'] = []
    for mode in config.supported_modes:
        json_file['supported_modes'].append(mode.name)
    json_file['player_name'] = config.player_name
    json_file['player_gender'] = config.player_gender
    json_file['player_race'] = config.player_race
    json_file['player_money'] = config.player_money
    json_file['money_type'] = config.money_type.name
    json_file['server_tick_method'] = config.server_tick_method.name
    json_file['server_tick_time'] = config.server_tick_time
    json_file['gametime_to_realtime'] = config.gametime_to_realtime
    json_file['display_gametime'] = config.display_gametime
    json_file['startlocation_player'] = config.startlocation_player
    json_file['startlocation_wizard'] = config.startlocation_wizard
    json_file['zones'] = config.zones
    json_file['server_mode'] = config.server_mode.name
    json_file['npcs'] = config.npcs
    json_file['items'] = config.items
    json_file['context'] = config.context
    json_file['type'] = config.type
    json_file['world_info'] = config.world_info
    json_file['world_mood'] = config.world_mood
    json_file['combat_type'] = config.combat_type
    json_file['lethal'] = config.lethal
    json_file['context'] = config.context if isinstance(config.context, str) else config.context.to_json()
    json_file['beats'] = [beat.to_json() if isinstance(beat, Beat) else beat for beat in config.beats]
    json_file['custom_resources'] = config.custom_resources
    json_file['image_gen'] = config.image_gen
    json_file['epoch'] = config.epoch.isoformat() if isinstance(config.epoch, datetime.datetime) else 0
    json_file['day_night'] = config.day_night
    json_file['random_events'] = config.random_events
    json_file['description'] = config.description
    json_file['tags'] = config.tags
    json_file['llamatale_min_version'] = config.llamatale_min_version
    json_file['contains_code'] = config.contains_code
    json_file['include_memories'] = config.include_memories
    return json_file


def remove_special_chars(message: str):
    return re.sub('[^A-Za-z0-9 .,_\'\"]+', '', message)
        
def trim_response(message: str):
    """ Removes special chars from response"""
    if not message:
        return ''
    enders = [' ', '!', '?', '`', '*', '"', ')', '}', '`', ']', '\n']
    starters = [' ', '`', '*', '"', '(', '{', '`', '[', '\n']

    while message and message[0] in starters:
        message = message[1:]

    while message and message[-1] in enders:
        message = message[:-1]
    
    return message

# These are related to LLM generated content

def connect_location_to_exit(location_to: Location, location_from: Location, exit_from: Exit):
    """ Creates an exit back from location_to to location_from
        Will try to use the opposite direction, if possible"""
    try:
        exit_back = location_to.exits[location_from.name]
    except KeyError:
        directions = [location_from.name]
        for dir in [exit_from.name, exit_from.aliases]:
            opposite = opposite_direction(dir)
            if opposite != None:
                directions.append(opposite)
                break

        exit_back = Exit(directions=directions, 
                         target_location=location_from, 
                         short_descr=f'You can see {location_from.name}') # need exit descs
    location_to.add_exits([exit_back])

def opposite_direction(direction: str):
    """ Returns the opposite direction of the supplied direction. Thanks copilot!"""
    if direction == 'north':
        return 'south'
    if direction == 'south':
        return 'north'
    if direction == 'east':
        return 'west'
    if direction == 'west':
        return 'east'
    if direction == 'up':
        return 'down'
    if direction == 'down':
        return 'up'
    if direction == 'in':
        return 'out'
    if direction == 'out':
        return 'in'
    if direction == 'northeast':
        return 'southwest'
    if direction == 'southwest':
        return 'northeast'
    if direction == 'northwest':
        return 'southeast'
    if direction == 'southeast':
        return 'northwest'
    return None

def parse_generated_exits(exits: list, exit_location_name: str, location: Location, neighbor_locations: dict = {}):
    """
        Parses a json dict for new locations and exits
        Returns list of new locations and exits
    """
    new_locations = []
    new_exits = []
    occupied_directions = []
    
    for exit in location.exits.values():
        for dir in exit.names:
            occupied_directions.append(dir)
    for exit in exits:
        dir = validate_direction(exit.get('direction', ''))
        if not dir:
            continue
        if dir not in occupied_directions:
            occupied_directions.append(dir)
        else:
            dir = _select_non_occupied_direction(occupied_directions)
            occupied_directions.append(dir)
            exit['direction'] = dir
            
    for exit in exits:
        direction = validate_direction(exit.get('direction', ''))
        if exit.get('name', None) is None:
            # With JSON grammar, exits are sometimes generated without name. So until that is fixed,
            # we'll do a work-around
            description = exit.get('description', 'short_descr')
            if description.startswith('A '):
                description.replace('A ', '')
            exit.name = description.split(' ')[:2]
        if exit.get('direction', '') in neighbor_locations.keys():
            # connect to existing location. No new location needed
            neighbor = neighbor_locations[direction] # type: Location
            new_exit = Exit(directions=[neighbor.name, direction], target_location=neighbor, short_descr= f'To the {direction} you see {neighbor.name}.')
            connect_location_to_exit(neighbor, location, new_exit)
            _maybe_attach_trap(new_exit, exit)
            new_exits.append(new_exit)
        elif exit['name'] != exit_location_name:
            # create location
            new_location = Location(exit['name'].replace('the ', '').replace('The ', ''))
            
            directions_to = [new_location.name]
            directions_from = [location.name]
            if direction:
                new_location.world_location = coordinates_from_direction(location.world_location, direction)
                directions_to.append(direction)
                opposite = opposite_direction(direction)
                if opposite:  # Only append if opposite direction is not None
                    directions_from.append(opposite)

            new_location.built = False
            new_location.generated = True
            # Ensure we have a valid direction before using it in description
            has_return_direction = len(directions_from) > 1 and directions_from[1]
            from_description = f'To the {directions_from[1]} you see {location.name}.' if has_return_direction else f'You see {location.name}.'
            exit_back = Exit(directions=directions_from, 
                    target_location=location, 
                    short_descr=from_description)
            new_location.add_exits([exit_back])
            exit_description = exit.get('short_descr', new_location.name).lower()
            has_to_direction = len(directions_to) > 1 and directions_to[1]
            to_description = f'To the {directions_to[1]} you see {exit_description}' if has_to_direction else f'You see {exit_description}.'
            exit_to = Exit(directions=directions_to, 
                            target_location=new_location, 
                            short_descr=to_description, 
                            enter_msg=exit.get('enter_msg', ''))
            _maybe_attach_trap(exit_to, exit)
            new_exits.append(exit_to)
            new_locations.append(new_location)
                
    return new_locations, new_exits

def _select_non_occupied_direction(occupied_directions: list[str]):
    """ Selects a direction that is not occupied by an exit"""
    for dir in ['north', 'south', 'east', 'west', 'northeast', 'northwest', 'southeast', 'southwest', 'up', 'down']:
        if dir not in occupied_directions:
            return dir
    # If all standard directions are occupied, return 'north' as a fallback
    # This shouldn't happen in normal gameplay but prevents None from being returned
    return 'north'
        
def coordinates_from_direction(coord: Coord, direction: str) -> Coord:
    """ Returns coordinates for a new location based on the direction and location"""
    x = coord.x
    y = coord.y
    z = coord.z
    if direction == 'north':
        y = y + 1
    elif direction == 'south':
        y = y - 1
    elif direction == 'east':
        x = x + 1
    elif direction == 'west':
        x = x - 1
    elif direction == 'up':
        z = z + 1
    elif direction == 'down':
        z = z - 1
    elif direction == 'northeast':
        x = x + 1
        y = y + 1
    elif direction == 'northwest':
        x = x - 1
        y = y + 1
    elif direction == 'southeast':
        x = x + 1
        y = y - 1
    elif direction == 'southwest':
        x = x - 1
        y = y - 1
    return Coord(x, y, z)

def direction_from_coordinates(direction: Coord):
    """ Returns a direction based on the coordinates"""
    if direction.x == 1:
        return 'east'
    if direction.x == -1:
        return 'west'
    if direction.y == -1:
        return 'north'
    if direction.y == 1:
        return 'south'
    if direction.z == 1:
        return 'up'
    if direction.z == -1:
        return 'down'
    return None

def mood_string_from_int(mood: int):
    """ Returns a mood string based on the supplied int"""

    if mood == None or mood == 0:
        return ' neutral'
    
    base_mood = 'friendly' if mood > 0 else 'hostile'
    
    if abs(mood) > 4:
        return f' uttermost {base_mood}'
    if abs(mood) > 3:
        return f' extremely {base_mood}'
    elif abs(mood) > 2:
        return f' very {base_mood}'
    elif abs(mood) > 1:
        return f' {base_mood}'
    else:
        return f' slightly {base_mood}'
    
def mood_string_to_int(mood: str):
    """ Returns an int from a mood description"""
    if mood.startswith('uttermost'):
        return 5 if mood.endswith('friendly') else -5
    if mood.startswith('extremely'):
        return 4 if mood.endswith('friendly') else -4
    if mood.startswith('very'):
        return 3 if mood.endswith('friendly') else -3
    if mood.startswith('friendly'):
        return 2
    if mood.startswith('hostile'):
        return -2
    if mood.startswith('neutral'):
        return 0
    return 1 if mood.endswith('friendly') else -1

def replace_items_with_world_items(items: list, world_items: list) -> list:
    """ Replaces items in a list with world items"""
    new_items = []
    for item in items:
        if isinstance(item, str):
            for world_item in world_items:
                if item.lower() == world_item['name'].lower():
                    new_items.append(world_item.copy())
        elif isinstance(item, dict):
            new_items.append(item)
    return new_items

def replace_creature_with_world_creature(creatures: list, world_creatures: list) -> list:
    """ Replaces creature with world creature"""
    new_creatures = []
    for creature in creatures:
        if isinstance(creature, str):
            for world_creature in world_creatures:
                if creature.lower() == world_creature['name'].lower():
                    new_creatures.append(world_creature)
        else:
            new_creatures.append(creature)
    return new_creatures

def save_npcs(creatures: list) -> dict:
    npcs = {}
    npc : Living
    for npc in creatures:
        stored_npc = {}
        stored_npc['location'] = npc.location.name
        stored_npc['name'] = npc.name.capitalize()
        stored_npc['title'] = npc.title
        stored_npc['aliases'] = list(npc.aliases)
        stored_npc['short_descr'] = npc.short_description
        stored_npc['descr'] = npc.description
        stored_npc['personality'] = npc.personality
        stored_npc['occupation'] = npc.occupation
        stored_npc['age'] = npc.age
        stored_npc['items'] = save_items(npc.inventory)

        if isinstance(npc, StationaryMob):
            stored_npc['type'] = 'Mob'
        elif isinstance(npc, LivingNpc):
            # StationaryNpc, Trader/Shopkeeper and other LivingNpc subclasses
            # all load back through the 'Npc' branch of load_npc (traders are
            # re-identified by their occupation there)
            stored_npc['type'] = 'Npc'
        if npc.stats:
            stored_npc['race'] = npc.stats.race
            stored_npc['gender'] = lang.gender_string(npc.gender)
            stored_npc['title'] = npc.title
            stored_npc['descr'] = npc.description
            stored_npc['short_descr'] = npc.short_description
            stored_npc['level'] = npc.stats.level
            stored_npc['stats'] = save_stats(npc.stats)

        if isinstance(npc, LivingNpc):
            stored_npc['memory'] = npc.dump_memory()
            stored_npc['goal'] = npc.goal
            stored_npc['autonomous'] = npc.autonomous
            stored_npc['aggressive'] = npc.aggressive
            if npc.quest:
                stored_npc['quest'] = quest_to_dict(npc.quest)

        
        npcs[npc.name.lower()] = stored_npc
    return npcs

def save_stats(stats: Stats) -> dict:
    json_stats = {}
    json_stats['ac'] = stats.ac
    json_stats['hp'] = stats.hp
    json_stats['max_hp'] = stats.max_hp
    json_stats['level'] = stats.level
    json_stats['weapon_skills'] = stats.weapon_skills.to_json()
    json_stats['magic_skills'] = stats.magic_skills.to_json()
    json_stats['skills'] = stats.skills.to_json()
    json_stats['gender'] = stats.gender = 'n'
    json_stats['alignment'] = stats.alignment
    json_stats['weight'] = stats.weight
    json_stats['level'] = stats.level
    json_stats['xp'] = stats.xp
    json_stats['strength'] = stats.strength
    json_stats['dexterity'] = stats.dexterity
    json_stats['unarmed_attack'] = stats.unarmed_attack.name.upper()
    json_stats['race'] = stats.race
    json_stats['bodytype'] = stats.bodytype.name.upper()
    return json_stats


def load_stats(json_stats: dict) -> Stats:
    stats = Stats()
    stats.ac = json_stats.get('ac')
    stats.hp = json_stats.get('hp')
    stats.max_hp = json_stats.get('max_hp')
    stats.level = json_stats.get('level', 1)
    stats.gender = json_stats.get('gender')
    stats.alignment = json_stats.get('alignment')
    stats.weight = json_stats.get('weight')
    stats.level = json_stats.get('level', 1)
    stats.xp = json_stats.get('xp')
    stats.strength = json_stats.get('strength')
    stats.dexterity = json_stats.get('dexterity')
    stats.race = json_stats.get('race', 'human')
    if json_stats.get('bodytype', None):
        stats.bodytype = BodyType[json_stats['bodytype'].upper()]
    if json_stats.get('unarmed_attack', None):
        stats.unarmed_attack = Weapon(UnarmedAttack[json_stats['unarmed_attack'].upper()], WeaponType.UNARMED)
    if json_stats.get('weapon_skills', None):
        json_skills = json_stats['weapon_skills'] # type: dict
        for skill in json_skills.keys():
            int_skill = int(skill)
            stats.weapon_skills[WeaponType(int_skill)] = json_skills[skill]
    if json_stats.get('magic_skills', None):
        json_skills = json_stats['magic_skills'] # type: dict
        for skill in json_skills.keys():
            int_skill = int(skill)
            stats.magic_skills.set(MagicType(int_skill), json_skills[skill])
    if json_stats.get('skills', None):
        json_skills = json_stats['skills'] # type: dict
        for skill in json_skills.keys():
            int_skill = int(skill)
            stats.skills.set(SkillType(int_skill), json_skills[skill])
    return stats
    
def save_items(items: List[Item]) -> list[dict]:
    json_items = []
    for item in items: 
        json_item = item.to_dict()
        item_type = item.__class__.__name__
        json_item['type'] = item_type
        
        if item_type == 'Food' or item_type == 'Drink':
            json_item['poisoned'] = item.poisoned
        # traps live in story_data under the "trap" key (tale/traps.py TRAP_KEY);
        # serialize the block so they survive a save/load round-trip.
        # (TrapItem.to_dict already includes it.)
        trap = item.story_data.get('trap')
        if trap and 'trap' not in json_item:
            json_item['trap'] = trap
        json_items.append(json_item)
    return json_items

def save_locations(locations: List[Location]) -> dict:
    json_locations = []
    for location in locations:
        json_location = {}
        json_location['name'] = location.name
        json_location['descr'] = location.description
        json_location['short_descr'] = location.short_description
        json_location['exits'] = []
        json_location['world_location'] = location.world_location.as_tuple()
        json_location['built'] = location.built
        json_location['indoors'] = location.indoors
        json_location['concealment'] = location.concealment
        trap = location.story_data.get('trap')
        if trap:
            json_location['trap'] = trap
        exits = []
        for exit in location.exits.values():
            json_exit = {}
            # the exit's own name is lowercased by MudObject; the pairing key
            # on load is the target location's name, which preserves case
            target = exit.target
            if target is None or target is _limbo:
                json_exit['name'] = exit._target_str or exit.name
            else:
                json_exit['name'] = target.name
            json_exit['short_descr'] = exit.short_description
            json_exit['long_descr'] = exit.description
            json_exit['direction'] = next(iter(exit.aliases)) if exit.aliases else '' # not pretty, but works
            trap = exit.story_data.get('trap')
            if trap:
                json_exit['trap'] = trap
            exits.append(json_exit)
        json_location['exits'] = list({exit['name']: exit for exit in exits}.values())
        json_location['items'] = save_items(location.items)
        json_locations.append(json_location)
    return json_locations

def load_mob_spawners(json_spawners: list, locations: dict, creatures: list, world_items: list) -> list:
    spawners = []
    for spawner in json_spawners:
        location = locations[spawner['location']]
        if not location:
            print(f"Location {spawner['location']} not found")
            continue
        mob_type = spawner['mob_type']
        mob = None
        for creature in creatures:
            if creature['name'] == mob_type:
                mob = creature
                break
        if not mob:
            print(f"Mob {mob_type} not in catalogue")
            continue
        drop_items = spawner.get('drop_items', [])
        loaded_drop_items = []
        item_probabilities = []
        if drop_items:
            loaded_drop_items = []
            for item in drop_items:
                for world_item in world_items:
                    if item.lower() == world_item['name'].lower():
                        loaded_drop_items.append(load_item(world_item))
            item_probabilities = spawner.get('drop_item_probabilities', [])
                
        mob_spawner = MobSpawner(mob, location, spawner['spawn_rate'], spawner['spawn_limit'], drop_items=loaded_drop_items, drop_item_probabilities=item_probabilities)
        spawners.append(mob_spawner)
    return spawners

def load_item_spawners(json_spawners: list, zones: dict, world_items: list) -> list:
    spawners = []
    for spawner in json_spawners:
        zone = zones[spawner['zone']]
        if not zone:
            print(f"Zone {spawner['zone']} not found")
            continue
        items = spawner['items']
        
        loaded_items = []
        
        for item in items:
            world_item = None
            for world_item in world_items:
                if item.lower() == world_item['name'].lower():
                    loaded_items.append(world_item)
                    break
            if not world_item:
                print(f"Item {item} not in catalogue")
            continue
        container = None
        if spawner.get('container', None):
            container = world_items[spawner['container']]
        item_spawner = ItemSpawner(zone=zone, spawn_rate=spawner['spawn_rate'], container=container, max_items=spawner['max_items'], items=loaded_items, item_probabilities=spawner['item_probabilities'])
        spawners.append(item_spawner)
    return spawners

def validate_direction(direction: str):
    """ Asserts that the direction is valid"""
    valid_directions = ['north', 'south', 'east', 'west', 'up', 'down', 'northeast', 'northwest', 'southeast', 'southwest', 'in', 'out']
    if not direction:
        return None
    if direction.lower() in valid_directions:
        return direction.lower()
    if direction == 'n':
        return 'north'
    if direction == 's':
        return 'south'
    if direction == 'e':
        return 'east'
    if direction == 'w':
        return 'west'
    if direction == 'u':
        return 'up'
    if direction == 'd':
        return 'down'
    if direction == 'ne':
        return 'northeast'
    if direction == 'nw':
        return 'northwest'
    if direction == 'se':
        return 'southeast'
    if direction == 'sw':
        return 'southwest'
    return None