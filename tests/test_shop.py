"""
Unit tests for the shop system

'Tale' mud driver, mudlib and interactive fiction framework
Copyright by Irmen de Jong (irmen@razorvine.net)
"""
import datetime
import unittest

import pytest

from tale import mud_context
from tale.base import Item, Living, Location, ParseResult
from tale.errors import ActionRefused
from tale.shop import Shopkeeper, ShopBehavior
from tale.story import StoryConfig
from tests.supportstuff import FakeDriver, MsgTraceNPC


class TestShopping(unittest.TestCase):
    def setUp(self):
        self.shopkeeper = Shopkeeper("lucy", "f", age=30, personality="friendly", occupation="shopkeeper")
        shop = ShopBehavior()
        shop.open_hours = [(9, 17), (22, 3)]    # from 9 to 17 and in the night from 22 to 03
        self.shopkeeper.set_shop(shop)

    def test_open_hours(self):
        self.shopkeeper.validate_open_hours(current_time=datetime.time(9, 0))
        self.shopkeeper.validate_open_hours(current_time=datetime.time(9, 1))
        self.shopkeeper.validate_open_hours(current_time=datetime.time(13, 0))
        self.shopkeeper.validate_open_hours(current_time=datetime.time(16, 59))
        self.shopkeeper.validate_open_hours(current_time=datetime.time(22, 0))
        self.shopkeeper.validate_open_hours(current_time=datetime.time(23, 59))
        self.shopkeeper.validate_open_hours(current_time=datetime.time(0, 0))
        self.shopkeeper.validate_open_hours(current_time=datetime.time(0, 1))
        self.shopkeeper.validate_open_hours(current_time=datetime.time(2, 59))
        wiz = Living("wizard", "m")
        wiz.privileges.add("wizard")
        self.shopkeeper.validate_open_hours(wiz, current_time=datetime.time(2, 59))

    def test_closed_hours(self):
        with self.assertRaises(ActionRefused):
            self.shopkeeper.validate_open_hours(current_time=datetime.time(6, 30))
        with self.assertRaises(ActionRefused):
            self.shopkeeper.validate_open_hours(current_time=datetime.time(8, 59))
        with self.assertRaises(ActionRefused):
            self.shopkeeper.validate_open_hours(current_time=datetime.time(17, 0))
        with self.assertRaises(ActionRefused):
            self.shopkeeper.validate_open_hours(current_time=datetime.time(21, 59))
        with self.assertRaises(ActionRefused):
            self.shopkeeper.validate_open_hours(current_time=datetime.time(3, 0))
        wiz = Living("wizard", "m")
        wiz.privileges.add("wizard")
        self.shopkeeper.validate_open_hours(wiz, current_time=datetime.time(21, 59))


class TestShopTransactions():
    """Shop transactions: price displays must not crash in worlds without a
    money system, and selling must actually transfer the item and the money."""

    def setup_method(self):
        self._saved = (mud_context.driver, mud_context.config)
        mud_context.config = StoryConfig()
        self.driver = FakeDriver()
        mud_context.driver = self.driver
        self.shopkeeper = Shopkeeper("lucy", "f", age=30, personality="friendly", occupation="shopkeeper")
        self.shopkeeper.set_shop(ShopBehavior())
        self.bread = Item("bread", "loaf of bread", descr="Bread.")
        self.bread.value = 3
        self.shopkeeper.init_inventory([self.bread])
        self.customer = MsgTraceNPC("customer", "m", race="human")
        self.customer.money = 100.0
        self.location = Location("shop")
        self.location.insert(self.shopkeeper, actor=None)
        self.location.insert(self.customer, actor=None)

    def teardown_method(self):
        mud_context.driver, mud_context.config = self._saved

    def test_prices_without_money_system(self):
        # regression: money_type NOTHING leaves driver.moneyfmt None (the real
        # driver does this); price displays must fall back to generic wording
        # instead of crashing with AttributeError on None.display
        self.driver.moneyfmt = None
        assert self.shopkeeper.shop_list(ParseResult(verb="shop", args=[], unparsed=""), self.customer) is True
        out = "\n".join(self.customer.messages)
        assert "loaf of bread" in out
        assert "coins" in out          # generic fallback wording

        # buy: the sale completes and pays out with generic wording
        parsed = ParseResult(verb="buy", args=["bread"], unparsed="bread")
        assert self.shopkeeper.shop_buy(parsed, self.customer) is True
        assert self.customer.search_item("bread", include_location=False) == self.bread
        assert self.customer.money == pytest.approx(100.0 - 3 * 1.6)
        assert self.shopkeeper.money == pytest.approx(3 * 1.6)
        assert "coins" in "\n".join(self.customer.messages)

        # appraise an item the customer carries
        turnip = Item("turnip", "turnip", descr="A turnip.")
        turnip.value = 2
        self.customer.insert(turnip, self.customer)
        parsed = ParseResult(verb="value", args=["turnip"], who_list=[turnip], unparsed="turnip")
        assert self.shopkeeper.shop_appraise(parsed, self.customer) is True
        assert "coins" in "\n".join(self.customer.messages)

    def test_sell_transfers_item_and_money(self):
        # regression: shop_sell moved the item with the player as actor, but
        # Shopkeeper.allow_give_item refuses player-initiated gives, so selling
        # crashed with ActionRefused whenever the shopkeeper could afford it
        self.driver.moneyfmt = None      # also exercise the generic fallback here
        self.shopkeeper.money = 50.0
        turnip = Item("turnip", "turnip", descr="A turnip.")
        turnip.value = 2
        self.customer.init_inventory([turnip])
        parsed = ParseResult(verb="sell", args=["turnip"], who_list=[turnip], unparsed="turnip")
        assert self.shopkeeper.shop_sell(parsed, self.customer) is True
        assert self.shopkeeper.search_item("turnip", include_location=False) == turnip
        assert self.customer.search_item("turnip", include_location=False) is None
        assert self.customer.money == pytest.approx(100.0 + 2 * 0.3)
        assert self.shopkeeper.money == pytest.approx(50.0 - 2 * 0.3)

    def test_sell_shopkeeper_cannot_afford(self):
        # the broke-shopkeeper guard still works: the item is not sold
        self.shopkeeper.money = 0.0
        turnip = Item("turnip", "turnip", descr="A turnip.")
        turnip.value = 2
        self.customer.init_inventory([turnip])
        parsed = ParseResult(verb="sell", args=["turnip"], who_list=[turnip], unparsed="turnip")
        assert self.shopkeeper.shop_sell(parsed, self.customer) is True
        assert self.customer.search_item("turnip", include_location=False) == turnip  # not sold
        assert "poor peddler" in "\n".join(self.customer.messages)


if __name__ == '__main__':
    unittest.main()
