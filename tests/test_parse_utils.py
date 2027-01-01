import datetime
import datetime
import json
import pytest
from typing import List
from tale import load_items, util
from tale.base import Exit, Living, Location, Weapon, Wearable
from tale.coord import Coord
from tale.driver_if import IFDriver
from tale.item_spawner import ItemSpawner
from tale.items.basic import Boxlike, Drink, Food, Health
from tale.mob_spawner import MobSpawner
from tale.llm.responses.ActionResponse import ActionResponse
from tale.llm.schemas import ActionSchema
from tale.npc_defs import StationaryMob, StationaryNpc, Trader
from tale.quest import Quest, QuestStatus, QuestType, quest_from_dict, quest_to_dict
from tale.races import BodyType
from tale.story import GameMode, MoneyType, StoryConfig, coerce_random_event_chance, DEFAULT_RANDOM_EVENT_CHANCE
from tale.skills.weapon_type import WeaponType
from tale.story_context import StoryContext
from tale.wearable import WearLocation
from tale.zone import Zone
import tale.parse_utils as parse_utils


class TestParseUtils():

    
    def test_load_json(self):
        assert(parse_utils.load_json("tests/files/test.json"))
        
    def test_load_story_config(self):
        config_json = parse_utils.load_json("tests/files/test_story_config.json")
        config = parse_utils.load_story_config(config_json)
        assert(config)
        assert(config.name == 'Test Story Config 3')
        assert(config.money_type == MoneyType.NOTHING)
        assert(config.supported_modes == {GameMode.IF})
        assert(config.zones == ["test zone"])

        config.context = StoryContext().from_json({'base_story': 'Base context', 'current_context': 'Current context'})

        stored_config = parse_utils.save_story_config(config)

        new_config = parse_utils.load_story_config(stored_config)
        assert(isinstance(new_config.context, StoryContext))

    def test_coerce_random_event_chance(self):
        assert coerce_random_event_chance(True) == DEFAULT_RANDOM_EVENT_CHANCE
        assert coerce_random_event_chance(False) == 0.0
        assert coerce_random_event_chance(0.2) == 0.2
        assert coerce_random_event_chance(0) == 0.0
        assert coerce_random_event_chance(5) == 1.0        # clamped to [0, 1]
        assert coerce_random_event_chance(-1) == 0.0       # clamped
        assert coerce_random_event_chance("0.3") == 0.3
        assert coerce_random_event_chance("nonsense") == 0.0
        assert coerce_random_event_chance(None) == 0.0

    def test_load_story_config_random_events_coercion(self):
        # legacy boolean configs and float chances both load correctly
        base = parse_utils.load_json("tests/files/test_story_config.json")
        for value, expected in ((True, DEFAULT_RANDOM_EVENT_CHANCE), (False, 0.0),
                                (0.1, 0.1), (2, 1.0), (-1, 0.0)):
            data = dict(base)
            data['random_events'] = value
            config = parse_utils.load_story_config(data)
            assert config.random_events == expected, value
        # unspecified means disabled
        data = dict(base)
        data.pop('random_events', None)
        config = parse_utils.load_story_config(data)
        assert config.random_events == 0.0

    def test_story_config_version_roundtrip(self):
        # regression: load_story_config hardcoded version "1.0", discarding the
        # version stored in the file, so every load reset the story version
        config_json = parse_utils.load_json("tests/files/test_story_config.json")
        config = parse_utils.load_story_config(config_json)
        assert(config.version == config_json['version'])

        config.version = "2.5"
        stored_config = parse_utils.save_story_config(config)
        assert(stored_config['version'] == "2.5")
        assert(parse_utils.load_story_config(stored_config).version == "2.5")

        # a config file without a version keeps the StoryConfig default
        del stored_config['version']
        assert(parse_utils.load_story_config(stored_config).version == StoryConfig().version)

    def test_story_config_epoch_roundtrip(self):
        # regression: load_story_config passed the raw 'epoch' value through and
        # save_story_config always wrote 0, so a truthy non-datetime epoch (the
        # legacy int 100 in tests/files/world_story) crashed the game clock at
        # launch ('int' object has no attribute 'hour') and real epochs were
        # silently discarded on every save
        config_json = parse_utils.load_json("tests/files/test_story_config.json")

        # unset and legacy values load as None instead of crashing later
        assert(parse_utils.load_story_config(config_json).epoch is None)   # fixture has epoch 0
        legacy = dict(config_json, epoch=100)
        assert(parse_utils.load_story_config(legacy).epoch is None)
        garbage = dict(config_json, epoch="not-a-date")
        assert(parse_utils.load_story_config(garbage).epoch is None)
        # the legacy fixture that used to crash a day/night story at launch
        world_story = parse_utils.load_json("tests/files/world_story/story_config.json")
        assert(world_story['epoch'] == 100)
        assert(parse_utils.load_story_config(world_story).epoch is None)

        # a valid ISO datetime string loads as a datetime
        iso = dict(config_json, epoch="2026-01-02T03:04:05.000006")
        assert(parse_utils.load_story_config(iso).epoch == datetime.datetime(2026, 1, 2, 3, 4, 5, 6))

        # saving writes the real epoch as an ISO string and it round-trips
        config = parse_utils.load_story_config(config_json)
        config.epoch = datetime.datetime(2026, 1, 2, 3, 4, 5)
        stored_config = parse_utils.save_story_config(config)
        assert(stored_config['epoch'] == "2026-01-02T03:04:05")
        assert(parse_utils.load_story_config(stored_config).epoch == config.epoch)

        # unset (and junk) epochs save as 0, the value existing files use
        config.epoch = None
        assert(parse_utils.save_story_config(config)['epoch'] == 0)
        config.epoch = 100
        assert(parse_utils.save_story_config(config)['epoch'] == 0)

    def test_story_config_combat_type_roundtrip(self):
        config_json = parse_utils.load_json("tests/files/test_story_config.json")
        config = parse_utils.load_story_config(config_json)
        # absent keys: historical/lethal defaults, old savegames stay compatible
        assert(config.combat_type == 'historical')
        assert(config.lethal is True)

        config.combat_type = 'sparring'
        config.lethal = False
        stored_config = parse_utils.save_story_config(config)
        assert(stored_config['combat_type'] == 'sparring')
        assert(stored_config['lethal'] is False)

        new_config = parse_utils.load_story_config(stored_config)
        assert(new_config.combat_type == 'sparring')
        assert(new_config.lethal is False)

        # combat_type set without lethal: lethality defaults from the tone
        legacy = {key: value for key, value in stored_config.items() if key not in ('combat_type', 'lethal')}
        assert(parse_utils.load_story_config(legacy).lethal is True)
        only_type = dict(legacy)
        only_type['combat_type'] = 'non-lethal'
        assert(parse_utils.load_story_config(only_type).lethal is False)
        
    def test_connect_location_to_exit(self):
        """ This simulates a room having been generated before"""

        cave_entrance = Location('Cave entrance', 'A dark cave entrance')
        new_location = Location('Royal grotto', 'A small grotto, fit for a kobold king')
        exit_to = Exit(directions=['north', 'Royal grotto'], target_location=new_location, short_descr='There\'s an opening that leads deeper into the cave', enter_msg='You enter the small crevice')
        cave_entrance.add_exits([exit_to])
        # the room has now been 'built' and is being added to story
        parse_utils.connect_location_to_exit(new_location, cave_entrance, exit_to)
        assert(len(cave_entrance.exits) == 2)
        assert(cave_entrance.exits['north'].target == new_location)
        assert(cave_entrance.exits['Royal grotto'].target == new_location)
        assert(len(new_location.exits) == 2)
        
        assert(new_location.exits['south'].target == cave_entrance)
        assert(new_location.exits['cave entrance'].target == cave_entrance)
        assert(new_location.exits['cave entrance'].short_description == f'You can see {cave_entrance.name}')

    def test_opposite_direction(self):
        assert(parse_utils.opposite_direction('north') == 'south')
        assert(parse_utils.opposite_direction('south') == 'north')
        assert(parse_utils.opposite_direction('east') == 'west')
        assert(parse_utils.opposite_direction('west') == 'east')
        assert(parse_utils.opposite_direction('up') == 'down')
        assert(parse_utils.opposite_direction('down') == 'up')
        assert(parse_utils.opposite_direction('in') == 'out')
        assert(parse_utils.opposite_direction('out') == 'in')
        assert(parse_utils.opposite_direction('hubwards') == None)

    def test_parse_generated_exits(self):
        exits = json.loads('{"exits": [{"name": "The Glacier", "short_descr": "A treacherous path leads up to the icy expanse, the sound of creaking ice echoing in the distance", "enter_msg":"You enter the glacier"}, {"name": "The Cave", "short_descr": "A dark opening in the side of the mountain, rumored to be home to a mysterious creature"}, {"name": "The Forest", "short_descr": "A dense thicket of trees looms in the distance, their branches swaying in the wind"}]}')
        exit_location_name = 'Entrance'
        location = Location(name='Outside')
        new_locations, parsed_exits = parse_utils.parse_generated_exits(exits=exits.get('exits'), 
                                                                        exit_location_name=exit_location_name, 
                                                                        location=location)
        assert(len(new_locations) == 3)
        assert(new_locations[0].name == 'Glacier')
        assert(new_locations[1].name == 'Cave')
        assert(new_locations[2].name == 'Forest')
        assert(len(parsed_exits) == 3)
        assert(parsed_exits[0].name == 'glacier')
        assert(parsed_exits[1].name == 'cave')
        assert(parsed_exits[2].name == 'forest')
        assert(parsed_exits[0].short_description == 'You see a treacherous path leads up to the icy expanse, the sound of creaking ice echoing in the distance.')
        assert(parsed_exits[1].short_description == 'You see a dark opening in the side of the mountain, rumored to be home to a mysterious creature.')
        assert(parsed_exits[2].short_description == 'You see a dense thicket of trees looms in the distance, their branches swaying in the wind.')
        assert(parsed_exits[0].enter_msg == 'You enter the glacier')

    def test_parse_generated_exits_duplicate_direction(self):
        exits = json.loads('{"exits": [{"name": "The Glacier", "direction": "north", "short_descr": "A treacherous path."}, {"name": "The Cave", "direction": "north", "short_descr": "A dark opening."}]}')
        exit_location_name = 'Entrance'
        location = Location(name='Outside')
        new_locations, parsed_exits = parse_utils.parse_generated_exits(exits=exits.get('exits'), 
                                                                        exit_location_name=exit_location_name, 
                                                                        location=location)
        location.add_exits(parsed_exits)
        assert(len(parsed_exits) == 2)
        assert(parsed_exits[0].names == ['glacier', 'north'])
        assert(parsed_exits[0].short_description == 'To the north you see a treacherous path.')
        assert(parsed_exits[1].names == ['cave', 'south'])
        assert(parsed_exits[1].short_description == 'To the south you see a dark opening.')
        
        exits2 = json.loads('{"exits": [{"name": "The Ice Cliff", "direction": "north", "short_descr": "A steep fall."}, {"name": "The Icicle Forest", "direction": "east", "short_descr": "A forest of ice."}]}')

        new_locations, parsed_exits = parse_utils.parse_generated_exits(exits=exits2.get('exits'),
                                                                        exit_location_name='cave',
                                                                        location=new_locations[1])

        assert(parsed_exits[0].names == ['ice cliff', 'south'])
        assert(parsed_exits[1].names == ['icicle forest', 'east'])

    def test_parse_generated_exits_existing_location(self):
        exits = json.loads('{"exits": [{"name": "The Glacier", "direction": "north", "short_descr": "A treacherous path leads up to the icy expanse, the sound of creaking ice echoing in the distance.", "enter_msg":"You enter the glacier"}, {"name": "The Cave", "direction": "east", "short_descr": "A dark opening in the side of the mountain, rumored to be home to a mysterious creature."}]}')
        exit_location_name = 'Entrance'
        location = Location(name='Outside')
        existing_location = dict()
        existing_location["east"] = Location(name='The Forest')
        new_locations, parsed_exits = parse_utils.parse_generated_exits(exits=exits.get('exits'), 
                                                                        exit_location_name=exit_location_name, 
                                                                        location=location, 
                                                                        neighbor_locations=existing_location)
        assert(len(new_locations) == 1)
        assert(new_locations[0].name == 'Glacier')
        assert(len(parsed_exits) == 2)
        assert(parsed_exits[0].name == 'glacier')
        assert(parsed_exits[1].name == 'the forest')
        assert(parsed_exits[0].short_description == 'To the north you see a treacherous path leads up to the icy expanse, the sound of creaking ice echoing in the distance.')
        assert(parsed_exits[1].short_description == 'To the east you see The Forest.')
        assert(parsed_exits[0].enter_msg == 'You enter the glacier')

    def test_parse_generated_exits_no_short_descr(self):
        # Should pick location name if description missing
        exits = json.loads('{"exits": [{"name": "The Glacier", "enter_msg":"You enter the glacier"}]}')
        exit_location_name = 'Entrance'
        location = Location(name='Outside')
        new_locations, parsed_exits = parse_utils.parse_generated_exits(exits=exits.get('exits'), 
                                                                        exit_location_name=exit_location_name, 
                                                                        location=location)
        assert(len(parsed_exits) == 1)
        assert(parsed_exits[0].name == 'glacier')
        assert(parsed_exits[0].short_description == 'You see glacier.')
        assert(parsed_exits[0].enter_msg == 'You enter the glacier')

    def test_parse_abbreviated_direction(self):
        exits = json.loads('{"exits": [{"name": "The Glacier", "direction": "n", "short_descr": "A treacherous path."}]}')
        exit_location_name = 'Entrance'
        location = Location(name='Outside')
        new_locations, parsed_exits = parse_utils.parse_generated_exits(exits=exits.get('exits'), 
                                                                        exit_location_name=exit_location_name, 
                                                                        location=location)
        location.add_exits(parsed_exits)
        assert(len(parsed_exits) == 1)
        assert(parsed_exits[0].names == ['glacier', 'north'])
        assert(parsed_exits[0].short_description == 'To the north you see a treacherous path.')

    def test_coordinates_from_direction(self):
        coord = Coord(0,0,0)
        assert(parse_utils.coordinates_from_direction(coord, 'north') == Coord(0,1,0))
        assert(parse_utils.coordinates_from_direction(coord, 'south') == Coord(0,-1,0))
        assert(parse_utils.coordinates_from_direction(coord, 'east') == Coord(1,0,0))
        assert(parse_utils.coordinates_from_direction(coord, 'west') == Coord(-1,0,0))
        assert(parse_utils.coordinates_from_direction(coord, 'up') == Coord(0,0,1))
        assert(parse_utils.coordinates_from_direction(coord, 'down') == Coord(0,0,-1))
        assert(parse_utils.coordinates_from_direction(coord, 'hubwards') == Coord(0,0,0))

    def test_parse_generated_exits_duplicate_name(self):
        """ Test that location with same name can't be added (and replace an existing location)"""
        zone = Zone('test zone')
        zone.add_location(Location('Glacier', 'A dark cave entrance'))

        exits = json.loads('{"exits": [{"name": "Glacier", "direction": "north", "short_descr": "A treacherous path."}]}')
        exit_location_name = 'Entrance'
        location = Location(name='Outside')
        zone.add_location(location)
        new_locations, parsed_exits = parse_utils.parse_generated_exits(exits=exits.get('exits'), 
                                                                        exit_location_name=exit_location_name, 
                                                                        location=location)
        for loc in new_locations:
            zone.add_location(loc)
        
        assert(len(zone.locations) == 2)

    def test_replace_items_with_world_items(self):
        items = ["sword", "shield", "helmet"]
        world_items = [{"name": "sword", "type": "weapon", "value": 100}, {"name": "shield", "type": "armor", "value": 60}, {"name": "boots", "type": "armor", "value": 50}]

        replaced_items = parse_utils.replace_items_with_world_items(items, world_items)
        assert(len(replaced_items) == 2)
        assert(replaced_items[0]["name"] == "sword")
        assert(replaced_items[0]["value"] == 100)
        assert(replaced_items[1]["name"] == "shield")
        assert(replaced_items[1]["value"] == 60)
        

    def test_replace_creature_with_world_creature(self):
        creatures = ["kobold", "goblin", {"name":"urgokh", "race":"orc"}]
        # creatures have the following format: {"name":"", "body":"", "mass":int(kg), "hp":int, "level":int, "unarmed_attack":One of [FISTS, CLAWS, BITE, TAIL, HOOVES, HORN, TUSKS, BEAK, TALON], "short_descr":""}
        world_creatures = [{"name": "kobold", "body":"Humanoid", "mass":40, "hp":5, "level":1, "unarmed_attack": "FISTS", "short_descr":"A typical kobold"}]
        replaced_creatures = parse_utils.replace_creature_with_world_creature(creatures, world_creatures)
        assert(len(replaced_creatures) == 2)
        assert(replaced_creatures[0]["name"] == "kobold")
        assert(replaced_creatures[0]["body"] == "Humanoid")
        assert(replaced_creatures[0]["mass"] == 40)
        assert(replaced_creatures[0]["hp"] == 5)
        assert(replaced_creatures[0]["level"] == 1)
        assert(replaced_creatures[0]["unarmed_attack"] == "FISTS")
        assert(replaced_creatures[0]["short_descr"] == "A typical kobold")
        assert(replaced_creatures[1] == {'name': 'urgokh', 'race': 'orc'})
          
    def test_parse_basic_items(self):
        items = json.loads('{"items": [{"name": "sword", "type": "Weapon", "value": 100}, {"name": "boots", "type": "Wearable", "value": 50, "ac": 2, "wear_location": "FEET"}, {"name": "ration", "type": "Food", "value": 10, "affects_fullness":10}, {"name": "health_potion", "type": "Health", "value": 10}, {"name":"Bottle of beer", "type":"Drink", "value":10}, {"name":"box", "type":"Container", "value":10}]}')
        parsed_items = load_items.load_items(items['items'])

        assert(len(parsed_items) == 6)
        assert(isinstance(parsed_items["sword"], Weapon))
        assert(parsed_items["sword"])
        assert(isinstance(parsed_items["boots"], Wearable))
        assert(parsed_items["boots"].wear_location == WearLocation.FEET)
        assert(isinstance(parsed_items["ration"], Food))
        assert(parsed_items["ration"].affect_fullness == 10)
        assert(isinstance(parsed_items["health_potion"], Health))
        assert(parsed_items["health_potion"].healing_effect == 10)
        # assert(isinstance(parsed_items[4], Money))
        # assert(parsed_items[4].value == 10)
        # assert(parsed_items[4].name == "10$ bill")
        assert(isinstance(parsed_items["Bottle of beer"], Drink))
        assert(isinstance(parsed_items["box"], Boxlike))

    def test_remove_special_chars(self):
        # regression: the re.sub result was discarded and the input returned unchanged
        assert parse_utils.remove_special_chars('hello world') == 'hello world'
        assert parse_utils.remove_special_chars('take <sword> #now!') == 'take sword now'
        assert parse_utils.remove_special_chars("it's 100% done.") == "it's 100 done."

    def test_trim_response(self):
        response = ' {The Duchess takes a seat next to him.}'

        trimmed = parse_utils.trim_response(response)
        assert(trimmed == 'The Duchess takes a seat next to him.')

        response = ' Duchess gently nuzzles the back of your hand."\n" }]\n'
        trimmed = parse_utils.trim_response(response)
        assert(trimmed == 'Duchess gently nuzzles the back of your hand.')

        response = ''
        trimmed = parse_utils.trim_response(response)
        assert(trimmed == '')

        response = '*'  
        trimmed = parse_utils.trim_response(response)
        assert(trimmed == '')

        response = '\n'  
        trimmed = parse_utils.trim_response(response)
        assert(trimmed == '')

        response = '\n\n'  
        trimmed = parse_utils.trim_response(response)
        assert(trimmed == '')      

    def test_save_and_load_stats(self):
        npc = Living('test', gender='m')
        npc.stats.weapon_skills.set(WeaponType.UNARMED, 10)
        json_stats = parse_utils.save_stats(npc.stats)
        assert(json_stats['unarmed_attack'] == 'FISTS')
        
        loaded_stats = parse_utils.load_stats(json_stats)
        assert(isinstance(loaded_stats.unarmed_attack, Weapon))
        assert(loaded_stats.weapon_skills.get(WeaponType.UNARMED) == 10)
        
    def test_load_mob_spawners(self):
        driver = IFDriver(screen_delay=99, web=True, wizard_override=True)
        driver.game_clock = util.GameDateTime(datetime.datetime(year=2023, month=1, day=1), 1)

        json_spawners = [
            {
                'location': 'Royal grotto',
                'mob_type': 'Kobbo',
                'spawn_rate': 5,
                'spawn_limit': 10,
                'drop_items': [
                    'Sword', 'Potion'
                ],
                'drop_item_probabilities': [0.5, 0.3]
            },
            {
                'location': 'Dark forest',
                'mob_type': 'Goblin',
                'spawn_rate': 3,
                'spawn_limit': 5
            }
        ]
        locations = {
            'Royal grotto': Location('Royal grotto', 'A small grotto, fit for a kobold king'),
            'Dark forest': Location('Dark forest', 'A dense forest shrouded in darkness')
        }
        creatures = [
            {'name': 'Kobbo', 'title': 'Kobbo the King'},
            {'name': 'Goblin', 'title': 'Goblin Warrior'}
        ]
        world_items = [
            {'name': 'Sword', 'type': 'Weapon'},
            {'name': 'Potion', 'type': 'Drink'}
        ]

        spawners = parse_utils.load_mob_spawners(json_spawners, locations, creatures, world_items)

        assert len(spawners) == 2

        assert isinstance(spawners[0], MobSpawner)
        assert spawners[0].mob_type['title'] == 'Kobbo the King'
        assert spawners[0].location.name == 'Royal grotto'
        assert spawners[0].spawn_rate == 5
        assert spawners[0].spawn_limit == 10
        assert len(spawners[0].drop_items) == 2
        assert spawners[0].drop_items[0].title == 'Sword'
        assert spawners[0].drop_items[1].title == 'Potion'
        assert spawners[0].drop_item_probabilities == [0.5, 0.3]

        assert isinstance(spawners[1], MobSpawner)
        assert spawners[1].mob_type['title'] == 'Goblin Warrior'
        assert spawners[1].location.name == 'Dark forest'
        assert spawners[1].spawn_rate == 3
        assert spawners[1].spawn_limit == 5
        assert spawners[1].drop_items == None

    def test_load_item_spawners(self):
        driver = IFDriver(screen_delay=99, web=True, wizard_override=True)
        driver.game_clock = util.GameDateTime(datetime.datetime(year=2023, month=1, day=1), 1)
        driver.moneyfmt = util.MoneyFormatter.create_for(MoneyType.FANTASY)

        json_spawners = [
            {
                'items': ['Sword', 'Potion'],
                'item_probabilities': [0.5, 0.3],
                'zone': 'Royal grotto',
                'spawn_rate': 5,
                'max_items': 10
            },
            {
                'items': ['Gold', 'Potion'],
                'item_probabilities': [0.5, 0.3],
                'zone': 'Dark forest',
                'spawn_rate': 3,
                'max_items': 5
            }
        ]
        zones = {
            'Royal grotto': Zone('Royal grotto'),
            'Dark forest': Zone('Dark forest')
        }
        world_items = [
            {'name': 'Sword', 'type': 'Weapon'},
            {'name': 'Potion', 'type': 'Drink'},
            {'name': 'Gold', 'type': 'Money', 'value': 100}
        ]

        spawners = parse_utils.load_item_spawners(json_spawners, zones, world_items) # type: List[ItemSpawner]

        assert len(spawners) == 2

        assert spawners[0].items[0]['name'] == 'Sword'
        assert spawners[0].items[1]['name'] == 'Potion'
        assert spawners[0].item_probabilities[0] == 0.5
        assert spawners[0].zone.name == 'Royal grotto'
        assert spawners[0].spawn_rate == 5
        assert spawners[0].max_items == 10

        assert spawners[1].items[0]['name'] == 'Gold'
        assert spawners[1].item_probabilities[0] == 0.5
        assert spawners[1].zone.name == 'Dark forest'
        assert spawners[1].spawn_rate == 3
        assert spawners[1].container == None
        assert spawners[1].max_items == 5

    def test_mood_string_from_int(self):
        assert parse_utils.mood_string_from_int(5) == ' uttermost friendly'
        assert parse_utils.mood_string_from_int(0) == ' neutral'
        assert parse_utils.mood_string_from_int(-4) == ' extremely hostile'
        assert parse_utils.mood_string_from_int(None) == ' neutral'

class TestLoadNpcs:

    def setup_method(self):
        self.driver = IFDriver(screen_delay=99, web=True, wizard_override=True)
        self.driver.game_clock = util.GameDateTime(datetime.datetime(year=2023, month=1, day=1), 1)
        self.driver.moneyfmt = util.MoneyFormatter.create_for(MoneyType.MODERN)

    def test_load_npcs(self):
        locations = {}
        locations['Royal grotto'] = Location('Royal grotto', 'A small grotto, fit for a kobold king')
        npcs_json = parse_utils.load_json("tests/files/test_npcs.json")
        npcs = parse_utils.load_npcs(npcs_json, locations=locations)
        assert(len(npcs) == 3)

        npc = npcs['Kobbo']
        assert(npc.title == 'Kobbo the King')
        assert(npc.location == locations['Royal grotto'])
        assert(npc.aliases.pop() == 'kobbo')
        assert(isinstance(npc.stats.unarmed_attack, Weapon))
        npc2 = npcs['generated name']
        assert(npc2.name == 'generated name')
        assert(npc2.title == 'generated name')
        assert(npc2.aliases.pop() == 'generated')
        assert(npc2.location == locations['Royal grotto'])
        npc3 = npcs['name']
        assert(npc3.location == locations['Royal grotto'])
        assert(npc3.name == 'name')

        saved_npcs = parse_utils.save_npcs(npcs.values())

        assert(len(saved_npcs.values()) == 3)
        assert(saved_npcs['kobbo']['name'] == 'Kobbo')
        assert(saved_npcs['kobbo']['title'] == 'Kobbo the King')
        assert(saved_npcs['kobbo']['location'] == 'Royal grotto')

    def test_npc_memory_save_load_roundtrip(self):
        locations = {}
        locations['Royal grotto'] = Location('Royal grotto', 'A small grotto, fit for a kobold king')
        npc = StationaryNpc(name='Kobbo', gender='m', age=42, personality='', race='kobold',
                            title='Kobbo the King', descr='A kobold', short_descr='A kobold')
        npc.location = locations['Royal grotto']
        npc.memory.observe('Kobbo waved at the player')
        npc.memory.set_sentiment('player', 'friendly')
        npc.memory.known_locations['Royal grotto'] = 'A small grotto'
        npc.memory.add_action('Kobbo waved')
        npc.memory.plan([ActionResponse(ActionSchema(action='say', text='hello there'))])
        npc.memory.goal = 'guard the grotto'

        saved_npcs = parse_utils.save_npcs([npc])
        json.dumps(saved_npcs)  # the saved story must be JSON serializable
        assert(saved_npcs['kobbo']['memory']['sentiments'] == {'player': 'friendly'})
        assert('planned_actions' not in saved_npcs['kobbo']['memory'])
        assert('planned_actions' not in saved_npcs['kobbo'])

        loaded_npcs = parse_utils.load_npcs(list(saved_npcs.values()), locations=locations)
        loaded = loaded_npcs['Kobbo']
        assert(loaded.sentiments == {'player': 'friendly'})
        assert(loaded.known_locations == {'Royal grotto': 'A small grotto'})
        assert(loaded.get_observed_events(None) == 'Kobbo waved at the player')
        assert(loaded.action_history == ['Kobbo waved'])
        assert(loaded.goal == 'guard the grotto')
        assert(loaded.planned_actions == [])

    def test_npc_quest_save_load_roundtrip(self):
        locations = {'Royal grotto': Location('Royal grotto', 'A small grotto')}
        npc = StationaryNpc(name='Kobbo', gender='m', age=42, personality='proud',
                            race='kobold', title='Kobbo the King', descr='A kobold',
                            short_descr='A kobold')
        npc.location = locations['Royal grotto']
        npc.quest = Quest(name='Shiny hoard', type=QuestType.GIVE, target='gold ring',
                          reason='It is mine.', giver='Kobbo', reward={'value': 10})
        npc.quest.start()

        saved_npcs = parse_utils.save_npcs([npc])
        json.dumps(saved_npcs)  # the saved story must be JSON serializable
        saved_quest = saved_npcs['kobbo']['quest']
        assert saved_quest['name'] == 'Shiny hoard'
        assert saved_quest['type'] == 'give'
        assert saved_quest['target'] == 'gold ring'
        assert saved_quest['giver'] == 'Kobbo'
        assert saved_quest['reward'] == {'value': 10}
        assert saved_quest['status'] == int(QuestStatus.NOT_COMPLETED)

        loaded_npcs = parse_utils.load_npcs(list(saved_npcs.values()), locations=locations)
        loaded = loaded_npcs['Kobbo']
        assert loaded.quest is not None
        assert loaded.quest.name == 'Shiny hoard'
        assert loaded.quest.type == QuestType.GIVE
        assert loaded.quest.target == 'gold ring'
        assert loaded.quest.reason == 'It is mine.'
        assert loaded.quest.giver == 'Kobbo'
        assert loaded.quest.reward == {'value': 10}
        assert loaded.quest.status == QuestStatus.NOT_COMPLETED

    def test_load_npc_with_malformed_quest(self):
        # a bad quest dict must not take down the whole npc load
        locations = {'Royal grotto': Location('Royal grotto', 'A small grotto')}
        npc = StationaryNpc(name='Kobbo', gender='m', age=42, personality='proud',
                            race='kobold', title='Kobbo the King', descr='A kobold',
                            short_descr='A kobold')
        npc.location = locations['Royal grotto']
        saved_npcs = parse_utils.save_npcs([npc])
        saved_npcs['kobbo']['quest'] = {'type': 'dance', 'target': 'gold ring'}
        loaded_npcs = parse_utils.load_npcs(list(saved_npcs.values()), locations=locations)
        assert 'Kobbo' in loaded_npcs
        assert loaded_npcs['Kobbo'].quest is None

    def test_quest_dict_helpers(self):
        quest = quest_from_dict({'type': 'kill', 'target': 'giant rat'},
                                default_giver='rosa hearthglow')
        assert quest.type == QuestType.KILL
        assert quest.giver == 'rosa hearthglow'
        assert quest.status == QuestStatus.NOT_STARTED
        as_dict = quest_to_dict(quest)
        assert as_dict['type'] == 'kill'
        assert as_dict['status'] == 0
        # status and int type codes round-trip too
        quest.complete()
        restored = quest_from_dict(quest_to_dict(quest))
        assert restored.status == QuestStatus.COMPLETED
        restored = quest_from_dict({'type': 1, 'target': 'rosa', 'status': 2})
        assert restored.type == QuestType.TALK
        assert restored.status == QuestStatus.COMPLETED
        with pytest.raises(ValueError):
            quest_from_dict({'type': 'give'})
        with pytest.raises(ValueError):
            quest_from_dict({'type': 'sing', 'target': 'x'})
        with pytest.raises(ValueError):
            quest_from_dict('not a dict')

    def test_save_load_roundtrip_preserves_npc_types(self):
        # regression: save_npcs wrote inverted types (StationaryNpc -> 'Mob',
        # StationaryMob -> 'Npc') and no type at all for Traders, so one
        # save/load cycle reclassified every npc; personality and age were
        # then dropped because only the 'Npc' load branch reads them.
        # (names here are capitalize()-neutral; name mangling is covered by
        # test_save_load_roundtrip_preserves_names)
        locations = {'Royal grotto': Location('Royal grotto', 'A small grotto')}
        npc = StationaryNpc(name='Kobbo', gender='m', age=42, personality='proud',
                            race='kobold', title='Kobbo the King', descr='A kobold',
                            short_descr='A kobold')
        npc.location = locations['Royal grotto']
        mob = StationaryMob(name='Rat', gender='m', race='rat', descr='A rat',
                            short_descr='A rat')
        mob.location = locations['Royal grotto']
        trader = Trader(name='Rosa', gender='f', age=45, personality='warm',
                        occupation='bartender', race='human', title='Inn keeper',
                        descr='An inn keeper', short_descr='An inn keeper')
        trader.location = locations['Royal grotto']

        saved = parse_utils.save_npcs([npc, mob, trader])
        assert saved['kobbo']['type'] == 'Npc'
        assert saved['rat']['type'] == 'Mob'
        assert saved['rosa']['type'] == 'Npc'

        loaded = parse_utils.load_npcs(list(saved.values()), locations=locations)
        loaded_npc = loaded['Kobbo']
        assert isinstance(loaded_npc, StationaryNpc)
        assert loaded_npc.age == 42
        assert loaded_npc.personality == 'proud'
        loaded_mob = loaded['Rat']
        assert isinstance(loaded_mob, StationaryMob)
        assert not isinstance(loaded_mob, StationaryNpc)
        loaded_trader = loaded['Rosa']
        assert isinstance(loaded_trader, Trader)
        assert loaded_trader.age == 45
        assert loaded_trader.personality == 'warm'

    def test_load_npcs_generated(self):
        npcs_string = '{"npcs": [{"name": "Rosewood Fairy", "sentiment": "friendly", "race": "Fae", "gender": "female", "level": 5, "description": "A delicate creature with wings as soft as rose petals, offering quests and guidance.", "occupation":"healer"}]}'
        npcs = json.loads(npcs_string)
        assert(len(npcs) == 1)

        world_items = [{'name': 'potion', 'type': 'Health', 'value': 10}]

        loaded_npcs = parse_utils.load_npcs(npcs['npcs'], world_items=world_items, parse_occupation=True)
        assert(len(loaded_npcs) == 1)
        fairy = loaded_npcs['Rosewood Fairy'] # type: Living
        assert(fairy)
        assert(fairy.stats.bodytype == BodyType.WINGED_MAN)
        assert(fairy.occupation == 'healer')
        assert(fairy.inventory)

    def test_load_trader(self):
        npcs_string = '{"npcs": [{"name": "Village Trader", "type":"npc", "occupation":"trader", "sentiment": "friendly", "race": "human", "gender": "female", "level": 5, "description": ""}]}'
        npcs = json.loads(npcs_string)
        assert(len(npcs) == 1)

        world_items = [{"name": "sword", "type": "weapon", "value": 100}, {"name": "shield", "type": "armor", "value": 60}, {"name": "boots", "type": "armor", "value": 50}]
        loaded_npcs = parse_utils.load_npcs(npcs['npcs'], world_items=world_items, parse_occupation=True)
        assert(len(loaded_npcs) == 1)
        trader = loaded_npcs['Village Trader'] # type: Living
        assert(trader)
        assert(isinstance(trader, Trader))
        assert(len(trader.inventory) > 0)

    def test_load_trader_items_not_duplicated(self):
        # regression: load_npc processed a trader's 'items' twice -- once as
        # shop stock via setup_shop_items (which fills the inventory) and again
        # in the generic inventory-insert block -- so every item existed twice.
        npcs_json = [{"name": "Rosa", "type": "Npc", "gender": "f", "occupation": "bartender",
                      "age": 45, "personality": "warm",
                      "items": [{"name": "bread", "type": "Food", "value": 3},
                                {"name": "tea", "type": "Drink", "value": 2}]}]
        loaded = parse_utils.load_npcs(npcs_json, world_items=[])
        trader = loaded['Rosa']
        assert isinstance(trader, Trader)
        assert sorted(i.name for i in trader.inventory) == ["bread", "tea"]

    def test_load_bartender(self):
        npcs_string = '{"npcs": [{"name": "Village Bartender", "type":"npc", "occupation":"barkeep", "sentiment": "friendly", "race": "human", "gender": "female", "level": 5, "description": ""}]}'
        npcs = json.loads(npcs_string)

        loaded_npcs = parse_utils.load_npcs(npcs['npcs'], parse_occupation=True)
        assert(len(loaded_npcs) == 1)
        trader = loaded_npcs['Village Bartender'] # type: Living
        assert(trader)
        assert(isinstance(trader, Trader))
        assert(len(trader.inventory) > 0)


    def test_load_npc_parse_occupation(self):
        npcs_string = '{"npcs": [{"name": "Village Guard", "type":"npc", "occupation":"guard", "sentiment": "friendly", "race": "human", "gender":"f", "level": 5, "description": ""}]}'
        npcs = json.loads(npcs_string)
        assert(len(npcs) == 1)

        world_items = [{"name": "Sword", "type": "Weapon", "value": 100, "weapon_type":"ONE_HANDED"}, {"name": "Spear", "type": "Weapon", "value": 100, "weapon_type":"TWO_HANDED"}]
        loaded_npcs = parse_utils.load_npcs(npcs['npcs'], world_items=world_items, parse_occupation=True)

        assert(len(loaded_npcs) == 1)
        guard = loaded_npcs['Village Guard'] # type: Living

        assert(guard.stats.weapon_skills.get(WeaponType.ONE_HANDED) > 0)
        assert(guard.stats.weapon_skills.get(WeaponType.TWO_HANDED) > 0)
        assert(guard.stats.weapon_skills.get(WeaponType.TWO_HANDED_RANGED) == 0)
        assert(guard.locate_item('Sword')[1] or guard.locate_item('Spear')[1])



