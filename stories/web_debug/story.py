import pathlib
import sys

from tale import parse_utils
from tale.base import Location
from tale.driver import Driver
from tale.json_story import JsonStory
from tale.main import run_from_cmdline
from tale.story import *


class Story(JsonStory):

    driver = None

    def __init__(self) -> None:
        super(Story, self).__init__('', parse_utils.load_story_config(parse_utils.load_json('story_config.json')))

    def init(self, driver: Driver) -> None:
        super(Story, self).init(driver)
        # location.avatar now always includes the file extension (the avatar
        # contract is normalized in tale/resources_utils.py), so no fixup needed.


if __name__ == "__main__":
    # story is invoked as a script, start it in the Tale Driver.
    gamedir = pathlib.Path(__file__).parent
    if gamedir.is_dir() or gamedir.is_file():
        cmdline_args = sys.argv[1:]
        cmdline_args.insert(0, "--game")
        cmdline_args.insert(1, str(gamedir))
        run_from_cmdline(cmdline_args)
