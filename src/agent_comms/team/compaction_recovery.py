"""Private work recovery from the thread's declared editing roots, never its launch cwd."""

from __future__ import annotations

from python_introspect.nominal.field_codec import FieldCodec

from agent_comms.comms import Comms
from agent_comms.coordination.work import CoordinationWork
from agent_comms.projects.checkout_allocations import CheckoutAllocation, StorageRule
from agent_comms.projects.repo import Repo
from agent_comms.registry.threads import Thread
from agent_comms.team.package import TeamPackage


class ThreadCompactionRecovery:
    """The bound thread supplies its identity; Core owns checkout selection and allocation."""

    comms: Comms
    thread: Thread

    async def private_recovery(self) -> str:
        return await CoordinationWork.run_worker(self.recovery_text)

    def recovery_text(self) -> str:
        with Comms.client(self.comms.route) as comms:
            snapshot = comms.registry.snapshot()
            thread = snapshot.born(self.thread.incarnation.require_recorded().lookup)
            rule = StorageRule.load(comms.root)
            selected = rule.roots_of(thread).selected_checkouts
            roots = {choice.path for choice in selected}
            for repository in snapshot.team_project.unique_repositories():
                roots.update(CheckoutAllocation.editable_roots(
                    rule, thread, comms.goals.todos, repository.github))
            work = comms.goals.wake_context(thread)
            sections = [
                "Private worktree recovery at compaction start:",
                TeamPackage.recovery_cue(),
                "Current task and goal:\n" + FieldCodec.compact(FieldCodec.encode(work), ensure_ascii=True),
            ]
            for path in sorted(roots):
                if path.is_dir():
                    status = Repo.git(path, "status", "--porcelain=v1").rstrip() or "clean"
                    sections.append(f"Git working tree ({path}):\n{status}")
                else:
                    sections.append(f"Editing checkout not materialized: {path}; Git state unavailable.")
            if not roots:
                sections.append("No selected or goal/order editing checkout is declared for this thread.")
            sections.append(
                "Voice for this summary and its continuation:\n"
                + TeamPackage.voice().read_text(encoding="utf-8")
            )
            return "\n\n".join(sections)
