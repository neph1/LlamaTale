
import os

def pad_text_for_avatar(text: str, npc_name: str) -> str:
    """Pad text for NPC output."""
    return npc_name + ' <:> ' + text if npc_name else text

def unpad_text(text: str) -> str:
    """Unpad text for NPC output."""
    if '<:>' not in text:
        return text
    return text.replace('<:>', ':')

def check_file_exists_in_resources(file_name) -> str:
    """Return the avatar filename (with extension) when ``<file_name>.jpg``
    exists in the web resources folder, else None. The web frontend expects
    the avatar to include the file extension, so the extension is part of
    the returned value."""
    file_path = os.path.join(os.path.dirname('../../tale/web/resources/'), file_name + '.jpg')
    if os.path.exists(file_path):
        return file_name + '.jpg'
    return None
