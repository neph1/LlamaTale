import json

import pytest
import requests
import responses

from tale.image_gen.comfyui import ComfyUi
from tale.llm.LivingNpc import LivingNpc
from tale.llm.llm_utils import LlmUtil
from tale.thread_utils import do_in_background
from tests.supportstuff import FakeIoUtil

PROMPT_ID = 'test-prompt-id'
PROMPT_URL = 'http://127.0.0.1:8188/prompt'
HISTORY_URL = f'http://127.0.0.1:8188/history/{PROMPT_ID}'
VIEW_URL = 'http://127.0.0.1:8188/view'


def make_history_entry(status_str='success', images=None, messages=None):
    if images is None:
        images = [{'filename': 'image1.jpg', 'subfolder': '', 'type': 'output'}]
    return {
        PROMPT_ID: {
            'outputs': {'9': {'images': images}},
            'status': {'status_str': status_str, 'completed': True, 'messages': messages or []},
        }
    }


def make_workflow():
    """A workflow with arbitrary node ids, to verify lookup by class_type and links."""
    return {
        'samplerNode': {
            'inputs': {
                'seed': 1,
                'steps': 20,
                'cfg': 8,
                'sampler_name': 'euler',
                'scheduler': 'normal',
                'denoise': 1,
                'model': ['ckptNode', 0],
                'positive': ['posNode', 0],
                'negative': ['negNode', 0],
                'latent_image': ['latentNode', 0],
            },
            'class_type': 'KSampler',
        },
        'ckptNode': {'inputs': {'ckpt_name': 'model.safetensors'}, 'class_type': 'CheckpointLoaderSimple'},
        'latentNode': {'inputs': {'width': 512, 'height': 512, 'batch_size': 1}, 'class_type': 'EmptyLatentImage'},
        'posNode': {'inputs': {'text': '', 'clip': ['ckptNode', 1]}, 'class_type': 'CLIPTextEncode'},
        'negNode': {'inputs': {'text': '', 'clip': ['ckptNode', 1]}, 'class_type': 'CLIPTextEncode'},
    }


class TestComfyUi:

    def setup_method(self):
        with open('./tests/files/test.jpg', 'rb') as file:
            self.file_response = file.read()
        self.image_generator = ComfyUi()

    def mock_happy_path(self):
        responses.add(responses.POST, PROMPT_URL, json={'prompt_id': PROMPT_ID}, status=200)
        responses.add(responses.GET, HISTORY_URL, json=make_history_entry(), status=200)
        responses.add(responses.GET, VIEW_URL, body=self.file_response, status=200)

    def test_image_gen_config(self):
        image_generator = ComfyUi()
        assert image_generator.config['ALWAYS_PROMPT'] == 'closeup'
        assert image_generator.config['NEGATIVE_PROMPT'] == 'text, watermark, logo'
        assert image_generator.config['SEED'] == -1
        assert image_generator.config['SAMPLER'] == 'euler'
        assert image_generator.config['STEPS'] == 30
        assert image_generator.config['CFG_SCALE'] == 7.0
        assert image_generator.config['WIDTH'] == 512
        assert image_generator.config['HEIGHT'] == 512

    @responses.activate
    def test_image_gen(self, tmp_path):
        self.mock_happy_path()
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == True
        assert (tmp_path / 'test.jpg').exists()

    @responses.activate
    def test_generate_avatar(self, tmp_path):
        self.mock_happy_path()
        llm_util = LlmUtil(FakeIoUtil()) # type: LlmUtil
        llm_util._init_image_gen("ComfyUi")
        # Not copying file for now, due to test folder set up
        result = llm_util.generate_image(description='test prompt', name='test name', save_path=str(tmp_path), copy_file=False)
        assert result == True

    @responses.activate
    def test_generate_avatar_npc(self, tmp_path):
        self.mock_happy_path()
        llm_util = LlmUtil(FakeIoUtil()) # type: LlmUtil
        llm_util._init_image_gen("ComfyUi")
        npc = LivingNpc('test', 'f', age=30)
        assert npc.avatar == None
        result = llm_util.generate_image(description='test prompt', name='test name2', save_path=str(tmp_path), copy_file=False, target=npc)
        assert npc.avatar == 'test_name2.jpg'
        assert result == True

    def test_generate_avatar_no_image_gen(self, tmp_path):
        llm_util = LlmUtil(FakeIoUtil())
        result = llm_util.generate_image(description='test prompt', name='test name', save_path=str(tmp_path), copy_file=False)
        assert result == False

    @responses.activate
    def test_generate_in_background(self, tmp_path):
        self.mock_happy_path()
        lambda_task = lambda result_event: result_event.set() if self.image_generator.generate_image("Test image", str(tmp_path), "test") else result_event.clear()
        result = do_in_background(lambda_task)

        assert result

    @responses.activate
    def test_generate_avatar_npc_background(self, tmp_path):
        self.mock_happy_path()
        llm_util = LlmUtil(FakeIoUtil()) # type: LlmUtil
        llm_util._init_image_gen("ComfyUi")
        llm_util._image_gen.generate_in_background = True
        npc = LivingNpc('test', 'f', age=30)
        assert npc.avatar == None
        result = llm_util.generate_image(description='test prompt', name='test name2', save_path=str(tmp_path), copy_file=False, target=npc)
        assert npc.avatar == 'test_name2.jpg'
        assert result == True


class TestComfyUiErrors:

    def setup_method(self):
        with open('./tests/files/test.jpg', 'rb') as file:
            self.file_response = file.read()
        self.image_generator = ComfyUi()

    @responses.activate
    def test_prompt_http_error(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, json={'error': 'not found'}, status=400)
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_prompt_connection_error(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, body=requests.ConnectionError('connection refused'))
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_prompt_node_errors(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL,
                      json={'prompt_id': PROMPT_ID, 'node_errors': {'3': {'errors': ['unknown node']}}}, status=200)
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_prompt_missing_prompt_id(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, json={}, status=200)
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_history_http_error(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, json={'prompt_id': PROMPT_ID}, status=200)
        responses.add(responses.GET, HISTORY_URL, json={'error': 'not found'}, status=500)
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_history_connection_error(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, json={'prompt_id': PROMPT_ID}, status=200)
        responses.add(responses.GET, HISTORY_URL, body=requests.ConnectionError('connection refused'))
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_generation_error(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, json={'prompt_id': PROMPT_ID}, status=200)
        responses.add(responses.GET, HISTORY_URL,
                      json=make_history_entry(status_str='error', images=[], messages=[['execution_error', 'boom']]), status=200)
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_no_images(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, json={'prompt_id': PROMPT_ID}, status=200)
        responses.add(responses.GET, HISTORY_URL, json=make_history_entry(images=[]), status=200)
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_image_fetch_error(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, json={'prompt_id': PROMPT_ID}, status=200)
        responses.add(responses.GET, HISTORY_URL, json=make_history_entry(), status=200)
        responses.add(responses.GET, VIEW_URL, json={'error': 'not found'}, status=404)
        result = self.image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_timeout_waiting_for_result(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, json={'prompt_id': PROMPT_ID}, status=200)
        responses.add(responses.GET, HISTORY_URL, json={}, status=200)
        image_generator = ComfyUi(max_wait=0.05, poll_interval=0.01)
        result = image_generator.generate_image("Test image", str(tmp_path), "test")
        assert result == False

    @responses.activate
    def test_generate_in_background_no_response(self, tmp_path):
        responses.add(responses.POST, PROMPT_URL, json={'error': 'not found'}, status=400)
        lambda_task = lambda result_event: result_event.set() if self.image_generator.generate_image("Test image", str(tmp_path), "test") else result_event.clear()

        result = do_in_background(lambda_task)

        assert result == False


class TestComfyUiWorkflow:

    def setup_method(self):
        self.image_generator = ComfyUi()

    def test_setters_find_nodes_by_class_type(self):
        workflow = make_workflow()
        self.image_generator.set_model(workflow, 'other.safetensors')
        self.image_generator._set_text_prompts(workflow, 'a cat', 'blurry')
        self.image_generator._set_sampler(workflow, 'Euler', 7.0, 42, 30, 'normal')
        self.image_generator._set_image_size(workflow, 256, 128)

        assert workflow['ckptNode']['inputs']['ckpt_name'] == 'other.safetensors'
        assert workflow['posNode']['inputs']['text'] == 'a cat'
        assert workflow['negNode']['inputs']['text'] == 'blurry'
        assert workflow['samplerNode']['inputs']['sampler_name'] == 'euler'
        assert workflow['samplerNode']['inputs']['cfg'] == 7.0
        assert workflow['samplerNode']['inputs']['seed'] == 42
        assert workflow['samplerNode']['inputs']['steps'] == 30
        assert workflow['samplerNode']['inputs']['scheduler'] == 'normal'
        assert workflow['latentNode']['inputs']['width'] == 256
        assert workflow['latentNode']['inputs']['height'] == 128

    def test_random_seed(self):
        workflow = make_workflow()
        self.image_generator._set_sampler(workflow, 'euler', 7.0, -1, 30)
        assert workflow['samplerNode']['inputs']['seed'] != -1

    def test_missing_node_raises(self):
        with pytest.raises(ValueError):
            self.image_generator._set_sampler({}, 'euler', 7.0, 1, 30)
        with pytest.raises(ValueError):
            self.image_generator.set_model({}, 'model.safetensors')
        with pytest.raises(ValueError):
            self.image_generator._set_image_size({}, 512, 512)

    def test_broken_prompt_link_raises(self):
        workflow = make_workflow()
        del workflow['posNode']
        with pytest.raises(ValueError):
            self.image_generator._set_text_prompts(workflow, 'a cat', 'blurry')

    def test_prepare_workflow_with_shipped_file(self):
        workflow = self.image_generator._prepare_workflow('a cat', 'blurry', 42, 'euler', 30, 7.0, 256, 128, 'normal', 'model.safetensors')
        assert workflow['6']['inputs']['text'] == 'a cat'
        assert workflow['7']['inputs']['text'] == 'blurry'
        assert workflow['3']['inputs']['seed'] == 42
        assert workflow['3']['inputs']['steps'] == 30
        assert workflow['4']['inputs']['ckpt_name'] == 'model.safetensors'
        assert workflow['5']['inputs']['width'] == 256
        assert workflow['5']['inputs']['height'] == 128

    def test_send_request_with_broken_workflow_file(self, tmp_path, monkeypatch):
        broken = tmp_path / 'broken_workflow.json'
        broken.write_text('this is not json')
        monkeypatch.setattr(self.image_generator, '_load_workflow', lambda name: str(broken))
        result = self.image_generator.send_request('a cat', 'blurry', 42, 'euler', 30, 7.0, 512, 512)
        assert result is None

    def test_send_request_with_invalid_workflow(self, tmp_path, monkeypatch):
        invalid = tmp_path / 'invalid_workflow.json'
        invalid.write_text(json.dumps({'1': {'inputs': {}, 'class_type': 'SaveImage'}}))
        monkeypatch.setattr(self.image_generator, '_load_workflow', lambda name: str(invalid))
        result = self.image_generator.send_request('a cat', 'blurry', 42, 'euler', 30, 7.0, 512, 512)
        assert result is None
