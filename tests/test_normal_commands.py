
import cmd
import pytest
import tale
from tale import wearable
from tale import util
from tale.base import Door, Item, Location, ParseResult, Weapon, Wearable
from tale.cmds import normal
from tale.errors import ActionRefused, ParseError
from tale.llm.LivingNpc import LivingNpc
from tale.llm.dynamic_story import DynamicStory
from tale.llm.llm_utils import LlmUtil
from tale.player import Player
from tale.skills.skills import SkillType
from tale.story import StoryConfig
from tests.supportstuff import FakeDriver, FakeIoUtil, MsgTraceNPC


class TestExamineCommand():
    
    context = tale.mud_context
    context.config = StoryConfig()
    
    io_util = FakeIoUtil(response=[])
    io_util.stream = False
    llm_util = LlmUtil(io_util)
    story = DynamicStory()
    llm_util.set_story(story)

    def setup_method(self):
        tale.mud_context.driver = FakeDriver()
        tale.mud_context.driver.story = DynamicStory()
        tale.mud_context.driver.llm_util = self.llm_util
        self.test_player = Player('player', 'f')
        self.location = Location('test_location')
        self.location.insert(self.test_player, actor=None)

    def test_examine_nothing(self):
        parse_result = ParseResult(verb='examine', unparsed='')

        with pytest.raises(ParseError, match="Examine what or who?"):
            normal.do_examine(self.test_player, parse_result, self.context)

    def test_examine_living(self):
        npc = LivingNpc('test', 'f', age=30)
        self.io_util.set_response('test examined')
        parse_result = ParseResult(verb='examine', args=['test'])
        self.location.insert(npc, actor=None)
        result = normal.do_examine(self.test_player, parse_result, self.context)
        assert result == True

    def test_examine_living_what(self):
        npc = LivingNpc('test', 'f', age=30)
        self.io_util.set_response('test test2 examined')
        parse_result = ParseResult(verb='examine', args=['test', 'test2'])
        self.location.insert(npc, actor=None)
        result = normal.do_examine(self.test_player, parse_result, self.context)
        assert result == True

    def test_examine_item(self):
        item = Item('test_item', descr='test item description')
        self.io_util.set_response('test examined')
        parse_result = ParseResult(verb='examine', args=['test_item'])
        self.location.insert(item, actor=None)
        result = normal.do_examine(self.test_player, parse_result, self.context)
        assert result == True

    def test_examine_item_what(self):
        item = Item('test_item', descr='test item description')
        self.io_util.set_response('test examined')
        parse_result = ParseResult(verb='examine', args=['test_item', 'what'])
        self.location.insert(item, actor=None)
        result = normal.do_examine(self.test_player, parse_result, self.context)
        assert result == True

    def test_wear(self):
        item = Wearable('test dress', descr='a fancy test dress')
        item2 = Wearable('test boots', descr='a fancy test boots')
        self.io_util.set_response('test_dress worn')
        parse_result = ParseResult(verb='wear', args=['test dress'])
        self.test_player.insert(item, actor=None)
        self.test_player.insert(item2, actor=None)
        normal.do_wear(self.test_player, parse_result, self.context)
        assert item in self.test_player.get_worn_items()

        parse_result = ParseResult(verb='remove', args=['torso'])
        normal.do_remove(self.test_player, parse_result, self.context)
        assert not item in self.test_player.get_worn_items()

        parse_result = ParseResult(verb='wear', args=['test boots'])
        normal.do_wear(self.test_player, parse_result, self.context)
        assert item2 in self.test_player.get_worn_items()

        parse_result = ParseResult(verb='remove', args=['test boots'])
        normal.do_remove(self.test_player, parse_result, self.context)
        assert not item2 in self.test_player.get_worn_items()

    def test_wear_wrong_args(self):
        parse_result = ParseResult(verb='wear', args=[])
        with pytest.raises(ParseError, match="You need to specify the item to wear"):
            normal.do_wear(self.test_player, parse_result, self.context)

        parse_result = ParseResult(verb='wear', args=['fancy gloves'])
        with pytest.raises(ActionRefused, match="You don't have that item"):
            normal.do_wear(self.test_player, parse_result, self.context)

        parse_result = ParseResult(verb='wear', args=['fancy gloves', 'upper arm'])
        with pytest.raises(ActionRefused, match="Invalid location"):
            normal.do_wear(self.test_player, parse_result, self.context)

    def test_wear_part(self):
        item = Wearable('test hat', descr='a fancy test hat')
        self.io_util.set_response('test_hat worn')
        parse_result = ParseResult(verb='wear', args=['test hat', 'head'])
        self.test_player.insert(item, actor=None)
        normal.do_wear(self.test_player, parse_result, self.context)
        assert item in self.test_player.get_worn_items()

    def test_wield(self):
        item = Weapon('test sword', descr='a fancy test sword')
        self.io_util.set_response('test_sword wielded')
        parse_result = ParseResult(verb='wield', args=['test sword'])
        self.test_player.insert(item, actor=None)
        normal.do_wield(self.test_player, parse_result, self.context)
        assert self.test_player.wielding == item

        parse_result = ParseResult(verb='unwield', args=['test sword'])
        normal.do_unwield(self.test_player, parse_result, self.context)
        assert self.test_player.wielding != item

    def test_request_follow(self):
        self.io_util.set_response('{"response":"no"}')
        test_npc = LivingNpc('test_npc', 'f')
        location = Location('test_room')
        location.init_inventory([self.test_player, test_npc])
        normal.do_request_follow(self.test_player, ParseResult(verb='request_follow', args=['test_npc', 'to infinity, and beyond']), self.context)
        assert test_npc.notify_action

    def test_unfollow(self):
        test_npc = LivingNpc('test_npc', 'f')
        test_npc.following = self.test_player
        location = Location('test_room')
        location.init_inventory([self.test_player, test_npc])
        normal.do_unfollow(self.test_player, ParseResult(verb='unfollow', args=['test_npc']), self.context)
        assert not test_npc.following

    def test_hide(self):
        # alone in the room: entering the stance is uncontested and costs 1 AP
        self.test_player.stats.skills.set(SkillType.HIDE, 100)
        self.test_player.stats.action_points = 1
        normal.do_hide(self.test_player, ParseResult(verb='hide', args=[]), self.context)
        assert self.test_player.hidden
        assert self.test_player.stats.action_points == 0

        with pytest.raises(ActionRefused, match="You're already hidden. If you want to reveal yourself, use 'unhide'."):
            normal.do_hide(self.test_player, ParseResult(verb='hide', args=[]), self.context)

        self.test_player.hidden = False

        with pytest.raises(ActionRefused, match="You don't have enough action points to hide."):
            normal.do_hide(self.test_player, ParseResult(verb='hide', args=[]), self.context)

        # with an observer present the entry is contested: a watcher with
        # perception 100 always beats a hider with HIDE 0 -> fumble, no stance
        self.test_player.stats.skills.set(SkillType.HIDE, 0)
        self.test_player.stats.action_points = 1
        watcher = LivingNpc('watcher', 'm')
        watcher.stats.skills.set(SkillType.PERCEPTION, 100)
        self.location.insert(watcher, actor=None)
        normal.do_hide(self.test_player, ParseResult(verb='hide', args=[]), self.context)
        assert not self.test_player.hidden

    def test_unhide(self):
        self.test_player.hidden = True
        normal.do_unhide(self.test_player, ParseResult(verb='unhide', args=[]), self.context)
        assert not self.test_player.hidden

        with pytest.raises(ActionRefused, match="You're not hidden."):
            normal.do_unhide(self.test_player, ParseResult(verb='unhide', args=[]), self.context)

    def test_search_hidden(self):

        test_npc = LivingNpc('test_npc', 'f')
        test_npc.hidden = True
        test_npc.stats.skills.set(SkillType.HIDE, 200)
        location = Location('test_room')
        location.init_inventory([self.test_player, test_npc])

        # active search contests perception + search bonus vs hide skill:
        # perception 0 cannot beat HIDE 200 -> not found, stance persists
        self.test_player.stats.skills.set(SkillType.PERCEPTION, 0)
        self.test_player.stats.action_points = 1

        normal.do_search_hidden(self.test_player, ParseResult(verb='search', args=[]), self.context)

        assert test_npc.hidden

        self.test_player.stats.skills.set(SkillType.PERCEPTION, 100)
        test_npc.stats.skills.set(SkillType.HIDE, 0)
        self.test_player.stats.action_points = 1

        normal.do_search_hidden(self.test_player, ParseResult(verb='search', args=[]), self.context)

        assert not test_npc.hidden

    def test_pick_lock(self):
        self.test_player.stats.skills.set(SkillType.PICK_LOCK, 100)
        self.test_player.stats.action_points = 1

        hall = Location("hall")
        door = Door("north", hall, "a locked door", locked=True, opened=False)
        hall.add_exits([door])
        hall.insert(self.test_player, actor=None)
        
        parse_result = ParseResult(verb='pick_lock', args=['north'])
        normal.do_pick_lock(self.test_player, parse_result, self.context)
        assert not door.locked

        # Test failure

        door.locked = True

        self.test_player.stats.skills.set(SkillType.PICK_LOCK, 0)
        self.test_player.stats.action_points = 1

        normal.do_pick_lock(self.test_player, parse_result, self.context)

        assert door.locked

        # Test no action points

        self.test_player.stats.skills.set(SkillType.PICK_LOCK, 100)
        self.test_player.stats.action_points = 0

        with pytest.raises(ActionRefused, match="You don't have enough action points to pick the lock."):
            normal.do_pick_lock(self.test_player, parse_result, self.context)

class TestSayCommand():

    context = tale.mud_context
    context.config = StoryConfig()

    def setup_method(self):
        tale.mud_context.driver = FakeDriver()
        self.test_player = Player('player', 'f')
        self.listener = MsgTraceNPC('brita lindqvist', 'f', title='Brita Lindqvist')
        self.listener.aliases = {'brita', 'mor brita'}
        self.location = Location('test_location')
        self.location.init_inventory([self.test_player, self.listener])

    def test_say_to_alias(self):
        normal.do_say(self.test_player, ParseResult(verb='say', unparsed='to brita why do you wander the graves?'), self.context)
        assert self.listener.messages == ['Player says to Brita Lindqvist: why do you wander the graves?']

    def test_say_to_multi_word_name(self):
        normal.do_say(self.test_player, ParseResult(verb='say', unparsed='to Brita Lindqvist, hello'), self.context)
        assert self.listener.messages == ['Player says to Brita Lindqvist: hello.']

    def test_say_to_unknown(self):
        normal.do_say(self.test_player, ParseResult(verb='say', unparsed='to lars hello'), self.context)
        assert self.listener.messages == ['Player says: to lars hello.']

    def test_say_without_target(self):
        normal.do_say(self.test_player, ParseResult(verb='say', unparsed='hello'), self.context)
        assert self.listener.messages == ['Player says: hello.']


class TestGiveCommand():
    """regression: giving an item to an LLM NPC must be processed exactly once.

    The driver broadcasts the parsed action to the location's livings after the
    command runs (enable_notify_action), and a targeted LivingNpc then performs
    the give itself in notify_action: item move, quest completion check and
    dialogue. do_give must delegate to that handler instead of also moving the
    item; previously both processed the give and the second mover failed
    noisily ("You're not carrying anything." / "You can't take X from Y."), and
    quest completion depended on which of the two ran first.
    """

    context = tale.mud_context
    context.config = StoryConfig()

    io_util = FakeIoUtil(response=[])
    io_util.stream = False
    llm_util = LlmUtil(io_util)
    story = DynamicStory()
    llm_util.set_story(story)

    def setup_method(self):
        tale.mud_context.driver = FakeDriver()
        tale.mud_context.driver.story = DynamicStory()
        tale.mud_context.driver.llm_util = self.llm_util
        self.player = Player('player', 'm')
        self.location = Location('test_location')
        self.location.insert(self.player, actor=None)
        self.ale = Item('ale', 'jug of ale', descr='Ale.')
        self.player.insert(self.ale, actor=None)

    def _give_parse(self, *who):
        return ParseResult(verb='give', unparsed='ale to test', args=['ale', 'test'],
                           who_list=list(who))

    def test_give_to_llm_npc_delegates(self):
        npc = LivingNpc('test', 'f', age=30)
        self.location.insert(npc, actor=None)
        # "give ale to test": item first, living last
        list(normal.do_give(self.player, self._give_parse(self.ale, npc), self.context))
        # delegated: the command itself must not move the item; the npc's
        # notify_action handler owns the give
        assert self.player.search_item('ale', include_location=False) == self.ale
        assert npc.search_item('ale', include_location=False) is None

    def test_give_to_llm_npc_delegates_living_first(self):
        npc = LivingNpc('test', 'f', age=30)
        self.location.insert(npc, actor=None)
        # "give test ale": living first
        list(normal.do_give(self.player, self._give_parse(npc, self.ale), self.context))
        assert self.player.search_item('ale', include_location=False) == self.ale
        assert npc.search_item('ale', include_location=False) is None

    def test_give_to_llm_npc_already_moved_no_spurious_error(self):
        # regression: in the real driver the npc's broadcast handler can move
        # the item before this async dialog runs, leaving the inventory empty;
        # do_give must delegate silently instead of raising
        # "You're not carrying anything."
        npc = LivingNpc('test', 'f', age=30)
        self.location.insert(npc, actor=None)
        # simulate the broadcast handler having moved the item already
        self.player.remove(self.ale, actor=self.player)
        npc.insert(self.ale, actor=npc)
        list(normal.do_give(self.player, self._give_parse(self.ale, npc), self.context))
        assert npc.search_item('ale', include_location=False) == self.ale
        assert self.player.search_item('ale', include_location=False) is None

    def test_give_floor_item_to_llm_npc_still_errors(self):
        # an item that is neither held by the player nor already with the
        # target must not be delegated away silently: the normal error paths
        # still apply
        npc = LivingNpc('test', 'f', age=30)
        self.location.insert(npc, actor=None)
        self.player.remove(self.ale, actor=self.player)
        self.location.insert(self.ale)   # the ale lies on the floor
        with pytest.raises(ActionRefused, match="not carrying anything"):
            list(normal.do_give(self.player, self._give_parse(self.ale, npc), self.context))

    def test_give_to_player_still_moves_item(self):
        # control: non-LLM livings are still handled by the command itself
        # (a Player accepts given items; a plain Living refuses them by default)
        friend = Player('friend', 'f')
        self.location.insert(friend, actor=None)
        list(normal.do_give(self.player, self._give_parse(self.ale, friend), self.context))
        assert self.player.search_item('ale', include_location=False) is None
        assert friend.search_item('ale', include_location=False) == self.ale


class TestDropCommand():
    context = tale.mud_context
    context.config = StoryConfig()

    def setup_method(self):
        tale.mud_context.driver = FakeDriver()
        self.player = Player('player', 'm')
        self.location = Location('test_location')
        self.location.insert(self.player, actor=None)

    def test_drop_unknown_thing_without_money_system(self):
        # regression: in worlds without a money system (driver.moneyfmt None),
        # dropping something that isn't an item must refuse cleanly instead of
        # crashing with AttributeError on the None moneyfmt
        tale.mud_context.driver.moneyfmt = None
        try:
            parse_result = ParseResult(verb='drop', args=['nonexistent'], unparsed='nonexistent')
            with pytest.raises(ActionRefused, match="You don't have"):
                list(normal.do_drop(self.player, parse_result, self.context))
        finally:
            tale.mud_context.driver.moneyfmt = util.MoneyFormatterModern()
