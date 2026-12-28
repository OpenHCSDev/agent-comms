"""Wire declarations for checkout git changes and actions.

Kept out of ``transport/tools/sidebar.py`` so clients load checkout diff declarations only
when the deferred Changes sidebar panel is opened.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from agent_comms.projects.checkout_changes_wire import (
    CheckoutAction,
    CheckoutActionResult,
    CheckoutChanges,
    DiffScope,
    WorkingTreeDiffScope,
)
from agent_comms.transport.request import ReadRequest, ToolRequest, tool_field


@dataclass(frozen=True, kw_only=True)
class CommsCheckoutChangesTool(ReadRequest[CheckoutChanges]):
    """Read live git branch status, changed files, and unified diff for a checkout."""

    label = "Checkout git changes"
    description = (
        "Read the branch, ahead/behind status, changed files, and unified diff for one "
        "checkout (either working tree vs HEAD or branch vs main)."
    )
    checkout: Annotated[str, *tool_field("Path to the checkout or worktree")]
    scope: Annotated[
        type[DiffScope],
        *tool_field("Diff scope: working_tree or branch"),
    ] = WorkingTreeDiffScope
    file_path: Annotated[
        str,
        *tool_field("Optional repository-relative file path to scope the unified diff"),
    ] = ""


@dataclass(frozen=True, kw_only=True)
class CommsCheckoutActionTool(ToolRequest[CheckoutActionResult]):
    """Run one human-initiated git action (commit, push, create PR, checkpoint) on a checkout."""

    label = "Checkout git action"
    description = (
        "Commit, push, open a pull request, or checkpoint a checkout; requires a human UI caller."
    )
    checkout: Annotated[str, *tool_field("Path to the checkout or worktree")]
    action: Annotated[CheckoutAction, *tool_field("Nominal checkout action to execute")]
