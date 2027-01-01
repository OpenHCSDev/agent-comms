from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from python_introspect.nominal.field_codec import DisclosedRecord, DisclosureIdentity

from agent_comms.planning.orders import DeliverableProblemOrder, OwnerRequest, Todo, TodoStore
from agent_comms.planning.owner_requests import OwnerRequestId
from agent_comms.registry.thread_identity import RecordedThreadIncarnation


@dataclass(frozen=True)
class RequestWithOrders(DisclosedRecord):
    request: Annotated[OwnerRequest, DisclosureIdentity()]
    orders: tuple[Todo, ...]

    @classmethod
    def for_request(cls, store: TodoStore, request: OwnerRequestId) -> RequestWithOrders:
        return cls(*store.request_snapshot(request))

    @classmethod
    def board(cls, store: TodoStore) -> tuple[RequestWithOrders, ...]:
        return tuple(cls(request, orders) for request, orders in store.request_board())

    @property
    def pending_orders(self) -> tuple[Todo, ...]:
        """Unfinished work survives its contributor leaving; history is never the pending set."""
        return tuple(
            pending for todo in self.orders
            for pending in todo.order.items_with(DeliverableProblemOrder, todo)
        )

    @property
    def contributors(self) -> tuple[RecordedThreadIncarnation, ...]:
        """Explicit participation and current serving orders, not ownership of the request."""
        return tuple(dict.fromkeys((
            *self.request.contributors,
            *(assignment.owner_identity.require_recorded()
              for todo in self.pending_orders
              for assignment in todo.current_holder.current_assignments()),
        )))

    @property
    def next_actions(self) -> tuple[str, ...]:
        return tuple(f"{todo.id}: {todo.text} ({todo.order.line})" for todo in self.pending_orders)

    def lines(self) -> tuple[str, ...]:
        return (
            f"{self.request.id.value} {self.request.text}",
            "  Contributors: " + (", ".join(person.name for person in self.contributors) or "nobody"),
            f"  State: {self.request.state.declared_name}",
            *(f"  {todo.id} {todo.order.line}: {todo.text}" for todo in self.orders),
            *(f"  Next: {action}" for action in self.next_actions),
        )
