from tale.llm.schemas import FollowSchema


class FollowResponse:

    def __init__(self, model: FollowSchema):
        yes_responses = {'yes', 'y', 'true'}
        words = model.response.strip().lower().split()
        first_word = words[0].strip('.,!?;:') if words else ''
        self.follow = first_word in yes_responses
        self.reason = model.reason
