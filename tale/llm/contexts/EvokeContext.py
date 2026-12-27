from tale.llm.contexts.BaseContext import BaseContext

class EvokeContext(BaseContext):

    def __init__(self, story_context: str, history: str, time_of_day: str = 'day', extra_context: str = '') -> None:
        super().__init__(story_context)
        self.history = history
        self.time_of_day = time_of_day
        self.extra_context = extra_context

    def to_prompt_string(self) -> str:
        result = f"Story context:{self.story_context}; History:{self.history}; "
        if self.extra_context:
            result += f"{self.extra_context};"
        if self.time_of_day:
            result += f"Time of day:{self.time_of_day};"
        return result