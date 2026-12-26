from abc import ABC, abstractmethod
import os
import io
import base64
from PIL import Image

from tale import thread_utils


class ImageGeneratorBase(ABC):
    requires_server_address = True

    def __init__(self, endpoint: str, address: str = 'localhost', port: int = 7860, url: str = None) -> None:
        self.address = address
        self.port = port
        self.url = url or f"http://{self.address}:{self.port}{endpoint}"

    def convert_image(self, image_data: bytes, output_folder: str, image_name: str) -> bool:
        try:
            image = Image.open(io.BytesIO(base64.b64decode(image_data)))
            if image.mode not in ('RGB', 'L'):
                image = image.convert('RGB')
            os.makedirs(output_folder, exist_ok=True)
            path = os.path.join(output_folder, image_name + '.jpg')
            image.save(path)
        except (OSError, ValueError) as exc:
            print(f"Error saving image {image_name}: {exc}")
            return False
        return True

    @abstractmethod
    def generate_image(self, prompt: str, save_path: str, image_name: str) -> bool:
        pass

    def generate_background(self, prompt: str, save_path: str, image_name: str, on_complete: callable) -> bool:

        def lambda_task(result_event):
            if self.generate_image(prompt, save_path, image_name):
                result_event.set()
            else:
                result_event.clear()

        if on_complete and thread_utils.do_in_background(lambda_task):
            on_complete()
            return True
        return False
