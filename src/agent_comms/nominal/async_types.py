"""Shared nominal type aliases for unit-valued asyncio primitives."""

from __future__ import annotations

import asyncio

type UnitTask = asyncio.Task[None]
type UnitFuture = asyncio.Future[None]
