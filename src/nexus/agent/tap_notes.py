"""A tap on a button the chat showed (Create on a space's preview) is part of the conversation:
the web chat keeps it for the user to read again, and this keeps it for the model, so that the
next message is answered knowing the space was made. The tap goes in as a short exchange, as if
the user had said it and Nexus had answered."""

import asyncio
import logging
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph

log = logging.getLogger(__name__)


async def record(
    graph: CompiledStateGraph[Any, Any, Any, Any],
    config: RunnableConfig,
    lock: asyncio.Lock,
    tapped: str,
    note: str | None,
) -> None:
    """Add the tap and its answer to the user's thread. Nothing is added when the tap did
    nothing (``note`` None), or the thread is waiting on a confirmation (its next message must
    still be the answer to that). Its failures never reach the user: the model then simply
    does not know, as before."""
    if note is None:
        return
    try:
        async with lock:
            state = await graph.aget_state(config)
            if state.next or state.interrupts:
                return
            update = {"messages": [HumanMessage(f"[Tapped “{tapped}”]"), AIMessage(note)]}
            await graph.aupdate_state(config, update, as_node="kernel_reply")
    except Exception:
        log.exception("could not add the button tap to the conversation")
