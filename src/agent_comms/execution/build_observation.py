from __future__ import annotations

import ctypes
import hashlib
import importlib
import json
import os
import sys
import sysconfig
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from importlib.util import module_from_spec, spec_from_file_location
from io import BufferedReader
from pathlib import Path
from typing import BinaryIO, ClassVar, Protocol, Self, cast


@dataclass(frozen=True, slots=True)
class FileIdentity:
    device: int
    inode: int

    def __post_init__(self) -> None:
        if self.device < 0 or self.inode < 0:
            raise ValueError("File identity fields must be nonnegative")

    @classmethod
    def from_stat(cls, observed: os.stat_result) -> FileIdentity:
        return cls(observed.st_dev, observed.st_ino)


@dataclass(frozen=True, slots=True)
class FileRevisionFields:
    """The immutable stat fields shared by captures and stored-file observations."""

    identity: FileIdentity
    size: int
    mtime_ns: int
    ctime_ns: int

    def __post_init__(self) -> None:
        if self.size < 0 or self.mtime_ns < 0 or self.ctime_ns < 0:
            raise ValueError("File revision fields must be nonnegative")

    @classmethod
    def from_stat(cls, observed: os.stat_result) -> Self:
        return cls(FileIdentity.from_stat(observed), observed.st_size,
                   observed.st_mtime_ns, observed.st_ctime_ns)

    @classmethod
    def from_file(cls, stream: BinaryIO) -> Self:
        return cls.from_stat(os.fstat(stream.fileno()))

    @classmethod
    def from_path(cls, path: Path) -> Self:
        return cls.from_stat(path.stat())


class NativeImageReader:
    """Open the symbol's native image through the host's stable mapping authority."""

    class NativeImage(ctypes.Structure):
        _fields_ = (
            ("filename", ctypes.c_char_p),
            ("base", ctypes.c_void_p),
            ("symbol", ctypes.c_char_p),
            ("address", ctypes.c_void_p),
        )

    @classmethod
    @contextmanager
    def native_image(cls, address: ctypes.c_void_p) -> Generator[BufferedReader]:
        # Decode the foreign host identity once, at the native-system boundary.
        if sys.platform == "linux":
            # glibc's main-image filename aliases argv[0]; setproctitle changes it.
            # Resolve the actual symbol mapping, including shared libpython.
            pointer = address.value or 0
            if pointer == 0:
                raise ValueError("A null address has no native image")
            with Path("/proc/self/maps").open() as mappings:
                for line in mappings:
                    extent, _permissions, _offset, device, inode, *_name = line.split(maxsplit=5)
                    first, stop = (int(value, 16) for value in extent.split("-"))
                    if first <= pointer < stop:
                        link = Path("/proc/self/map_files") / f"{first:x}-{stop:x}"
                        with link.resolve(strict=True).open("rb") as stream:
                            observed = os.fstat(stream.fileno())
                            major, minor = (int(value, 16) for value in device.split(":"))
                            expected = FileIdentity(os.makedev(major, minor), int(inode))
                            if FileIdentity.from_stat(observed) != expected:
                                raise ValueError("The native image file no longer matches its mapping")
                            yield stream
                        return
            raise ValueError("The kernel did not identify the native symbol image")
        lookup = ctypes.CDLL(None).dladdr
        lookup.argtypes = (ctypes.c_void_p, ctypes.POINTER(cls.NativeImage))
        lookup.restype = ctypes.c_int
        image = cls.NativeImage()
        if not lookup(address, ctypes.byref(image)) or not image.filename:
            raise ValueError("The loader did not identify the native symbol image")
        with Path(os.fsdecode(image.filename)).resolve(strict=True).open("rb") as stream:
            yield stream


@dataclass(frozen=True)
class ArtifactObservation:
    """One native file's identity and bytes from the same open handle."""

    path: Path
    revision: FileRevisionFields
    sha256: str
    revision_type: ClassVar[type[FileRevisionFields]] = FileRevisionFields

    @classmethod
    def capture(cls, path: Path) -> Self:
        path = path.resolve(strict=True)
        with path.open("rb") as stream:
            return cls.from_stream(stream)

    @classmethod
    def from_stream(cls, stream: BufferedReader) -> Self:
        path = Path(stream.name).resolve(strict=True)
        stream.seek(0)
        revision = cls.revision_type.from_file(stream)
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if revision != cls.revision_type.from_file(stream):
            raise ValueError(f"Build artifact changed while reading: {path}")
        replaced = ValueError(f"Build artifact was replaced while reading: {path}")
        try:
            current = cls.revision_type.from_path(path)
        except FileNotFoundError:
            raise replaced from None
        if current != revision:
            raise replaced
        return cls(path=path, revision=revision, sha256=digest)


@dataclass(frozen=True)
class InterpreterObservation(NativeImageReader):
    """Observed environment and native bytes, without a Core worker dependency."""

    invoked: Path
    version: str
    abi: str
    stdlib: Path
    artifacts: tuple[ArtifactObservation, ...]
    artifact_type: ClassVar[type[ArtifactObservation]] = ArtifactObservation

    def __post_init__(self) -> None:
        if not self.version or not self.abi or not self.artifacts:
            raise ValueError("Interpreter observation needs version, ABI and native artifacts")

    @classmethod
    def capture(cls) -> Self:
        abi = sysconfig.get_config_var("SOABI")
        if not isinstance(abi, str) or not abi:
            raise ValueError("The selected interpreter does not declare its native ABI")
        address = ctypes.cast(ctypes.pythonapi.Py_GetVersion, ctypes.c_void_p)
        with cls.native_image(address) as stream:
            native = cls.artifact_type.from_stream(stream)
        executable = Path(sys.executable).resolve(strict=True)
        images = {native.path: native}
        if executable not in images:
            images[executable] = cls.artifact_type.capture(executable)
        return cls(
            invoked=Path(sys.executable), version=sys.version, abi=abi,
            stdlib=Path(sysconfig.get_path("stdlib")).resolve(strict=True),
            artifacts=tuple(images[path] for path in dict.fromkeys((executable, native.path))),
        )


@dataclass(frozen=True)
class ProjectObservation:
    """Project identity reported by its own provider in the selected prefix."""

    repository: str
    revision: str
    prefix: Path

    def __post_init__(self) -> None:
        if not self.repository or not self.revision:
            raise ValueError("Project observation needs repository and revision")


class ProjectProvider(Protocol):
    """A target-installed module supplies identity through the shared constructor."""

    def observe(self, record: type[ProjectObservation]) -> ProjectObservation: ...


@dataclass(frozen=True)
class ProjectProviderFile:
    """Load an explicitly supplied provider without adding an import root."""

    path: Path
    argument: ClassVar[str] = "--provider-file"

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", self.path.resolve(strict=True))

    def load(self) -> ProjectProvider:
        spec = spec_from_file_location(f"{__name__}.{self.path.stem}", self.path)
        if spec is None or spec.loader is None:
            raise ValueError(f"No Python source loader for project provider: {self.path}")
        module = module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return cast(ProjectProvider, module)


def project_provider(arguments: list[str]) -> ProjectProvider:
    """Decode the two external provider entry forms once at the command boundary."""
    match arguments:
        case [ProjectProviderFile.argument, filename]:
            return ProjectProviderFile(Path(filename)).load()
        case [module]:
            return cast(ProjectProvider, importlib.import_module(module))
    raise ValueError(f"Expected a provider module or {ProjectProviderFile.argument} PATH")


@dataclass(frozen=True)
class ProjectBuildObservation:
    """Project-provider identity joined to the same process's interpreter capture."""

    project: ProjectObservation
    interpreter: InterpreterObservation
    interpreter_type: ClassVar[type[InterpreterObservation]] = InterpreterObservation

    @classmethod
    def capture(
        cls, provider: Callable[[type[ProjectObservation]], ProjectObservation],
    ) -> Self:
        project = provider(ProjectObservation)
        if project.prefix.resolve(strict=True) != Path(sys.prefix).resolve(strict=True):
            raise ValueError("The project provider identified a different interpreter prefix")
        return cls(project=project, interpreter=cls.interpreter_type.capture())


if __name__ == "__main__":
    observed: InterpreterObservation | ProjectBuildObservation
    if len(sys.argv) == 1:
        observed = InterpreterObservation.capture()
    else:
        observed = ProjectBuildObservation.capture(project_provider(sys.argv[1:]).observe)
    print(json.dumps(asdict(observed), default=os.fspath))
