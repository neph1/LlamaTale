
from enum import IntEnum

from tale.scenario import QuestCompleted, publish_story_event

class QuestStatus(IntEnum):
    NOT_STARTED = 0
    NOT_COMPLETED = 1
    COMPLETED = 2
    FAILED = 3

    def __str__(self):
        return self.name.lower()
    

class QuestType(IntEnum):
    GIVE = 0
    TALK = 1
    KILL = 2

    def __str__(self):
        return self.name.lower()


class Quest():
    """ A quest can either be initiated by a character, or from a note or book."""

    def __init__(self, name: str, type: QuestType, target: str, reason: str = '', giver: str = '', reward: dict = {}):
        self.name = name 
        self.type = type
        self.reason = reason 
        self.giver = giver
        self.target = target
        self.reward = reward
        self.__status = QuestStatus.NOT_STARTED

    def set_status(self, status: QuestStatus):
        self.__status = status

    def check_completion(self, result: dict):
        if self.type == QuestType.GIVE and result.get("item", None) and self.target == result["item"]:
            self.complete()
            return True
        if self.type == QuestType.TALK and self.target == result["npc"] and self.status == QuestStatus.NOT_COMPLETED:
            self.complete()
            return True
        if self.status == QuestStatus.NOT_STARTED:
            self.start()
        return False

    def is_completed(self):
        return self.__status == QuestStatus.COMPLETED
    
    @property
    def status(self) -> QuestStatus:
        return self.__status
    
    def complete(self):
        self.__status = QuestStatus.COMPLETED
        # typed world event: lets story beats with a quest_complete goal finish
        publish_story_event(QuestCompleted(quest=self.name, giver=self.giver, target=self.target))

    def start(self):
        self.__status = QuestStatus.NOT_COMPLETED

    def __str__(self):
        return "Quest: %s, type:%s, %s, reason:%s, %s, %s" % (self.name, self.type, self.target, self.reason, self.giver, self.reward)


def quest_to_dict(quest: Quest) -> dict:
    """Serialize a Quest to a plain dict for world/savegame storage."""
    return {
        'name': quest.name,
        'type': str(quest.type),
        'target': quest.target,
        'reason': quest.reason,
        'giver': getattr(quest.giver, 'name', quest.giver),
        'reward': quest.reward,
        'status': int(quest.status),
    }


def quest_from_dict(data: dict, default_giver: str = '') -> Quest:
    """Build a Quest from a serialized dict.

    ``data`` needs a 'type' ('give', 'talk' or 'kill', as string or
    QuestType int) and a non-empty 'target'; 'name', 'reason', 'giver',
    'reward' and 'status' are optional. ``default_giver`` is used when the
    dict has no 'giver'. Raises ValueError on malformed input.
    """
    if not isinstance(data, dict):
        raise ValueError('quest must be a dict')
    qtype = data.get('type', 'give')
    if isinstance(qtype, str):
        try:
            qtype = QuestType[qtype.strip().upper()]
        except KeyError:
            raise ValueError("unknown quest type '%s' (expected give, talk or kill)" % data.get('type'))
    else:
        try:
            qtype = QuestType(qtype)
        except ValueError:
            raise ValueError("unknown quest type '%s' (expected give, talk or kill)" % data.get('type'))
    target = data.get('target') or ''
    if not target:
        raise ValueError("quest needs a non-empty 'target'")
    quest = Quest(name=data.get('name') or 'quest',
                  type=qtype,
                  target=target,
                  reason=data.get('reason', ''),
                  giver=data.get('giver') or default_giver,
                  reward=data.get('reward') or {})
    status = data.get('status')
    if status is not None:
        quest.set_status(QuestStatus(int(status)))
    return quest
    
