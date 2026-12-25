import base64
import os
from typing import Optional

import requests
import yaml

from .base_gen import ImageGeneratorBase


class OpenAI(ImageGeneratorBase):
    """Generate images with the OpenAI Images API or a compatible endpoint."""

    requires_server_address = False
    CONFIG_FILE = 'openai_image.yaml'
    DEFAULT_BASE_URL = 'https://api.openai.com/v1'
    DEFAULT_MODEL = 'gpt-image-1'
    DEFAULT_SIZE = '1024x1024'
    DEFAULT_REQUEST_TIMEOUT = 120

    def __init__(self, base_url: str = None, api_key: str = None, model: str = None,
                 size: str = None, request_timeout: float = None) -> None:
        self.config = self._load_config()
        self.base_url = (base_url or os.environ.get('LLAMATALE_IMAGE_GEN_BASE_URL') or
                         os.environ.get('OPENAI_BASE_URL') or self.config.get('BASE_URL') or
                         self.DEFAULT_BASE_URL).rstrip('/')
        self.api_key = api_key if api_key is not None else (
            os.environ.get('LLAMATALE_IMAGE_GEN_API_KEY') or
            os.environ.get('OPENAI_API_KEY') or ''
        )
        self.model = (model or os.environ.get('LLAMATALE_IMAGE_GEN_MODEL') or
                      self.config.get('MODEL') or self.DEFAULT_MODEL)
        self.size = (size or os.environ.get('LLAMATALE_IMAGE_GEN_SIZE') or
                     self.config.get('SIZE') or self.DEFAULT_SIZE)
        if request_timeout is None:
            request_timeout = (os.environ.get('LLAMATALE_IMAGE_GEN_TIMEOUT') or
                               self.config.get('REQUEST_TIMEOUT') or self.DEFAULT_REQUEST_TIMEOUT)
        self.request_timeout = float(request_timeout)
        self.generate_in_background = bool(self.config.get('GENERATE_IN_BACKGROUND', False))
        super().__init__('/images/generations', url=f'{self.base_url}/images/generations')

    def _load_config(self) -> dict:
        path = os.path.realpath(os.path.join(os.path.dirname(__file__), '../../', self.CONFIG_FILE))
        try:
            with open(path, 'r') as stream:
                config = yaml.safe_load(stream) or {}
        except (OSError, yaml.YAMLError) as exc:
            print(f'Error loading OpenAI image configuration: {exc}')
            return {}
        if not isinstance(config, dict):
            print(f'Error loading OpenAI image configuration: {self.CONFIG_FILE} must contain a mapping')
            return {}
        return config

    def generate_image(self, prompt: str, save_path: str, image_name: str) -> bool:
        image_data = self.send_request(prompt)
        if not image_data:
            return False
        return self.convert_image(image_data, save_path, image_name)

    def send_request(self, prompt: str) -> Optional[str]:
        """Request an image and return its base64-encoded contents, or None on failure."""
        if not self.api_key:
            print('OpenAI image generation requires OPENAI_API_KEY or LLAMATALE_IMAGE_GEN_API_KEY')
            return None

        payload = {
            'model': self.model,
            'prompt': self._prompt_with_suffix(prompt),
            'size': self.size,
        }
        extra_params = self.config.get('EXTRA_PARAMS', {})
        if extra_params is None:
            extra_params = {}
        if not isinstance(extra_params, dict):
            print('OpenAI image configuration EXTRA_PARAMS must be a mapping')
            return None
        payload.update(extra_params)
        headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json',
        }
        try:
            response = requests.post(self.url, json=payload, headers=headers, timeout=self.request_timeout)
        except requests.RequestException as exc:
            print(f'Error submitting image request to OpenAI ({exc.__class__.__name__})')
            return None
        if not 200 <= response.status_code < 300:
            self._print_error(response)
            return None
        try:
            result = response.json()
        except ValueError as exc:
            print(f'Error parsing OpenAI image response: {exc}')
            return None

        data = result.get('data') if isinstance(result, dict) else None
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            print('OpenAI image response contained no image data')
            return None
        image = data[0]
        image_data = image.get('b64_json')
        if isinstance(image_data, str) and image_data:
            return image_data
        image_url = image.get('url')
        if isinstance(image_url, str) and image_url:
            return self._download_image(image_url)
        print('OpenAI image response contained neither b64_json nor url')
        return None

    def _prompt_with_suffix(self, prompt: str) -> str:
        suffix = self.config.get('ALWAYS_PROMPT') or ''
        return f'{prompt}, {suffix}' if suffix else prompt

    def _download_image(self, url: str) -> Optional[str]:
        try:
            response = requests.get(url, timeout=self.request_timeout)
        except requests.RequestException as exc:
            print(f'Error downloading OpenAI image ({exc.__class__.__name__})')
            return None
        if not 200 <= response.status_code < 300:
            self._print_error(response)
            return None
        if not response.content:
            print('OpenAI image download returned an empty response')
            return None
        return base64.b64encode(response.content).decode('ascii')

    def _print_error(self, response: requests.Response) -> None:
        print(f'OpenAI image request failed with HTTP {response.status_code}')
