"""The roles a configuration field plays: which catalog lists its values and which writer sets
them. A stored field, a request field and a model option name their role by inheriting it or
by `Catalog(role)`, so each finds the others through the role class."""

from typing import ClassVar


class SettingRole:
    """A role, by its category: ACP's name for a session option filling it."""

    category: ClassVar[str]


class ModelSetting(SettingRole):
    category: ClassVar[str] = "model"


class ThinkingSetting(SettingRole):
    category: ClassVar[str] = "thought_level"


class ServiceTierSetting(SettingRole):
    category: ClassVar[str] = "model_config"


class ContextEditSetting(SettingRole):
    category: ClassVar[str] = "context_edit_policy"
