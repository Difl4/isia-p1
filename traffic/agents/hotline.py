"""The public's phone calls, relayed to the controller where the incident is.

Phone calls do not stop when the multi-agent system arrives. Here they reach the
controller that verifies incidents on the link, as one more source, instead of a
central dispatcher, and arrive as late as in the conventional response. A call
alone does not confirm an incident, like any other single source.

The hotline stands for the people at the scene, so it knows the real incidents.
It is part of the environment, not of the system: it decides nothing.
"""

from collections.abc import Callable

from traffic.mas.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.mas.messages import IncidentReport, encode
from traffic.sim.world import Incident

CALL_CONFIDENCE = 0.95
REPORT_TTL_S = 600


class Hotline(SimAgent):
    """Relays a phone call about each incident, ``report_after_s`` after it."""

    def __init__(
        self,
        jid: str,
        password: str,
        sim: Simulation,
        incidents: tuple[Incident, ...],
        report_after_s: int,
        verifier_for: Callable[[str], str],
    ) -> None:
        """Prepare the calls of the run.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            incidents: Incidents of the scenario.
            report_after_s: Seconds between an incident and its call.
            verifier_for: JID of the agent that verifies incidents on a link.
        """
        super().__init__(jid, password, sim)
        self.calls = sorted(
            ((incident.start_s + report_after_s, incident.link) for incident in incidents)
        )
        self.verifier_for = verifier_for

    class Relay(SteppedBehaviour):
        """Sends each call when it is due."""

        async def step(self, now: int) -> None:
            """Send the calls due by now, then sleep until the next.

            Args:
                now: Current simulated second.
            """
            calls = self.agent.calls
            while (await self.receive()) is not None:
                pass
            while calls and calls[0][0] <= now:
                _, link = calls.pop(0)
                report = IncidentReport(
                    sim_time=now,
                    ttl_s=REPORT_TTL_S,
                    link=link,
                    kind="blockage",
                    confidence=CALL_CONFIDENCE,
                )
                await self.send(encode(report, self.agent.verifier_for(link)))
            self.sleep_until(calls[0][0] if calls else 10**9)

    async def setup(self) -> None:
        """Register the behaviour that relays the calls."""
        self.add_behaviour(self.Relay())
