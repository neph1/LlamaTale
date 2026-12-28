# This file contains the StoryBuilding class, which is responsible for generating the story background
from copy import deepcopy
from tale import parse_utils
from tale.llm import llm_config
from tale.llm.dynamic_story import DynamicStory
from tale.llm.llm_io import IoUtil


class StoryBuilding():

    def __init__(self, io_util: IoUtil, default_body: dict, backend: str = 'kobold_cpp'):
        self.backend = backend
        self.io_util = io_util
        self.default_body = default_body

    def generate_story_background(self, world_mood: int, world_info: str, story_type: str) -> str:
        prompt = llm_config.params['STORY_BACKGROUND_PROMPT'].format(
            story_type=story_type,
            world_mood=parse_utils.mood_string_from_int(world_mood),
            world_info=world_info)
        request_body = deepcopy(self.default_body)
        return self.io_util.synchronous_request(request_body, prompt=prompt)
    