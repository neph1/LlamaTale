import json
from tale.llm.responses.FollowResponse import FollowResponse
from tale.llm.responses.ActionResponse import ActionResponse
from tale.llm.schemas import FollowSchema, ActionSchema, DialogueSchema


class TestFollowResponse:

    def test_follow_response(self):
        response = '{"response":"yes", "reason":"because"}'
        follow_response = FollowResponse(FollowSchema.model_validate(json.loads(response)))
        assert follow_response.follow == True

        response = '{"response":"no", "reason":"because"}'
        follow_response = FollowResponse(FollowSchema.model_validate(json.loads(response)))
        assert follow_response.follow == False

        response = '{"response":"Yes, I will follow you.", "reason":"because"}'
        follow_response = FollowResponse(FollowSchema.model_validate(json.loads(response)))
        assert follow_response.follow == True

        # regression: substring matching made "maybe"/"anyway" count as yes
        for no_response in ('maybe', 'anyway', 'no way'):
            response = json.dumps({"response": no_response, "reason": "because"})
            follow_response = FollowResponse(FollowSchema.model_validate(json.loads(response)))
            assert follow_response.follow == False


class TestDialogueSchema:

    def test_sentiment_enum(self):
        for sentiment in ('friendly', 'neutral', 'wary', 'hostile'):
            model = DialogueSchema.model_validate({'response': 'hi', 'sentiment': sentiment})
            assert model.sentiment == sentiment

    def test_sentiment_normalized(self):
        model = DialogueSchema.model_validate({'response': 'hi', 'sentiment': 'Kind'})
        assert model.sentiment == 'neutral'
        model = DialogueSchema.model_validate({'response': 'hi', 'sentiment': ''})
        assert model.sentiment is None
        model = DialogueSchema.model_validate({'response': 'hi'})
        assert model.sentiment is None


class TestActionResponse:

    def test_action_response(self):
        model = ActionSchema.model_validate({
            "goal": "get the item",
            "thoughts": "I need it",
            "action": "take",
            "target": "sword",
            "text": "",
        })
        response = ActionResponse(model)
        assert response.goal == "get the item"
        assert response.thoughts == "I need it"
        assert response.action == "take"
        assert response.target == "sword"
        assert response.text == ""
