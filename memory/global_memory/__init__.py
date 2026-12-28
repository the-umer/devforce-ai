from functools import lru_cache
from importlib import resources


@lru_cache
def guidelines() -> str:
    return resources.files("memory.global_memory").joinpath("guidelines.md").read_text(encoding="utf-8")
