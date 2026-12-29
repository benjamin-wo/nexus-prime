"""AgentService.drain waits for background work, and ends."""

import asyncio

from nexus.agent.service import AgentService


def service() -> AgentService:
    made = object.__new__(AgentService)  # drain needs nothing else of it
    made._background = set()
    return made


async def test_drain_ends_when_the_work_has_finished_but_is_still_listed() -> None:
    # A finished task leaves the set by a callback that runs a moment later. Waiting for one in
    # that moment never gave the callback its turn: an endless loop that froze the program.
    agent = service()

    async def work() -> None:
        pass

    task = asyncio.create_task(work())
    await task
    agent._background.add(task)
    task.add_done_callback(agent._background.discard)
    rounds = 0

    class Counted(set[asyncio.Task[None]]):
        def __bool__(self) -> bool:
            nonlocal rounds
            rounds += 1
            assert rounds < 10, "drain is spinning"
            return len(self) > 0

    agent._background = Counted(agent._background)
    await agent.drain()
    assert not agent._background


async def test_drain_waits_for_running_work_and_for_work_it_started() -> None:
    agent = service()
    done: list[str] = []

    def start(name: str, then: str | None = None) -> None:
        async def work() -> None:
            await asyncio.sleep(0.001)
            done.append(name)
            if then:
                start(then)

        task = asyncio.create_task(work())
        agent._background.add(task)
        task.add_done_callback(agent._background.discard)

    start("first", then="second")
    start("other")
    await agent.drain()
    assert sorted(done) == ["first", "other", "second"]
