"""Model backends expose check(prompt_name, state, images, direction)."""
from pathlib import Path

PROMPTS = Path(__file__).resolve().parents[3] / 'prompts'


def make_backend(options):
    name = options['name']
    if name == 'deepseek':
        from .deepseek import DeepSeek
        return DeepSeek(options)
    if name == 'laya':
        from .laya import Laya
        return Laya(options)
    raise ValueError(f'Unknown checker backend: {name}')
