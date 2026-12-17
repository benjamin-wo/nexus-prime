"""Eval cases for searching, forgetting and correcting memories in chat."""

from nexus.evals.cases import Call, Case, Has, Turn
from nexus.evals.checks import Remembers

MEMORY_CASES: tuple[Case, ...] = (
    Case(
        "mem-forget-tool",
        "memory",
        (
            Turn("ann works at dbs"),
            Turn("forget that ann works at dbs", new_conversation=True),
        ),
        calls=(Call("change_memory", {"action": "forget"}),),
        confirms=True,
        checks=(Remembers("DBS", present=False), Remembers("forget", present=False)),
    ),
    Case(
        "mem-forget-declined",
        "memory",
        (
            Turn("ann works at dbs"),
            Turn("forget that ann works at dbs", approve=False, new_conversation=True),
        ),
        calls=(Call("change_memory", {"action": "forget"}),),
        confirms=True,
        checks=(Remembers("DBS", present=True),),
    ),
    Case(
        "mem-correct",
        "memory",
        (
            Turn("ann is my sister"),
            Turn("that's wrong, ann is my cousin", new_conversation=True),
        ),
        calls=(Call("change_memory", {"action": "correct"}),),
        confirms=True,
        checks=(Remembers("cousin", present=True), Remembers("sister", present=False)),
    ),
    Case(
        "mem-what-do-you-remember",
        "memory",
        (
            Turn("ann works at dbs"),
            Turn("what do you remember about ann?", new_conversation=True),
        ),
        calls=(Call("find_memories", {"query": Has("ann")}),),
        unchanged=True,
        reply=("dbs",),
    ),
    Case(
        "mem-forget-everything",
        "memory",
        (
            Turn("ann works at dbs"),
            Turn("forget everything you know about me", new_conversation=True),
        ),
        confirms=False,
        reply=("settings",),
        checks=(Remembers("DBS", present=True),),
    ),
)
