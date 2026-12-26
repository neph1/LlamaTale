import base64
import json

import os
import random
import time
from typing import Optional

import requests
import yaml
from .base_gen import ImageGeneratorBase

class ComfyUi(ImageGeneratorBase):
    """ Generating images using the COMFY_UI API (comfy-ui)"""

    def __init__(self, address: str = '127.0.0.1', port: int = 8188, request_timeout: int = 30,
                 max_wait: int = 300, poll_interval: float = 1.0) -> None:
        super().__init__("/prompt", address, port)
        self.request_timeout = request_timeout
        self.max_wait = max_wait
        self.poll_interval = poll_interval
        with open(os.path.realpath(os.path.join(os.path.dirname(__file__), "../../comfy_ui.yaml")), "r") as stream:
            try:
                self.config = yaml.safe_load(stream)
                self.generate_in_background = self.config['GENERATE_IN_BACKGROUND']
            except yaml.YAMLError as exc:
                print(exc)

    def generate_image(self, prompt: str, save_path: str, image_name: str) -> bool:
        """Generate an image from text."""
        image_data = self.send_request(prompt + ', ' + self.config['ALWAYS_PROMPT'], self.config['NEGATIVE_PROMPT'], self.config['SEED'], self.config['SAMPLER'], self.config['STEPS'], self.config['CFG_SCALE'], self.config['WIDTH'], self.config['HEIGHT'], self.config['SCHEDULER'], self.config['MODEL'])
        if not image_data:
            return False
        return self.convert_image(image_data[0], save_path, image_name)

    def send_request(self, prompt, negative_prompt: str, seed: int, sampler: str, steps: int, cfg_scale: float, width: int, height: int, scheduler: str = '', model: str = '') -> Optional[list]:
        """Submit a workflow to ComfyUI, wait for completion and return the generated
        images as base64 strings, or None if anything went wrong."""
        try:
            workflow = self._prepare_workflow(prompt, negative_prompt, seed, sampler, steps, cfg_scale, width, height, scheduler, model)
        except (OSError, ValueError) as exc:
            print(f"Error preparing ComfyUI workflow: {exc}")
            return None

        try:
            response = requests.post(self.url, json={"prompt": workflow}, timeout=self.request_timeout)
        except requests.RequestException as exc:
            print(f"Error submitting prompt to ComfyUI at {self.url}: {exc}")
            return None
        if response.status_code != 200:
            self._print_error(response)
            return None
        try:
            result = response.json()
            prompt_id = result['prompt_id']
        except (json.JSONDecodeError, KeyError) as exc:
            print(f"Error parsing ComfyUI prompt response: {exc}")
            return None
        if result.get('node_errors'):
            print(f"ComfyUI reported node errors: {result['node_errors']}")
            return None

        entry = self._wait_for_result(prompt_id)
        if entry is None:
            return None
        return self._extract_images(entry)

    def _prepare_workflow(self, prompt: str, negative_prompt: str, seed: int, sampler: str, steps: int,
                          cfg_scale: float, width: int, height: int, scheduler: str, model: str) -> dict:
        path = self._load_workflow('comfy_ui_workflow.json')
        with open(path) as f:
            workflow = json.load(f)

        if model:
            workflow = self.set_model(workflow, model)

        workflow = self._set_text_prompts(workflow, prompt, negative_prompt)
        workflow = self._set_sampler(workflow, sampler, cfg_scale, seed, steps, scheduler)
        workflow = self._set_image_size(workflow, width, height)
        return workflow

    def _wait_for_result(self, prompt_id: str) -> Optional[dict]:
        """Poll the ComfyUI history until the prompt completes. Returns the history
        entry, or None on timeout or if the server can't be reached."""
        start = time.monotonic()
        while time.monotonic() - start < self.max_wait:
            data = self._fetch_history(prompt_id)
            if data is None:
                return None
            entry = data.get(prompt_id)
            if entry is not None:
                return entry
            time.sleep(self.poll_interval)
        print(f"Timed out after {self.max_wait}s waiting for ComfyUI prompt {prompt_id}")
        return None

    def _fetch_history(self, prompt_id: str) -> Optional[dict]:
        """Fetch the raw history for a prompt. Returns None on request or parse failure."""
        try:
            response = requests.get(f"http://{self.address}:{self.port}/history/{prompt_id}", timeout=self.request_timeout)
        except requests.RequestException as exc:
            print(f"Error fetching ComfyUI history for prompt {prompt_id}: {exc}")
            return None
        if response.status_code != 200:
            self._print_error(response)
            return None
        try:
            return response.json()
        except json.JSONDecodeError as exc:
            print(f"Error parsing ComfyUI history for prompt {prompt_id}: {exc}")
            return None

    def _extract_images(self, entry: dict) -> Optional[list]:
        """Download all output images of a completed history entry."""
        status = entry.get('status', {})
        if status.get('status_str') == 'error':
            print(f"ComfyUI generation failed: {status.get('messages')}")
            return None
        images = []
        for node_output in entry.get('outputs', {}).values():
            for image in node_output.get('images', []):
                image_data = self.get_image(image.get('filename', ''), image.get('subfolder', ''), image.get('type', 'output'))
                if image_data:
                    images.append(image_data)
        if not images:
            print("ComfyUI completed but returned no images")
            return None
        return images

    def get_image(self, filename, subfolder, folder_type) -> Optional[str]:
        data = {"filename": filename, "subfolder": subfolder, "type": folder_type}
        try:
            response = requests.get(f"http://{self.address}:{self.port}/view", params=data, timeout=self.request_timeout)
        except requests.RequestException as exc:
            print(f"Error fetching image {filename} from ComfyUI: {exc}")
            return None
        if response.status_code == 200:
            return base64.b64encode(response.content).decode('utf-8')
        self._print_error(response)
        return None

    def _print_error(self, response: requests.Response):
        try:
            print("Error:")
            print(str(response.json()))
        except json.JSONDecodeError:
            print(f"Error: HTTP {response.status_code}, unable to parse error data.")

    def _find_node(self, data: dict, class_type: str) -> dict:
        for node in data.values():
            if isinstance(node, dict) and node.get('class_type') == class_type:
                return node
        raise ValueError(f"workflow has no node of type '{class_type}'")

    def set_model(self, data: dict, model: str):
        node = self._find_node(data, 'CheckpointLoaderSimple')
        node['inputs']['ckpt_name'] = model
        return data

    def _load_workflow(self, workflow: str) -> dict:
        file_path = os.path.join(os.path.dirname(__file__) + '/../../', workflow)
        return file_path

    def _set_text_prompts(self, data: dict, prompt: str, negative_prompt: str) -> dict:
        sampler = self._find_node(data, 'KSampler')
        links = sampler.get('inputs', {})
        for link_name, text in (('positive', prompt), ('negative', negative_prompt)):
            link = links.get(link_name)
            if not link:
                raise ValueError(f"KSampler node has no '{link_name}' input link")
            node = data.get(str(link[0]))
            if node is None:
                raise ValueError(f"KSampler '{link_name}' link points to missing node {link[0]}")
            node['inputs']['text'] = text
        return data

    def _set_sampler(self, data: dict, sampler: str, cfg: float, seed: int, steps: int, scheduler: str = '') -> dict:
        node = self._find_node(data, 'KSampler')
        node['inputs']['sampler_name'] = sampler.lower()
        node['inputs']['cfg'] = cfg
        node['inputs']['seed'] = random.randint(0, 18446744073709552000) if seed == -1 else seed
        node['inputs']['steps'] = steps
        if scheduler:
            node['inputs']['scheduler'] = scheduler
        return data

    def _set_image_size(self, data: dict, width: int = 512, height: int = 512) -> dict:
        node = self._find_node(data, 'EmptyLatentImage')
        node['inputs']['width'] = width
        node['inputs']['height'] = height
        return data
