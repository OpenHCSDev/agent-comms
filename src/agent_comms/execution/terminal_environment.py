"""Environment owned by Toad's terminal launch boundary."""

from collections.abc import Mapping
from types import MappingProxyType

variables: Mapping[str, str] = MappingProxyType(
    {
        "FORCE_COLOR": "1",
        "TTY_COMPATIBLE": "1",
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "TOAD": "1",
        "CLICOLOR": "1",
    }
)

default_shell: str = "sh"


def for_child(base: Mapping[str, str]) -> dict[str, str]:
    return {**base, **variables}


def login_shell(base: Mapping[str, str]) -> str:
    return base.get("SHELL") or default_shell
