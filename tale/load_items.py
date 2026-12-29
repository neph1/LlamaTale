


import random
import sys
from tale.base import Item, Weapon, Wearable
from tale.items.basic import Boxlike, Drink, Food, Health, Money, Note
from tale.skills.weapon_type import WeaponType
from tale.wearable import WearLocation


def load_items(json_items: list, locations = {}) -> dict:
    """
        Loads and returns a dict of items from a supplied json dict
        Inserts into locations if supplied and has location
    """
    items = {}
    for item in json_items:
        new_item = load_item(item)
        items[item['name']] = new_item
        if locations and item['location']: 
            _insert(new_item, locations, item['location'])
    return items


def load_item(item: dict):
    item_type = item.get('type', 'Item')
        
    if item_type == 'Money':
        new_item = _init_money(item)
    elif item_type == 'Health':
        new_item = _init_health(item)
        new_item.healing_effect=item.get('effect', 10)
    elif item_type == 'Food':
        new_item = _init_food(item)
        new_item.affect_fullness=item.get('effect', 10)
        new_item.poisoned=item.get('poisoned', False)
    elif item_type == 'Weapon':
        new_item = _init_weapon(item)
    elif item_type == 'Drink':
        new_item = _init_drink(item)
        new_item.affect_thirst=item.get('effect', 10)
        new_item.poisoned=item.get('poisoned', False)
    elif item_type == 'Container' or item_type == 'Boxlike':
        new_item = _init_boxlike(item)
    elif item_type == 'Wearable':
        new_item = _init_wearable(item)
    elif item_type == 'Trap' or item_type == 'TrapItem':
        new_item = _init_trap(item)
    else:
        module = sys.modules['tale.items.basic']
        try:
            clazz = getattr(module, item_type)
        except AttributeError:
            try:
                clazz = getattr(sys.modules['tale.base'], item_type)
            except AttributeError:
                clazz = getattr(sys.modules['tale.base'], 'Item')
        new_item = clazz(name=item['name'], title=item.get('title', item['name']), descr=item.get('descr', ''), short_descr=item.get('short_descr', ''))
        # the generic branch cannot pass these through the constructor (clazz
        # may not accept them), so apply the common fields afterwards;
        # otherwise they are silently dropped for plain/unknown item types
        if 'value' in item:
            new_item.value = item['value']
        if 'weight' in item:
            new_item.weight = item['weight']
        if isinstance(new_item, Note):
            set_note(new_item, item)
    trap_data = item.get('trap')
    if trap_data:
        # a "trap": {...} block attaches a trap to any item (validated, rejects malformed traps)
        from tale.traps import attach, trap_from_dict
        attach(new_item, trap_from_dict(trap_data, obj=new_item))
    return new_item

def _init_money(item: dict):
    return Money(item['name'], 
                 value=item.get('value', 10), 
                 title=item.get('title', item['name']), 
                 short_descr=item.get('short_descr', ''))

def _init_health(item: dict):
    return Health(name=item['name'], 
                 value=item.get('value', 10), 
                 title=item.get('title', item['name']), 
                 short_descr=item.get('short_descr', ''),
                 descr=item.get('descr', ''),)

def _init_food(item: dict):
    return Food(name=item['name'], 
                 value=item.get('value', 10),
                 title=item.get('title', item['name']), 
                 short_descr=item.get('short_descr', ''),
                 descr=item.get('descr', ''),)

def _init_weapon(item: dict):
    return Weapon(name=item['name'],
                    title=item.get('title', item['name']),
                    short_descr=item.get('short_descr', ''),
                    descr=item.get('descr', ''),
                    wc=item.get('wc', 1),
                    weapon_type=WeaponType[item.get('weapon_type', WeaponType.UNARMED.name)],
                    base_damage=item.get('base_damage', random.randint(1,3)),
                    bonus_damage=item.get('bonus_damage', 0),
                    weight=item.get('weight', 1),
                    value=item.get('value', 1),) 

def _init_drink(item: dict):
    return Drink(name=item['name'], 
                 value=item.get('value', 10),
                 title=item.get('title', item['name']), 
                 short_descr=item.get('short_descr', ''))

def _init_boxlike(item: dict):
    return Boxlike(name=item['name'],
                    title=item.get('title', item['name']),
                    short_descr=item.get('short_descr', ''),
                    descr=item.get('descr', ''),
                    weight=item.get('weight', 1),
                    value=item.get('value', 1))

def _init_trap(item: dict):
    from tale.traps import TrapItem
    return TrapItem(name=item['name'],
                    title=item.get('title', item['name']),
                    short_descr=item.get('short_descr', ''),
                    descr=item.get('descr', ''),
                    weight=item.get('weight', 1),
                    value=item.get('value', 1))

def _init_wearable(item: dict):
    wear_location = None
    if WearLocation.has_value(item.get('wear_location', '')):
        wear_location = WearLocation[item['wear_location']]
    return Wearable(name=item['name'],
                    title=item.get('title', item['name']),
                    short_descr=item.get('short_descr', ''),
                    descr=item.get('descr', ''),
                    weight=item.get('weight', 1),
                    wear_location=wear_location,
                    value=item.get('value', 1))

def _get_case_insensitive(mapping: dict, name: str):
    """Return ``mapping[name]`` matched case-insensitively, or None."""
    lowered = name.lower()
    for key, value in mapping.items():
        if isinstance(key, str) and key.lower() == lowered:
            return value
    return None


def _find_location(locations: dict, name: str):
    """Look up a location by name in ``locations``: exact match first, then
    case-insensitive. ``name`` may be 'zone.location', in which case
    ``locations`` maps zone names to zones. The case-insensitive fallback is
    needed because serialized location names can differ in case from the live
    names (save_locations capitalizes them), so npcs/items would otherwise not
    be placed into their saved location after a load."""
    parts = name.split('.')
    if len(parts) == 2:
        zone = locations.get(parts[0])
        if zone is None:
            zone = _get_case_insensitive(locations, parts[0])
        if zone is None or not hasattr(zone, 'get_location'):
            return None
        loc = zone.get_location(parts[1])
        if loc is None:
            loc = _get_case_insensitive(zone.locations, parts[1])
        return loc
    loc = locations.get(name)
    if loc is None:
        loc = _get_case_insensitive(locations, name)
    return loc


def _insert(new_item: Item, locations, location: str):
    loc = _find_location(locations, location)
    if loc:
        loc.insert(new_item, None)


def set_note(note: Note, item: dict):
    note.text = item.get('text', '')
