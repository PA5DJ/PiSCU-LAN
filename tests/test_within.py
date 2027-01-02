"""A task that is cancelled ends, also when what it waits for comes at the same moment (Python 3.11's wait_for forgets it)."""

import asyncio
from pathlib import Path

import pytest

import piscu_lan
from piscu_lan.within import within


def test_an_answer_and_a_late_one():
    async def main():
        assert await within(asyncio.sleep(0, "it"), 1) == "it"
        with pytest.raises(TimeoutError):
            await within(asyncio.sleep(5), 0.01)

    asyncio.run(main())


def test_cancelled_while_the_answer_comes():
    async def main():
        answer = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(within(answer, 5))
        await asyncio.sleep(0)
        answer.set_result("it")
        task.cancel()
        await asyncio.wait([task])
        assert task.cancelled()

    asyncio.run(main())


def test_nothing_uses_the_one_of_python():
    for file in Path(piscu_lan.__file__).parent.rglob("*.py"):
        assert "asyncio.wait_for(" not in file.read_text("utf-8"), file
