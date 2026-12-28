"""Check native pins with the checkout's input schema.

Run this file with the target interpreter and the checkout's source import root.
The outgoing installer owns launching it, not interpreting the selected schema.
"""
from argparse import ArgumentParser
from pathlib import Path

from agent_comms.installer.native_build_inputs import NativeBuildInputs


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("manifest", type=Path)
    arguments = parser.parse_args()
    NativeBuildInputs(arguments.checkout).require_pinned(arguments.manifest)


if __name__ == "__main__":
    main()
