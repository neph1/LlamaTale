import json
import os
from aioresponses import aioresponses
import responses

import yaml
from tale.errors import LlmResponseException
from tale.llm import llm_config
from tale.llm.llm_io import IoUtil
from tale.llm.schemas import FollowSchema
from tale.player import Player, PlayerConnection
from tale.tio.iobase import IoAdapterBase


class TestLlmIo():

    def _load_config(self) -> dict:
        return llm_config.load_config()

    def _load_backend_config(self, backend) -> dict:
        with open(os.path.realpath(os.path.join(os.path.dirname(__file__), f"../backend_{backend}.yaml")), "r") as stream:
            try:
                return yaml.safe_load(stream)
            except yaml.YAMLError as exc:
                print(exc)

    def test_set_prompt_kobold_cpp(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'kobold_cpp'
        backend_config = self._load_backend_config('kobold_cpp')
        prompt = config_file['BASE_PROMPT']
        assert('### Instruction' not in prompt)
        assert('### Response' not in prompt)
        assert('USER_START' in prompt)
        assert('USER_END' not in prompt)
        request_body = json.loads(backend_config['DEFAULT_BODY'])

        io_util = IoUtil(config=config_file, backend_config=backend_config)
        result = io_util.io_adapter.set_prompt(request_body=request_body, prompt=prompt, context='context')
        if io_util.io_adapter.place_context_in_memory:
            assert(result['memory'] == '<context>context</context>')
        else:
            assert('<context>context</context>' in result['prompt'])

    def test_set_prompt_openai(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'openai'
        backend_config = self._load_backend_config('openai')
        prompt = config_file['BASE_PROMPT']
        assert('### Instruction' not in prompt)
        assert('### Response' not in prompt)
        assert('USER_START' in prompt)
        assert('USER_END' not in prompt)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        result = io_util.io_adapter.set_prompt(request_body=request_body, prompt=prompt, context='')

    def test_set_prompt_llama_cpp(self):

        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        prompt = config_file['BASE_PROMPT']
        assert('### Instruction' not in prompt)
        assert('### Response' not in prompt)
        assert('USER_START' in prompt)
        assert('USER_END' not in prompt)
        request_body = json.loads(backend_config['DEFAULT_BODY'])

        io_util = IoUtil(config=config_file, backend_config=backend_config)
        result = io_util.io_adapter.set_prompt(request_body=request_body, prompt=prompt, context='context')
        # story context goes in the system message, the instruction in the user message
        assert('<context>context</context>' in result['messages'][0]['content'])
        assert('<context>context</context>' not in result['messages'][1]['content'])
        assert('[USER_START]' not in result['messages'][1]['content'])

    def test_set_prompt_llama_cpp_moves_pre_prompt_to_system(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        pre_prompt = config_file['PRE_PROMPT']
        prompt = pre_prompt + 'Do the thing.'
        request_body = json.loads(backend_config['DEFAULT_BODY'])

        io_util = IoUtil(config=config_file, backend_config=backend_config)
        result = io_util.io_adapter.set_prompt(request_body=request_body, prompt=prompt, context='ctx')
        assert pre_prompt in result['messages'][0]['content']
        assert result['messages'][1]['content'] == 'Do the thing.'

    def test_kobold_cpp_does_not_support_json_schema(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'kobold_cpp'
        backend_config = self._load_backend_config('kobold_cpp')
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        assert io_util.io_adapter.supports_json_schema == False

    def test_structured_request_embeds_schema_in_prompt_without_support(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'kobold_cpp'
        backend_config = self._load_backend_config('kobold_cpp')
        backend_config['STREAM'] = False
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        seen = {}

        def fake_post(url, headers=None, data=None):
            seen['body'] = json.loads(data)
            class Resp:
                status_code = 200
                text = json.dumps({'results': [{'text': json.dumps({'response': 'yes', 'reason': 'r'})}]})
            return Resp()

        import tale.llm.llm_io as llm_io_module
        original = llm_io_module.requests.post
        llm_io_module.requests.post = fake_post
        try:
            request_body = json.loads(backend_config['DEFAULT_BODY'])
            model = io_util.structured_request(request_body, prompt='base prompt', model=FollowSchema)
        finally:
            llm_io_module.requests.post = original
        assert model.response == 'yes'
        assert 'response_format' not in seen['body']
        assert 'matching this schema' in seen['body']['prompt'].lower()


    def test_password_in_header(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'kobold_cpp'

        backend_config = self._load_backend_config('kobold_cpp')
        io_util = IoUtil(config=config_file, backend_config=backend_config)

        assert not io_util.headers

        backend_config = self._load_backend_config('kobold_cpp')
        backend_config['API_PASSWORD'] = 'test_password'
        io_util = IoUtil(config=config_file, backend_config=backend_config)

        assert io_util.headers['Authorization'] == f"Bearer {backend_config['API_PASSWORD']}"

    @responses.activate
    def test_error_response(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'kobold_cpp'
        backend_config = self._load_backend_config('kobold_cpp')
        responses.add(responses.POST, backend_config['URL'] + backend_config['ENDPOINT'],
                    json={'error': 'internal server error'}, status=500)
        io_util = IoUtil(config=config_file, backend_config=backend_config)

        try:
            io_util.synchronous_request(request_body=json.loads(backend_config['DEFAULT_BODY']), prompt='test evoke', context='')
            assert False, "Expected LlmResponseException"
        except LlmResponseException as exc:
            assert 'HTTP 500' in str(exc)
            assert 'internal server error' in str(exc)

    @responses.activate
    def test_structured_request_sets_response_format(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        responses.add(responses.POST, backend_config['URL'] + backend_config['ENDPOINT'],
                    json={'choices': [{'message': {'content': '{"response": "yes", "reason": "because"}'}}]}, status=200)
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        model = io_util.structured_request(request_body=request_body, prompt='test', model=FollowSchema, context='')
        assert model.response == 'yes'
        assert model.reason == 'because'
        assert 'response_format' in request_body
        assert request_body['response_format']['type'] == 'json_schema'
        assert request_body['response_format']['json_schema']['name'] == 'FollowSchema'

    @responses.activate
    def test_structured_request_koboldcpp(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'kobold_cpp'
        backend_config = self._load_backend_config('kobold_cpp')
        responses.add(responses.POST, backend_config['URL'] + backend_config['ENDPOINT'],
                    json={'results': [{'text': '{"response": "no", "reason": "not interested"}'}]}, status=200)
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        model = io_util.structured_request(request_body=request_body, prompt='test', model=FollowSchema, context='')
        assert model.response == 'no'
        assert model.reason == 'not interested'
        # kobold_cpp ignores response_format, so the schema goes into the prompt
        assert 'response_format' not in request_body

    @responses.activate
    def test_structured_request_multi_part_content(self):
        """Reasoning models (DeepSeek, QwQ) return content as a list of typed parts."""
        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        multi_part = [
            {'type': 'thinking', 'thinking': 'Let me think about this...'},
            {'type': 'text', 'text': '{"response": "yes", "reason": "because"}'},
        ]
        responses.add(responses.POST, backend_config['URL'] + backend_config['ENDPOINT'],
                    json={'choices': [{'message': {'content': multi_part}}]}, status=200)
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        model = io_util.structured_request(request_body=request_body, prompt='test', model=FollowSchema, context='')
        assert model.response == 'yes'
        assert model.reason == 'because'

    @responses.activate
    def test_parse_result_multi_part_content(self):
        """LlamaCppAdapter.parse_result should concatenate text parts from multi-part content."""
        from tale.llm.io_adapters import LlamaCppAdapter
        adapter = LlamaCppAdapter('http://localhost:8080', '/v1/chat/completions', '', '', '', '')
        multi_part = [
            {'type': 'thinking', 'thinking': 'internal reasoning'},
            {'type': 'text', 'text': 'Hello '},
            {'type': 'text', 'text': 'world'},
        ]
        result = json.dumps({'choices': [{'message': {'content': multi_part}}]})
        assert adapter.parse_result(result) == 'Hello world'

    @responses.activate
    def test_structured_request_retries_on_truncated_json(self):
        """Truncated JSON (EOF mid-string) should trigger one retry, then succeed."""
        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        url = backend_config['URL'] + backend_config['ENDPOINT']
        # First response: truncated JSON; second: complete
        responses.add(responses.POST, url,
                    json={'choices': [{'message': {'content': '{"response": "By the tim...the river mending as we'}}]}, status=200)
        responses.add(responses.POST, url,
                    json={'choices': [{'message': {'content': '{"response": "Hello there", "reason": "greeting"}'}}]}, status=200)
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        model = io_util.structured_request(request_body=request_body, prompt='test', model=FollowSchema, context='')
        assert model.response == 'Hello there'
        assert model.reason == 'greeting'

    @responses.activate
    def test_structured_request_retry_exhausted_raises(self):
        """If all retries fail, the last error is raised."""
        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        url = backend_config['URL'] + backend_config['ENDPOINT']
        # Both attempts return truncated JSON
        for _ in range(2):
            responses.add(responses.POST, url,
                        json={'choices': [{'message': {'content': '{"response": "truncated...'}}]}, status=200)
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        try:
            io_util.structured_request(request_body=request_body, prompt='test', model=FollowSchema, context='')
            assert False, "Expected LlmResponseException"
        except LlmResponseException as exc:
            assert 'Failed to validate' in str(exc)

    @responses.activate
    def test_structured_request_http_error_includes_body(self):
        """Non-200 from backend should raise with the HTTP status and body in the message."""
        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        responses.add(responses.POST, backend_config['URL'] + backend_config['ENDPOINT'],
                    json={'error': {'message': 'model overloaded'}}, status=503)
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        try:
            io_util.structured_request(request_body=request_body, prompt='test', model=FollowSchema, context='')
            assert False, "Expected LlmResponseException"
        except LlmResponseException as exc:
            assert 'HTTP 503' in str(exc)
            assert 'model overloaded' in str(exc)

    @responses.activate
    def test_structured_request_falls_back_to_non_strict(self):
        """If the server rejects strict:true, structured_request retries without strict."""
        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        url = backend_config['URL'] + backend_config['ENDPOINT']
        # First call (strict) rejected with 400 mentioning 'strict'
        responses.add(responses.POST, url,
                    json={'error': {'message': 'strict mode not supported for this model'}}, status=400)
        # Second call (non-strict) succeeds
        responses.add(responses.POST, url,
                    json={'choices': [{'message': {'content': '{"response": "yes", "reason": "ok"}'}}]}, status=200)
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        model = io_util.structured_request(request_body=request_body, prompt='test', model=FollowSchema, context='')
        assert model.response == 'yes'
        assert model.reason == 'ok'

    @responses.activate
    def test_parse_result_null_content(self):
        """Reasoning models may return content: null when truncated."""
        from tale.llm.io_adapters import LlamaCppAdapter
        adapter = LlamaCppAdapter('http://localhost:8080', '/v1/chat/completions', '', '', '', '')
        result = json.dumps({'choices': [{'message': {'content': None, 'reasoning_content': 'long thinking...'}}]})
        assert adapter.parse_result(result) == ''

    @responses.activate
    def test_parse_result_only_thinking_parts(self):
        """Multi-part content with only thinking parts returns empty string."""
        from tale.llm.io_adapters import LlamaCppAdapter
        adapter = LlamaCppAdapter('http://localhost:8080', '/v1/chat/completions', '', '', '', '')
        result = json.dumps({'choices': [{'message': {'content': [
            {'type': 'thinking', 'thinking': 'only reasoning, no text output'}
        ]}}]})
        assert adapter.parse_result(result) == ''

    @responses.activate
    def test_parse_result_string_content(self):
        """LlamaCppAdapter.parse_result should pass through plain string content."""
        from tale.llm.io_adapters import LlamaCppAdapter
        adapter = LlamaCppAdapter('http://localhost:8080', '/v1/chat/completions', '', '', '', '')
        result = json.dumps({'choices': [{'message': {'content': 'plain text'}}]})
        assert adapter.parse_result(result) == 'plain text'

    @responses.activate
    def test_structured_request_validation_error(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        responses.add(responses.POST, backend_config['URL'] + backend_config['ENDPOINT'],
                    json={'choices': [{'message': {'content': 'not valid json'}}]}, status=200)
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        try:
            io_util.structured_request(request_body=request_body, prompt='test', model=FollowSchema, context='')
            assert False, "Expected LlmResponseException"
        except LlmResponseException:
            pass

    @responses.activate
    def test_structured_request_empty_response(self):
        config_file = self._load_config()
        config_file['BACKEND'] = 'llama_cpp'
        backend_config = self._load_backend_config('llama_cpp')
        responses.add(responses.POST, backend_config['URL'] + backend_config['ENDPOINT'],
                    json={'choices': [{'message': {'content': ''}}]}, status=200)
        io_util = IoUtil(config=config_file, backend_config=backend_config)
        request_body = json.loads(backend_config['DEFAULT_BODY'])
        try:
            io_util.structured_request(request_body=request_body, prompt='test', model=FollowSchema, context='')
            assert False, "Expected LlmResponseException"
        except LlmResponseException:
            pass

    @responses.activate
    def test_stream_kobold_cpp(self):
        config = {'BACKEND':'kobold_cpp', 'USER_START':'', 'USER_END':''}
        with open(os.path.realpath(os.path.join(os.path.dirname(__file__), f"../backend_kobold_cpp.yaml")), "r") as stream:
            try:
                backend_config = yaml.safe_load(stream)
            except yaml.YAMLError as exc:
                print(exc)
        io_util = IoUtil(config=config, backend_config=backend_config)
        io_util.stream = True
        conn = PlayerConnection(Player('test', 'm'))

        responses.add(responses.POST, backend_config['URL'] + backend_config['DATA_ENDPOINT'],
                    json={'results':[{'text':'stream test'}]}, status=200)
        with aioresponses() as mocked_responses:
            mocked_responses.post(backend_config['URL'] + backend_config['STREAM_ENDPOINT'],
                                 status=200,
                                 body="{'results':[{'text':'stream test'}]}")
            result = io_util.stream_request(request_body=json.loads(backend_config['DEFAULT_BODY']), prompt='test evoke', context='', io = IoAdapterBase(conn))
            assert(result == 'stream test')

    def test_kobold_process_result_waits_for_stable_text(self):
        # regression: used to stop after 4 tries (~1s), truncating longer generations
        import tale.llm.io_adapters as adapters
        config = {'BACKEND': 'kobold_cpp', 'USER_START': '', 'USER_END': ''}
        with open(os.path.realpath(os.path.join(os.path.dirname(__file__), "../backend_kobold_cpp.yaml")), "r") as stream:
            backend_config = yaml.safe_load(stream)
        io_util = IoUtil(config=config, backend_config=backend_config)
        adapter = io_util.io_adapter

        texts = iter(['hel', 'hello', 'hello world', 'hello world', 'hello world', 'hello world', 'hello world'])
        class Resp:
            def __init__(self, text):
                self.text = json.dumps({'results': [{'text': text}]})
        original_post = adapters.requests.post
        original_sleep = adapters.time.sleep
        adapters.requests.post = lambda url: Resp(next(texts))
        adapters.time.sleep = lambda s: None
        try:
            result = adapter._do_process_result('http://x', io=None, wait=True)
        finally:
            adapters.requests.post = original_post
            adapters.time.sleep = original_sleep
        assert result == 'hello world'

    def test_llama_cpp_process_stream_line(self):
        config = {'BACKEND': 'llama_cpp', 'USER_START': '', 'USER_END': ''}
        with open(os.path.realpath(os.path.join(os.path.dirname(__file__), "../backend_llama_cpp.yaml")), "r") as stream:
            backend_config = yaml.safe_load(stream)
        io_util = IoUtil(config=config, backend_config=backend_config)
        adapter = io_util.io_adapter
        conn = PlayerConnection(Player('test', 'm'))
        io = IoAdapterBase(conn)
        line = 'data: {"choices":[{"delta":{"content":"abc"}}]}'
        assert adapter._process_stream_line(line, io, '') == 'abc'
        assert adapter._process_stream_line('   ', io, 'abc') == 'abc'

    def test_stream_llama_cpp(self):
        config = {'BACKEND':'llama_cpp', 'USER_START':'', 'USER_END':''}
        with open(os.path.realpath(os.path.join(os.path.dirname(__file__), f"../backend_llama_cpp.yaml")), "r") as stream:
            try:
                backend_config = yaml.safe_load(stream)
            except yaml.YAMLError as exc:
                print(exc)
        io_util = IoUtil(config=config, backend_config=backend_config)
        io_util.stream = True
        conn = PlayerConnection(Player('test', 'm'))

        with aioresponses() as mocked_responses:
            mocked_responses.post(backend_config['URL'] + backend_config['STREAM_ENDPOINT'],
                                 status=200,
                                 body='data: {"choices":[{"delta":{"content":"stream test"}}]}')
            result = io_util.stream_request(request_body=json.loads(backend_config['DEFAULT_BODY']), prompt='test evoke', context='', io = IoAdapterBase(conn))
            assert(result == 'stream test')
