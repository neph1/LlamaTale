import tale.parse_utils as parse_utils
from PIL import Image

import base64
import json
import os

class CharacterLoader():
    
    def load_character(self, path: str) -> dict:
        f = os.path.join(os.getcwd(), path)
        if '.json' in path:
            self.loaded_character = self.load_from_json(f)
        elif '.png' in path or '.jpg' in path:
            self.loaded_character = self.load_image(f)
        else:
            print(f'Must end with .json or .png or .jpg')
        return self.loaded_character or None

    def load_image(self, path: str):
        image = Image.open(path)
        encoded_char = image.info.get('chara')

        char_data = base64.b64decode(encoded_char)
        return json.loads(char_data)

    def load_from_json(self, path: str):
        # check if file exists on path
        if not os.path.exists(path):
            return None
        json_char = parse_utils.load_json(path)
        return json_char
    
    
    
class CharacterV2():
    
    def __init__(self, name: str='', 
                 race: str='human', 
                 gender: str='f', 
                 appearance: str = '', 
                 personality: str = '', 
                 description: str = '', 
                 occupation: str = '',
                 age: int=30, 
                 money: int=0,
                 hp: int=10,
                 aliases: list=[],
                 avatar: str = '',
                 wearing: str= '',
                 wielding: str='',
                 items: str = '',
                 follower: bool = False,
                 memory: dict = None) -> None:
        self.name = name
        self.race = race
        self.gender = gender
        
        self.personality = personality
        self.description = description
        self.appearance = appearance or description.split(';')[0]
        self.occupation = occupation
        self.age = age
        self.money = money
        self.hp = hp
        self.avatar = avatar
        self.generateImage = None
        self.imagePrompt = ''
        self.wearing = wearing
        self.wielding = wielding
        self.items = items
        self.autonomous = False
        self.follower = follower
        self.memory = memory or {}
        if aliases:
            self.aliases = aliases
        
    def from_json(self, json: dict):
        data = json.get('data')
        if isinstance(data, dict):
            merged = dict(data)
            merged.update({key: value for key, value in json.items() if key != 'data'})
            json = merged
        self.name = json.get('name').lower().split(' ')[0]
        self.title = json.get('title', json.get('name'))
        self.race = json.get('race', 'human').lower()
        self.gender = json.get('gender', 'f')[0].lower()
        description = json.get('description', '')
        self.description = description
        self.appearance = json.get('appearance', description.split(';')[0])
        self.personality = json.get('personality', '')
        self.occupation = json.get('occupation', '')
        self.age = int(json.get('age', 30))
        self.money = json.get('money', 0)
        self.hp = json.get('hp', 10)
        self.aliases = json.get('aliases', [])
        self.avatar = json.get('avatar', '')
        self.generateImage = json.get('generateImage')
        self.imagePrompt = json.get('imagePrompt', '')
        self.wearing = json.get('wearing', '')
        self.wielding = json.get('wielding', '')
        self.items = json.get('items', [])
        self.autonomous = json.get('autonomous', False)
        self.follower = json.get('follower', False)
        self.output_thoughts = json.get('output_thoughts', False)
        memory = dict(json.get('memory') or {})
        relationships = json.get('sentiments') or json.get('relationships') or {}
        if relationships:
            sentiments = dict(memory.get('sentiments') or {})
            sentiments.update(relationships)
            memory['sentiments'] = sentiments
        self.memory = memory
        return self
        
