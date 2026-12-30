"""Prepared prompt locations and the exact source reads their manifests retain."""
from __future__ import annotations

import json
from abc import abstractmethod
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path, PurePosixPath

from metaclass_registry.declared_family import DeclaredFamily

from python_introspect.nominal.field_codec import FieldCodec
from python_introspect.nominal.text_digest import TextDigest


class DealtSource(DeclaredFamily, affix="DealtSource"):
    """One dealt file, identified by package location (surviving runtime installs) or local path."""

    @property
    @abstractmethod
    def path(self) -> Path:
        """Where this file currently lives on disk."""

    @property
    @abstractmethod
    def label(self) -> str:
        """Human-readable heading used when injecting or rendering this source."""

    @abstractmethod
    def installed(self) -> bool:
        """Whether this source currently exists on disk."""

    def digest(self) -> str:
        return TextDigest.hex_of(self.path.read_bytes())

    @classmethod
    def of(cls, path: Path) -> DealtSource:
        """Resolve ``path`` as a packaged source if inside an installed package, else a local file."""
        source = cls.find(path)
        if source is None:
            raise ValueError(f"{path} names neither an installed package file nor an existing file")
        return source

    @classmethod
    def find(cls, path: Path) -> DealtSource | None:
        """Return the current packaged or local source for ``path``, or ``None`` if absent."""
        packaged = PackagedDealtSource.find_packaged(path)
        if packaged is not None:
            return packaged
        resolved = path.expanduser().resolve()
        if resolved.is_file():
            return LocalDealtSource(resolved)
        return None


@dataclass(frozen=True)
class PackagedDealtSource(DealtSource):
    """A dealt file inside an installed Python package; survives runtime directory moves."""

    package: str
    relative: str

    @classmethod
    def find_packaged(cls, path: Path) -> PackagedDealtSource | None:
        for index in range(len(path.parts) - 2, -1, -1):
            name = path.parts[index]
            source = cls(name, PurePosixPath(*path.parts[index + 1:]).as_posix())
            if name.isidentifier() and source.installed():
                return source
        return None

    def installed(self) -> bool:
        spec = find_spec(self.package)
        return (
            bool(spec and spec.origin is not None and spec.submodule_search_locations)
            and self.path.is_file()
        )

    @property
    def path(self) -> Path:
        spec = find_spec(self.package)
        assert spec is not None and spec.submodule_search_locations is not None
        return Path(spec.submodule_search_locations[0]) / self.relative

    @property
    def label(self) -> str:
        return f"{self.package}/{self.relative}"


@dataclass(frozen=True)
class LocalDealtSource(DealtSource):
    """A user-configured local rule or document file on disk."""

    file: Path

    def installed(self) -> bool:
        return self.file.is_file()

    @property
    def path(self) -> Path:
        return self.file

    @property
    def label(self) -> str:
        return str(self.file)


@dataclass(frozen=True)
class DealtRead:
    """One dealt file read in full: the source and the content that was read. It still counts
    under any runtime holding that content, and stops counting the moment the file changes."""

    source: DealtSource
    digest: str

    def current(self) -> bool:
        return self.source.installed() and self.digest == self.source.digest()

    def line(self) -> str:
        """One line of a deal's read log."""
        return json.dumps(FieldCodec.encode(self)) + "\n"


@dataclass(frozen=True)
class PromptReads:
    """The dealt files a system prompt carries, each as a read of the exact content it carries.
    A file changed after the prompt was prepared no longer matches, so it is read like any
    other; nothing is waived for content the session never saw."""

    reads: tuple[DealtRead, ...]


@dataclass(frozen=True)
class PreparedPrompt:
    """One prepared prompt and its adjacent read manifest."""

    prompt: Path

    @property
    def manifest(self) -> Path:
        prompt = self.prompt.resolve()
        return prompt.with_name(prompt.name + ".reads.json")
