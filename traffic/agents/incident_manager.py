"""City incident manager (role SUPERVISÃO_INCIDENTES): a BDI agent in AgentSpeak.

The intersection controllers detect, verify and contract the response to each
incident on their own links, and the city's units go to whichever controller
called first. That greedy rule is what made the real incident wait in the
``incident_stress`` scenario, where the only tow truck went to false alarms.
This agent looks at the whole map, decides where the units should go first,
and asks the controllers to make it so. It is the one deliberative BDI agent of
the system, and its plans are in AgentSpeak, in ``incident_manager.asl``,
interpreted by the same interpreter as SPADE-BDI on the simulated clock
(``traffic.mas.bdi``).

* **Beliefs.** The controllers tell it how each incident they confirmed stands
  (``IncidentStatus``) and which of their exits are nearly full
  (``CongestionAlert``). The emergency vehicles tell it the links still ahead
  of them (``EmergencyRoute``). Its own questions bring the rest: what the
  sensor of a doubtful incident's link measures now (FIPA-Query,
  ``ObservationRequest``). It keeps its own estimate of how reliable each
  source is, from what the units found.
* **Desires.** Minimise disruption, keep emergency access and restore normal
  flow (see the plans).
* **Intentions.** Question a doubtful incident; have the controller close an
  incident whose link flows again, either a false alarm or one cleared whose
  report was lost; send a unit to the incident worth more first (a release,
  then a call, both FIPA-Request ``InterventionRequest``); resume what was put
  on hold once an incident is over. Each intention is revised when
  new beliefs arrive, and dropped when it no longer serves.

It never sees the world, gives no order to a unit and changes no signal. A
controller does what the manager asks only if it can, and the system works the
same without the manager, which is the variant ``system`` of
``traffic.experiments.run_agents``; ``system:bdi`` adds it.

``IncidentManagerLogic`` holds the reasoning and the protocols, without SPADE,
and ``IncidentManager`` ties it to the clock.
"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from traffic.agents.base import ConversationIds, Outgoing
from traffic.mas.bdi import Atom, Mind
from traffic.mas.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.mas.messages import (
    CongestionAlert,
    EmergencyRoute,
    IncidentStatus,
    InterventionDone,
    InterventionRefused,
    InterventionRequest,
    NotUnderstood,
    ObservationRefused,
    ObservationReport,
    ObservationRequest,
    Payload,
    decode,
    not_understood,
)

PLANS = Path(__file__).with_name("incident_manager.asl")
RESOLVED = "resolved"
# Reasons a controller gives when it no longer has the incident.
GONE = ("no open incident", "no open contract")

Log = Callable[..., None]


def _no_log(kind: str, **fields) -> None:
    """Discard an event, for logic used outside a simulation."""


@dataclass(frozen=True)
class ManagerConfig:
    """How long the manager waits for an answer.

    Attributes:
        reply_timeout_s: Seconds after which a question or a request without
            an answer counts as refused.
    """

    reply_timeout_s: int = 5

    def __post_init__(self) -> None:
        """Reject a timeout that is not positive."""
        if self.reply_timeout_s < 1:
            raise ValueError("The reply timeout must be at least one second")


@dataclass
class _Pending:
    incident_id: str
    kind: str
    action: str
    reply_by: int


class IncidentManagerLogic:
    """Beliefs, reasoning and protocols of the incident manager, without SPADE."""

    def __init__(
        self,
        jid: str,
        config: ManagerConfig | None = None,
        log: Log = _no_log,
        plans: Path = PLANS,
    ) -> None:
        """Create a manager that knows of no incident yet.

        Args:
            jid: The agent's JID.
            config: How long it waits for answers.
            log: Records the steps of its reasoning and its requests.
            plans: The AgentSpeak program.
        """
        self.config = config or ManagerConfig()
        self.mind = Mind(plans, jid)
        self._ids = ConversationIds(jid)
        self._log = log
        self._controller: dict[str, str] = {}
        self._link: dict[str, str] = {}
        self._pending: dict[str, _Pending] = {}
        self._outbox: list[Outgoing] = []
        self._now = 0
        self.mind.register(".observe", 1, self._observe)
        self.mind.register(".intervene", 4, self._intervene)
        self.mind.register(".note", 4, self._note)

    # Actions of the plans

    def _observe(self, incident_id: str) -> None:
        controller = self._controller.get(incident_id)
        if controller is None:
            return
        thread = self._ids.new("query")
        request = ObservationRequest(
            sim_time=self._now,
            reply_by=self._now + self.config.reply_timeout_s,
            incident_id=incident_id,
            link=self._link[incident_id],
        )
        self._pending[thread] = _Pending(incident_id, "observe", "", request.reply_by)
        self._outbox.append(Outgoing(controller, request, thread))
        self._log("manager_request", action="observe", incident_id=incident_id)

    def _intervene(self, incident_id: str, action: str, hold_s: int, reason: str) -> None:
        controller = self._controller.get(incident_id)
        if controller is None:
            return
        thread = self._ids.new("intervene")
        request = InterventionRequest(
            sim_time=self._now,
            reply_by=self._now + self.config.reply_timeout_s,
            incident_id=incident_id,
            action=action,
            hold_s=int(hold_s),
            reason=reason,
        )
        self._pending[thread] = _Pending(incident_id, "intervene", action, request.reply_by)
        self._outbox.append(Outgoing(controller, request, thread))
        self._log(
            "manager_request", action=action, incident_id=incident_id, reason=reason
        )

    def _note(self, kind: str, what: str, incident_id, detail) -> None:
        self._log(
            "manager_reasoning", step=kind, what=what,
            incident_id=str(incident_id), detail=str(detail),
        )

    # Messages

    def handle(
        self, payload: Payload, sender: str, thread: str | None, now: int
    ) -> list[Outgoing]:
        """Turn a message into belief changes.

        The manager answers nothing directly: its plans act when it reasons.

        Args:
            payload: The decoded message.
            sender: JID of the sender.
            thread: Conversation of the message.
            now: Current simulated second.

        Returns:
            Always empty.

        Raises:
            ValueError: If the message is not one the manager understands.
        """
        mind = self.mind
        if isinstance(payload, IncidentStatus):
            self._on_status(payload, sender)
        elif isinstance(payload, CongestionAlert):
            mind.forget("hotspot", 2, payload.node)
            for link in payload.links:
                mind.add_belief("hotspot", payload.node, link)
        elif isinstance(payload, EmergencyRoute):
            mind.forget("ahead", 2, payload.vehicle)
            for link in payload.links:
                mind.add_belief("ahead", payload.vehicle, link)
        elif isinstance(
            payload,
            (ObservationReport, ObservationRefused, InterventionDone,
             InterventionRefused, NotUnderstood),
        ):
            self._on_answer(payload, thread)
        else:
            raise ValueError(f"The incident manager does not handle {type(payload).__name__}")
        return []

    def _on_status(self, status: IncidentStatus, sender: str) -> None:
        mind = self.mind
        incident_id = status.incident_id
        if status.stage == RESOLVED:
            if incident_id in self._controller:
                real = Atom("unknown") if status.real is None else bool(status.real)
                mind.add_belief("outcome", incident_id, real)
            return
        if incident_id not in self._controller:
            self._controller[incident_id] = sender
            self._link[incident_id] = status.link
            mind.set_belief("sources", incident_id, len(status.sources))
            for source in status.sources:
                mind.add_belief("source_of", incident_id, source)
            if status.persistent:
                mind.add_belief("persistent", incident_id)
            mind.add_belief("incident", incident_id, status.link, status.node)
        if status.stage == "awarded" and status.unit is not None:
            mind.set_belief("assigned", incident_id, status.unit, status.arrive_at)
        else:
            mind.forget("assigned", 3, incident_id)
        mind.set_belief("stage", incident_id, Atom(status.stage))

    def _on_answer(self, payload: Payload, thread: str | None) -> None:
        pending = self._pending.pop(thread, None)
        if pending is None:
            return
        mind = self.mind
        incident_id = pending.incident_id
        if isinstance(payload, ObservationReport):
            mind.set_belief(
                "observed", incident_id, payload.sim_time, payload.queue,
                payload.min_queue, payload.occupancy, payload.capacity,
            )
        elif isinstance(payload, InterventionDone):
            mind.add_belief("done", incident_id, Atom(pending.action))
        elif pending.kind == "intervene":
            mind.add_belief("refused", incident_id, Atom(pending.action))
            reason = getattr(payload, "reason", "")
            if reason in GONE and incident_id in self._controller:
                # The controller has no such incident any more: the status that
                # said so was lost. Believe it is over, outcome unknown.
                mind.add_belief("outcome", incident_id, Atom("unknown"))

    def step(self, now: int) -> list[Outgoing]:
        """Count unanswered requests as refused, then reason.

        Args:
            now: Current simulated second.

        Returns:
            The questions and requests the plans made.
        """
        self._now = now
        for thread, pending in list(self._pending.items()):
            if now > pending.reply_by:
                del self._pending[thread]
                if pending.kind == "intervene":
                    self.mind.add_belief("refused", pending.incident_id, Atom(pending.action))
        self.mind.run(now)
        outbox, self._outbox = self._outbox, []
        return outbox

    def next_wake(self, now: int) -> int:
        """Second at which the manager next needs to reason without new mail."""
        return now + 1


class IncidentManager(SimAgent):
    """Agent that runs ``IncidentManagerLogic``.

    Attributes:
        logic: Beliefs, reasoning and protocols.
    """

    def __init__(
        self, jid: str, password: str, sim: Simulation, config: ManagerConfig | None = None
    ) -> None:
        """Create the city's incident manager.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            config: How long it waits for answers.
        """
        super().__init__(jid, password, sim)
        self.logic = IncidentManagerLogic(jid, config, log=sim.log)

    class Deliberate(SteppedBehaviour):
        """Turns the mail into beliefs and runs one reasoning cycle per second."""

        async def step(self, now: int) -> None:
            """Handle the mail, then reason and send what the plans decided.

            Args:
                now: Current simulated second.
            """
            logic = self.agent.logic
            while (message := await self.receive()) is not None:
                try:
                    logic.handle(decode(message), str(message.sender), message.thread, now)
                except ValueError as error:
                    await self.send(not_understood(message, str(error), now))
            for item in logic.step(now):
                await self.send(item.encode())

    async def setup(self) -> None:
        """Register the behaviour that deliberates."""
        self.add_behaviour(self.Deliberate())
