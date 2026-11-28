"""Cancellation-safe retirement joins and accepted async work."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable


class ChildRetirementError(BaseException):
    """The child owner's cleanup acknowledgement failed independently of cancellation."""


class ChildRetirementFailed(RuntimeError, ChildRetirementError):
    """An ordinary retirement failure; never a cancellation."""


class ChildRetirementCancelled(asyncio.CancelledError, ChildRetirementError):
    """Preserve cancellation and an independently failed retirement acknowledgement."""


async def join_retirement[Result](task: asyncio.Future[Result]) -> Result:
    """Join owned cleanup through repeated cancellation, then propagate it."""
    interrupted = None
    try:
        while not task.done():
            try:
                # wait does not cancel the original future or replace its own
                # typed cancellation with shield's synthetic CancelledError.
                await asyncio.wait((task,))
            except asyncio.CancelledError as error:
                interrupted = error
        result = task.result()
        if interrupted is not None and inspect.isawaitable(result):
            returned = asyncio.ensure_future(result)
            returned.cancel()
            try:
                await join_retirement(returned)
            except asyncio.CancelledError:
                pass
    except ChildRetirementError:
        raise  # Cancellation cannot turn an unattested physical stop into success.
    except BaseException as error:
        # A failed joined operation has still finished. Its error must
        # not consume the caller's cancellation and restart an observer loop.
        if interrupted is not None:
            raise interrupted from error
        raise
    if interrupted is not None:
        raise interrupted
    return result


class AsyncWork:
    """Accepted work finishes before its caller releases the operation's resources."""

    @classmethod
    async def run_async[Result](cls, operation: Callable[[], Result]) -> Result:
        return await join_retirement(asyncio.create_task(asyncio.to_thread(operation)))

    @classmethod
    def cancel_on_shutdown[Result](cls, pending: asyncio.Future[Result]) -> None:
        """A mutation must finish, even if its worker has not started yet."""
