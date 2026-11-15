"""Small lockstep runs with real SPADE agents, used by ``test_lockstep.py``.

Each case runs in its own process, because ``spade.run`` can only be called once
per process. Run one with ``python tests/lockstep_cases.py <case>``. The last
line of the output is ``RESULT`` followed by what the case observed, as JSON.
"""

import asyncio
import json
import sys

from spade.behaviour import CyclicBehaviour

from traffic.mas.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.mas.messages import NeighbourState, decode, encode
from traffic.mas.netsim import NetworkConfig
from traffic.mas.runtime import run_checked
from traffic.sim.network import GridConfig, RoadNetwork
from traffic.sim.world import World

A = "case_a@localhost"
B = "case_b@localhost"


def new_simulation(**network) -> tuple[Simulation, list[dict]]:
    events: list[dict] = []
    world = World(RoadNetwork(GridConfig(rows=1, cols=1)), [])
    sim = Simulation(
        world, seed=1, network=NetworkConfig(**network), sink=events.append,
        step_timeout_s=2,
    )
    return sim, events


def state(now: int, label: str) -> NeighbourState:
    return NeighbourState(sim_time=now, node=label, phase="NS", mode="x", queues={})


class Recorder(SimAgent):
    """Records when its behaviour runs and what it receives, and can send."""

    def __init__(self, jid, sim, plan=None, reply_to=None, sleep=False):
        super().__init__(jid, "case", sim)
        self.plan = plan or {}
        self.reply_to = reply_to
        self.sleep = sleep
        self.steps: list[int] = []
        self.received: list[tuple[int, str]] = []

    class Act(SteppedBehaviour):
        async def step(self, now):
            agent = self.agent
            agent.steps.append(now)
            while (msg := await self.receive()) is not None:
                label = decode(msg).node
                agent.received.append((now, label))
                if agent.reply_to:
                    await self.send(encode(state(now, f"re:{label}"), agent.reply_to))
            for to in agent.plan.get(now, []):
                await self.send(encode(state(now, f"t{now}"), to))
            if agent.sleep:
                self.sleep_until(10**6)

    async def setup(self):
        self.add_behaviour(self.Act())


async def run_agents(sim, agents, until_s):
    for agent in agents:
        await agent.start()
    try:
        await sim.run(until_s)
    finally:
        for agent in agents:
            await agent.stop()


async def timing():
    """A sends at 0 with latency 2; B replies on arrival; A gets the reply at 4."""
    sim, _ = new_simulation(latency_s=2)
    a = Recorder(A, sim, plan={0: [B]})
    b = Recorder(B, sim, reply_to=A)
    await run_agents(sim, [a, b], 6)
    return {"a": a.received, "b": b.received}


async def wake_on_message():
    """B sleeps after its first step and wakes only when A's message arrives."""
    sim, _ = new_simulation()
    a = Recorder(A, sim, plan={3: [B]})
    b = Recorder(B, sim, sleep=True)
    await run_agents(sim, [a, b], 8)
    return {"b_steps": b.steps, "b_received": b.received}


async def disabled_agent():
    """B fails at second 2: it stops running and messages to it are lost."""
    sim, events = new_simulation()
    a = Recorder(A, sim, plan={1: [B], 3: [B]})
    b = Recorder(B, sim)
    agents = [a, b]
    for agent in agents:
        await agent.start()
    await sim.run(2)
    sim.disable(b)
    await b.stop()
    await sim.run(6)
    await a.stop()
    dropped = [e["reason"] for e in events if e["type"] == "message_dropped"]
    return {"b_steps": b.steps, "b_received": b.received, "dropped": dropped}


async def failing_step():
    """An exception in a step stops the run."""

    class Broken(SimAgent):
        class Fail(SteppedBehaviour):
            async def step(self, now):
                if now == 3:
                    raise ValueError("broken step at 3")

        async def setup(self):
            self.add_behaviour(self.Fail())

    sim, _ = new_simulation()
    await run_agents(sim, [Broken(A, "case", sim)], 10)
    return {}


async def hanging_step():
    """A step that never finishes makes the run fail with a timeout."""

    class Stuck(SimAgent):
        class Hang(SteppedBehaviour):
            async def step(self, now):
                if now == 1:
                    await asyncio.sleep(3600)

        async def setup(self):
            self.add_behaviour(self.Hang())

    sim, _ = new_simulation()
    await run_agents(sim, [Stuck(A, "case", sim)], 10)
    return {}


async def plain_behaviour():
    """A plain SPADE behaviour is refused, because it would escape the clock."""

    class Plain(CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(1)

    sim, _ = new_simulation()
    agent = SimAgent(A, "case", sim)
    try:
        agent.add_behaviour(Plain())
    except TypeError as error:
        return {"refused": str(error)}
    return {"refused": None}


CASES = {
    "timing": timing,
    "wake_on_message": wake_on_message,
    "disabled_agent": disabled_agent,
    "failing_step": failing_step,
    "hanging_step": hanging_step,
    "plain_behaviour": plain_behaviour,
}


if __name__ == "__main__":
    case = CASES[sys.argv[1]]

    async def main():
        result = await case()
        print("RESULT " + json.dumps(result))

    run_checked(main, timeout=60)
