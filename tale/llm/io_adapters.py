
from abc import ABC, abstractmethod
import asyncio
import json
import time

import aiohttp
import requests

from tale.errors import LlmResponseException
from tale.player import PlayerConnection


class AbstractIoAdapter(ABC):

    # Whether the backend honors response_format: json_schema. Backends that
    # don't (e.g. kobold_cpp's /api/v1/generate) need the schema in the prompt.
    supports_json_schema = True

    def __init__(self, url: str, stream_endpoint: str, user_start_prompt: str = '', user_end_prompt: str = '', system_start_prompt: str = '', prompt_end: str = '', pre_prompt: str = ''):
        self.url = url
        self.stream_endpoint = stream_endpoint
        self.system_start_prompt = system_start_prompt
        self.user_start_prompt = user_start_prompt
        self.user_end_prompt = user_end_prompt
        self.prompt_end = prompt_end
        self.pre_prompt = pre_prompt

    @abstractmethod
    def stream_request(self, headers: dict, request_body: dict, io = None, wait: bool = False) -> str:
        pass
        
    @abstractmethod
    async def _do_stream_request(self, url: str, request_body: dict,) -> bool:
        pass

    @abstractmethod
    def parse_result(self, result: str) -> str:
        pass
    
    @abstractmethod
    def set_prompt(self, request_body: dict, prompt: str, context: str = '') -> dict:
        pass

class KoboldCppAdapter(AbstractIoAdapter):

    # /api/v1/generate ignores response_format, so structured requests must
    # carry the JSON schema in the prompt text instead.
    supports_json_schema = False

    def __init__(self, url: str, stream_endpoint: str, data_endpoint: str, user_start_prompt: str, user_end_prompt: str, system_start_prompt: str = '', prompt_end: str = '', pre_prompt: str = ''):
        super().__init__(url, stream_endpoint, user_start_prompt, user_end_prompt, system_start_prompt, prompt_end, pre_prompt)
        self.data_endpoint = data_endpoint
        self.place_context_in_memory = False

    def stream_request(self, headers: dict, request_body: dict, io: PlayerConnection = None, wait: bool = False) -> str:
        result = asyncio.run(self._do_stream_request(self.url + self.stream_endpoint, headers, request_body))

        try:
            if result:
                return self._do_process_result(self.url + self.data_endpoint, io, wait)
        except LlmResponseException as exc:
            print("Error parsing response from backend - ", exc)
        return ''

    async def _do_stream_request(self, url: str, headers: dict, request_body: dict,) -> bool:
        """ Send request to stream endpoint async to not block the main thread"""
        async with aiohttp.ClientSession() as session:
            session.headers.update(headers)
            async with session.post(url, data=json.dumps(request_body)) as response:
                if response.status == 200:
                    return True
                else:
                    print("Error occurred:", response.status)

    def _do_process_result(self, url, io: PlayerConnection, wait: bool = False, timeout: float = 60.0) -> str:
        """ Poll the check endpoint until generation stops growing (or timeout).

        Generations longer than ~1s used to be truncated after 4 fixed tries;
        now we poll until the text is stable for ~1s, up to `timeout` seconds.
        """
        old_text = ''
        stable_polls = 0
        elapsed = 0.0
        while elapsed < timeout:
            time.sleep(0.25)
            elapsed += 0.25
            data = requests.post(url)
            text = json.loads(data.text)['results'][0]['text']
            if text == old_text:
                stable_polls += 1
                if stable_polls >= 4:
                    break
            else:
                stable_polls = 0
                if not wait:
                    io.output_no_newline(text[len(old_text):], new_paragraph=False)
                old_text = text
        return old_text
    
    def parse_result(self, result: str) -> str:
        """ Parse the result from the stream endpoint """
        return json.loads(result)['results'][0]['text']
    
    def set_prompt(self, request_body: dict, prompt: str, context: str = '') -> dict:
        if self.system_start_prompt:
            prompt = self.system_start_prompt + prompt
        prompt = prompt.replace('[USER_START]', self.user_start_prompt)
        prompt = prompt + self.user_end_prompt
        if self.place_context_in_memory:
            prompt = prompt.replace('<context>{context}</context>', '')
            request_body['memory'] = f'<context>{context}</context>'
        else:
            prompt = prompt.replace('<context>{context}</context>', f'<context>{context}</context>')
        if self.prompt_end:
            prompt = prompt + self.prompt_end
        request_body['prompt'] = prompt
        return request_body
    
class LlamaCppAdapter(AbstractIoAdapter):

    def stream_request(self, headers: dict, request_body: dict, io: PlayerConnection = None, wait: bool = False) -> str:
        return asyncio.run(self._do_stream_request(self.url + self.stream_endpoint, headers, request_body, io = io))

    async def _do_stream_request(self, url: str, headers: dict, request_body: dict, io: PlayerConnection) -> str:
        """ Send request to stream endpoint async to not block the main thread"""
        request_body['stream'] = True
        text = ''
        buffer = ''
        async with aiohttp.ClientSession() as session:
            session.headers.update(headers)
            async with session.post(url, data=json.dumps(request_body)) as response:
                if response.status != 200:
                    print("Error occurred:", response.status)
                    return False
                async for chunk in response.content.iter_any():
                    # buffer across chunk boundaries: a JSON line may span chunks
                    buffer += chunk.decode('utf-8')
                    lines = buffer.split('\n')
                    buffer = lines.pop()  # last element may be a partial line
                    for line in lines:
                        text = self._process_stream_line(line, io, text)
                # flush a final line that had no trailing newline
                if buffer.strip():
                    text = self._process_stream_line(buffer, io, text)
        return text

    def _process_stream_line(self, line: str, io: PlayerConnection, text: str) -> str:
        """ Handle one SSE line; returns the accumulated text."""
        if not line.strip():
            return text
        key, value = line.split(':', 1)
        key = key.strip()
        value = value.strip()
        if key == 'data':
            data = json.loads(value)
            choice = data['choices'][0]['delta']
            content = choice.get('content', None)
            if content:
                io.output_no_newline(content, new_paragraph=False)
                text += content
        return text
            
    def parse_result(self, result: str) -> str:
        """ Parse the result from the stream endpoint """
        try:
            message = json.loads(result)['choices'][0]['message']
        except:
            raise LlmResponseException("Error parsing result from backend")
        content = message.get('content')
        # Reasoning models (DeepSeek, QwQ, etc.) may return content as a list of
        # typed parts: [{"type": "thinking", ...}, {"type": "text", "text": "..."}]
        # Concatenate only the text parts; skip reasoning/thinking parts.
        if isinstance(content, list):
            return ''.join(
                part.get('text', '') for part in content
                if isinstance(part, dict) and part.get('type') == 'text'
            )
        # Some reasoning models put all output in reasoning_content and leave
        # content as null when max_tokens truncates the response.
        if content is None:
            return ''
        return content
   
    def set_prompt(self, request_body: dict, prompt: str, context: str = '') -> dict:
        # OpenAI-compatible chat API: PRE_PROMPT and the story context go in the
        # system message, the instruction in the user message. The legacy
        # [USER_START] markers are not defined in llm_config.yaml, so they are
        # stripped rather than replaced.
        if self.pre_prompt and prompt.startswith(self.pre_prompt):
            prompt = prompt[len(self.pre_prompt):]
        system_content = self.system_start_prompt + self.pre_prompt
        if context:
            system_content += f'\n<context>{context}</context>'
        request_body['messages'][0]['content'] = system_content
        prompt = prompt.replace('[USER_START]', '')
        request_body['messages'][1]['content'] = prompt
        return request_body