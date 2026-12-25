import base64
import json

import requests
import responses

from tale.image_gen.openai import OpenAI
from tale.llm.llm_utils import LlmUtil
from tests.supportstuff import FakeIoUtil

BASE_URL = 'https://api.openai.com/v1'
GENERATIONS_URL = f'{BASE_URL}/images/generations'
IMAGE_URL = 'https://images.example.test/generated.png'


class TestOpenAIImageGen:

    def setup_method(self):
        with open('./tests/files/test.jpg', 'rb') as file:
            self.image_bytes = file.read()
        self.encoded_image = base64.b64encode(self.image_bytes).decode('ascii')

    def make_generator(self, **kwargs):
        options = {
            'base_url': BASE_URL,
            'api_key': 'test-key',
            'model': 'test-model',
            'size': '1024x1024',
            'request_timeout': 5,
        }
        options.update(kwargs)
        return OpenAI(**options)

    @responses.activate
    def test_generate_image_from_base64_response(self, tmp_path):
        generator = self.make_generator()
        responses.add(responses.POST, GENERATIONS_URL,
                      json={'data': [{'b64_json': self.encoded_image}]}, status=200)

        assert generator.generate_image('a cat', str(tmp_path), 'cat') is True
        assert (tmp_path / 'cat.jpg').exists()
        request = responses.calls[0].request
        assert request.headers['Authorization'] == 'Bearer test-key'
        assert json.loads(request.body) == {
            'model': 'test-model',
            'prompt': 'a cat',
            'size': '1024x1024',
        }

    @responses.activate
    def test_generate_image_from_url_response(self, tmp_path):
        generator = self.make_generator()
        responses.add(responses.POST, GENERATIONS_URL,
                      json={'data': [{'url': IMAGE_URL}]}, status=200)
        responses.add(responses.GET, IMAGE_URL, body=self.image_bytes, status=200)

        assert generator.generate_image('a cat', str(tmp_path), 'cat') is True
        assert (tmp_path / 'cat.jpg').exists()
        assert 'Authorization' not in responses.calls[1].request.headers

    @responses.activate
    def test_prompt_suffix_and_extra_params(self):
        generator = self.make_generator()
        generator.config['ALWAYS_PROMPT'] = 'closeup'
        generator.config['EXTRA_PARAMS'] = {
            'quality': 'high',
            'response_format': 'b64_json',
        }
        responses.add(responses.POST, GENERATIONS_URL,
                      json={'data': [{'b64_json': self.encoded_image}]}, status=200)

        assert generator.send_request('a cat') == self.encoded_image
        assert json.loads(responses.calls[0].request.body) == {
            'model': 'test-model',
            'prompt': 'a cat, closeup',
            'size': '1024x1024',
            'quality': 'high',
            'response_format': 'b64_json',
        }

    @responses.activate
    def test_missing_api_key(self, tmp_path):
        generator = self.make_generator(api_key='')

        assert generator.generate_image('a cat', str(tmp_path), 'cat') is False
        assert len(responses.calls) == 0

    @responses.activate
    def test_http_error(self, tmp_path):
        generator = self.make_generator()
        responses.add(responses.POST, GENERATIONS_URL,
                      json={'error': {'message': 'invalid request'}}, status=400)

        assert generator.generate_image('a cat', str(tmp_path), 'cat') is False

    @responses.activate
    def test_connection_error(self, tmp_path):
        generator = self.make_generator()
        responses.add(responses.POST, GENERATIONS_URL,
                      body=requests.ConnectionError('connection refused'))

        assert generator.generate_image('a cat', str(tmp_path), 'cat') is False

    @responses.activate
    def test_malformed_json_response(self, tmp_path):
        generator = self.make_generator()
        responses.add(responses.POST, GENERATIONS_URL, body='not json', status=200)

        assert generator.generate_image('a cat', str(tmp_path), 'cat') is False

    @responses.activate
    def test_empty_image_data(self, tmp_path):
        generator = self.make_generator()
        responses.add(responses.POST, GENERATIONS_URL, json={'data': []}, status=200)

        assert generator.generate_image('a cat', str(tmp_path), 'cat') is False

    @responses.activate
    def test_missing_image_fields(self, tmp_path):
        generator = self.make_generator()
        responses.add(responses.POST, GENERATIONS_URL, json={'data': [{}]}, status=200)

        assert generator.generate_image('a cat', str(tmp_path), 'cat') is False

    @responses.activate
    def test_image_download_error(self, tmp_path):
        generator = self.make_generator()
        responses.add(responses.POST, GENERATIONS_URL,
                      json={'data': [{'url': IMAGE_URL}]}, status=200)
        responses.add(responses.GET, IMAGE_URL, json={'error': 'not found'}, status=404)

        assert generator.generate_image('a cat', str(tmp_path), 'cat') is False

    @responses.activate
    def test_invalid_extra_params(self):
        generator = self.make_generator()
        generator.config['EXTRA_PARAMS'] = ['invalid']

        assert generator.send_request('a cat') is None
        assert len(responses.calls) == 0

    def test_environment_configuration(self, monkeypatch):
        monkeypatch.setenv('LLAMATALE_IMAGE_GEN_BASE_URL', 'https://images.example.test/v1')
        monkeypatch.setenv('LLAMATALE_IMAGE_GEN_MODEL', 'environment-model')
        monkeypatch.setenv('LLAMATALE_IMAGE_GEN_SIZE', '512x512')
        monkeypatch.setenv('OPENAI_API_KEY', 'environment-key')

        generator = OpenAI()

        assert generator.url == 'https://images.example.test/v1/images/generations'
        assert generator.model == 'environment-model'
        assert generator.size == '512x512'
        assert generator.api_key == 'environment-key'

    def test_story_loader_selects_openai_without_local_address(self, monkeypatch):
        monkeypatch.setenv('LLAMATALE_IMAGE_GEN_ADDRESS', '127.0.0.1')
        monkeypatch.setenv('LLAMATALE_IMAGE_GEN_PORT', '7860')
        monkeypatch.setenv('OPENAI_BASE_URL', BASE_URL)
        monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
        llm_util = LlmUtil(FakeIoUtil())

        llm_util._init_image_gen('OpenAI')

        assert isinstance(llm_util._image_gen, OpenAI)
        assert llm_util._image_gen.url == GENERATIONS_URL

    @responses.activate
    def test_story_loader_generates_image(self, monkeypatch, tmp_path):
        monkeypatch.setenv('OPENAI_BASE_URL', BASE_URL)
        monkeypatch.setenv('OPENAI_API_KEY', 'test-key')
        monkeypatch.setenv('LLAMATALE_IMAGE_GEN_MODEL', 'test-model')
        responses.add(responses.POST, GENERATIONS_URL,
                      json={'data': [{'b64_json': self.encoded_image}]}, status=200)
        llm_util = LlmUtil(FakeIoUtil())
        llm_util._init_image_gen('OpenAI')

        result = llm_util.generate_image(description='a cat', name='cat', save_path=str(tmp_path), copy_file=False)

        assert result is True
        assert (tmp_path / 'cat.jpg').exists()
