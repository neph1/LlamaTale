import json
from copy import deepcopy

from tale import mud_context, parse_utils
from tale.base import Item, Location
from tale.load_character import CharacterV2
from tale.load_items import load_item
from tale.llm.dynamic_story import DynamicStory
from tale.llm.llm_io import IoUtil
from tale.llm.llm_utils import LlmUtil
from tale.llm.npc_agent import NpcAgent
from tale.llm.responses.LocationResponse import LocationResponse
from tale.llm.schemas import FollowSchema, LocationSchema
from tests.supportstuff import FakeIoUtil


class RecordingIoUtil(IoUtil):

    def __init__(self, response):
        self.response = response
        self.requests = []
        self.image_gen_enabled = False
        self.io_adapter = None

    def synchronous_request(self, request_body: dict, prompt: str = None, context: str = '') -> str:
        self.requests.append((deepcopy(request_body), prompt))
        return self.response


class RecordingImageGenerator:

    def __init__(self, background=False):
        self.generate_in_background = background
        self.calls = []

    def generate_image(self, prompt, save_path, image_name):
        self.calls.append(('sync', prompt))
        return True

    def generate_background(self, prompt, save_path, image_name, on_complete):
        self.calls.append(('background', prompt))
        return True


def make_story_llm(monkeypatch, image_gen='ComfyUi'):
    llm_util = LlmUtil(FakeIoUtil())
    monkeypatch.setattr(llm_util, '_init_image_gen', lambda name: None)
    story = DynamicStory()
    story.config.image_gen = image_gen
    llm_util.set_story(story)
    return llm_util


def test_image_fields_are_omitted_from_schema_and_prompt_when_disabled():
    io_util = RecordingIoUtil(json.dumps({
        'name': 'Room',
        'generateImage': True,
        'imagePrompt': 'visual room',
        'items': [{'name': 'lamp', 'generateImage': True, 'imagePrompt': 'visual lamp'}],
        'npcs': [{'name': 'guard', 'generateImage': True, 'imagePrompt': 'visual guard'}],
    }))
    request_body = {}

    io_util.structured_request(request_body, prompt='Generate a room', model=LocationSchema)

    schema_text = json.dumps(request_body['response_format']['json_schema']['schema'])
    assert 'generateImage' not in schema_text
    assert 'imagePrompt' not in schema_text
    assert 'generateImage' not in io_util.requests[0][1]
    assert 'imagePrompt' not in io_util.requests[0][1]


def test_image_fields_and_instructions_are_included_when_enabled():
    io_util = RecordingIoUtil(json.dumps({
        'name': 'Room',
        'generateImage': True,
        'imagePrompt': 'visual room',
        'items': [{'name': 'lamp', 'generateImage': True, 'imagePrompt': 'visual lamp'}],
        'npcs': [{'name': 'guard', 'generateImage': True, 'imagePrompt': 'visual guard'}],
    }))
    io_util.image_gen_enabled = True
    request_body = {}

    model = io_util.structured_request(request_body, prompt='Generate a room', model=LocationSchema)

    schema_text = json.dumps(request_body['response_format']['json_schema']['schema'])
    assert 'generateImage' in schema_text
    assert 'imagePrompt' in schema_text
    assert 'generateImage' in io_util.requests[0][1]
    assert 'imagePrompt' in io_util.requests[0][1]
    assert model.imagePrompt == 'visual room'
    assert model.items[0].imagePrompt == 'visual lamp'
    assert model.npcs[0].imagePrompt == 'visual guard'


def test_non_image_schema_does_not_get_image_instructions():
    io_util = RecordingIoUtil('{"response":"yes","reason":"because"}')
    io_util.image_gen_enabled = True

    io_util.structured_request({}, prompt='Follow up', model=FollowSchema)

    assert 'generateImage' not in io_util.requests[0][1]
    assert 'imagePrompt' not in io_util.requests[0][1]


def test_story_config_controls_structured_image_fields(monkeypatch):
    io_util = RecordingIoUtil('{"name":"Room"}')
    llm_util = LlmUtil(io_util)
    monkeypatch.setattr(llm_util, '_init_image_gen', lambda name: None)
    story = DynamicStory()
    story.config.image_gen = None
    llm_util.set_story(story)
    disabled_body = {}

    llm_util.io_util.structured_request(disabled_body, prompt='Generate', model=LocationSchema)

    assert 'imagePrompt' not in json.dumps(disabled_body['response_format']['json_schema']['schema'])
    story.config.image_gen = 'ComfyUi'
    llm_util.set_story(story)
    enabled_body = {}
    llm_util.io_util.structured_request(enabled_body, prompt='Generate', model=LocationSchema)

    assert 'imagePrompt' in json.dumps(enabled_body['response_format']['json_schema']['schema'])
    story.config.image_gen = None
    llm_util.set_story(story)
    disabled_again_body = {}
    llm_util.io_util.structured_request(disabled_again_body, prompt='Generate', model=LocationSchema)
    assert 'imagePrompt' not in json.dumps(disabled_again_body['response_format']['json_schema']['schema'])
    story.config.image_gen = 'ComfyUi'
    llm_util.set_story(story)
    reenabled_body = {}
    llm_util.io_util.structured_request(reenabled_body, prompt='Generate', model=LocationSchema)
    assert 'imagePrompt' in json.dumps(reenabled_body['response_format']['json_schema']['schema'])


def test_generate_image_prefers_image_prompt_in_sync_and_background(tmp_path):
    llm_util = LlmUtil(FakeIoUtil())
    sync_generator = RecordingImageGenerator()
    llm_util._image_gen = sync_generator

    assert llm_util.generate_image('thing', 'narrative', save_path=str(tmp_path), copy_file=False, image_prompt='visual') is True
    assert sync_generator.calls == [('sync', 'visual')]

    background_generator = RecordingImageGenerator(background=True)
    llm_util._image_gen = background_generator
    assert llm_util.generate_image('thing', 'narrative', save_path=str(tmp_path), copy_file=False, image_prompt='visual') is True
    assert background_generator.calls == [('background', 'visual')]


def test_disabled_story_blocks_direct_image_generation(monkeypatch, tmp_path):
    llm_util = make_story_llm(monkeypatch, image_gen=None)
    generator = RecordingImageGenerator()
    llm_util._image_gen = generator

    assert llm_util.generate_image('thing', 'narrative', save_path=str(tmp_path), copy_file=False, image_prompt='visual') is False
    assert generator.calls == []


def test_character_call_site_uses_prompt_and_honors_opt_out(monkeypatch):
    llm_util = make_story_llm(monkeypatch)
    character = CharacterV2(name='guard', description='narrative guard', wearing=[], wielding={})
    character.generateImage = True
    character.imagePrompt = 'visual guard'
    monkeypatch.setattr(llm_util._character, 'generate_character', lambda context: character)
    calls = []
    monkeypatch.setattr(llm_util, 'generate_image', lambda name, description, **kwargs: calls.append((name, description, kwargs)) or True)

    llm_util.generate_character()

    assert calls[0][2]['image_prompt'] == 'visual guard'
    character.generateImage = False
    llm_util.generate_character()
    assert len(calls) == 1


def test_location_and_explicit_item_prompts_are_wired(monkeypatch):
    llm_util = make_story_llm(monkeypatch)
    location = Location('Room')
    location.generateImage = True
    location.imagePrompt = 'visual room'
    item = Item('lamp')
    item.generateImage = True
    item.imagePrompt = 'visual lamp'
    location.insert(item, None)
    calls = []
    monkeypatch.setattr(llm_util, 'generate_image', lambda name, description, **kwargs: calls.append((name, kwargs)) or True)

    llm_util._generate_location_images(location)

    assert calls[0][0] == 'Room'
    assert calls[0][1]['image_prompt'] == 'visual room'
    assert calls[1][0] == 'lamp'
    assert calls[1][1]['image_prompt'] == 'visual lamp'
    assert calls[1][1]['target'] is item


def test_location_opt_out_and_legacy_item_behavior(monkeypatch):
    llm_util = make_story_llm(monkeypatch)
    location = Location('Room')
    location.generateImage = False
    item = Item('lamp')
    location.insert(item, None)
    calls = []
    monkeypatch.setattr(llm_util, 'generate_image', lambda name, description, **kwargs: calls.append((name, kwargs)) or True)

    llm_util._generate_location_images(location)

    assert calls == []


def test_metadata_survives_domain_loaders(monkeypatch):
    monkeypatch.setattr(mud_context, 'driver', None)
    npc = parse_utils.load_npc({
        'name': 'guard',
        'type': 'Npc',
        'generateImage': True,
        'imagePrompt': 'visual guard',
    }, name='guard', npc_type='Npc')
    item = load_item({
        'name': 'lamp',
        'generateImage': True,
        'imagePrompt': 'visual lamp',
    })
    character = CharacterV2().from_json({
        'name': 'guard',
        'generateImage': True,
        'imagePrompt': 'visual guard',
    })

    assert npc.generateImage is True
    assert npc.imagePrompt == 'visual guard'
    assert item.generateImage is True
    assert item.imagePrompt == 'visual lamp'
    assert character.generateImage is True
    assert character.imagePrompt == 'visual guard'


def test_location_response_propagates_image_metadata(monkeypatch):
    monkeypatch.setattr(mud_context, 'driver', None)
    location = Location('Room')
    model = LocationSchema.model_validate({
        'name': 'Room',
        'generateImage': True,
        'imagePrompt': 'visual room',
        'items': [{'name': 'lamp', 'generateImage': True, 'imagePrompt': 'visual lamp'}],
        'npcs': [{'name': 'guard', 'generateImage': True, 'imagePrompt': 'visual guard'}],
    })

    LocationResponse(model=model, location=location, exit_location_name='')

    assert location.generateImage is True
    assert location.imagePrompt == 'visual room'
    assert next(iter(location.items)).imagePrompt == 'visual lamp'
    assert next(iter(location.livings)).imagePrompt == 'visual guard'


def test_npc_agent_forwards_image_prompt():
    class PromptLlmUtil:
        def __init__(self):
            self.calls = []

        def generate_image(self, name, description='', image_prompt=''):
            self.calls.append((name, description, image_prompt))
            return True

    llm_util = PromptLlmUtil()
    agent = NpcAgent(llm_util)

    assert agent.generate_image('guard', 'narrative guard', image_prompt='visual guard') is True
    assert llm_util.calls == [('guard', 'narrative guard', 'visual guard')]
