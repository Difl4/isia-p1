"""Controller agent that follows a fixed plan, without talking to anyone.

It is not part of the proposed system. It runs the fixed plan through the agent
machinery, so a run with these agents must reproduce ``run_baseline`` exactly.
Any difference points to a bug in the lockstep execution, not in the plan.
"""

from traffic.mas.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.mas.views import SignalControl
from traffic.policies.fixed_plan import FixedPlan


class FixedPlanController(SimAgent):
    """Switches the signal of one intersection when its green time runs out.

    Attributes:
        signal: Access to the signal of the agent's intersection.
        plan: The plan to follow.
    """

    def __init__(
        self, jid: str, password: str, sim: Simulation, node: str, plan: FixedPlan
    ) -> None:
        """Create the controller of one intersection.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            node: The intersection it controls.
            plan: The plan to follow.
        """
        super().__init__(jid, password, sim)
        self.signal = SignalControl(sim.world, node)
        self.plan = plan

    class FollowPlan(SteppedBehaviour):
        """Checks the signal every second and switches it when due."""

        async def step(self, now: int) -> None:
            """Switch the signal if its green time has run out.

            Args:
                now: Current simulated second.
            """
            phase = self.agent.plan.next_phase(self.agent.signal.state, now)
            if phase is not None:
                self.agent.signal.request(phase)

    async def setup(self) -> None:
        """Register the behaviour that follows the plan."""
        self.add_behaviour(self.FollowPlan())
