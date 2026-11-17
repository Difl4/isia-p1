"""Response unit agent (role RESPOSTA_INCIDENTE), such as a tow truck.

It is the participant in the Contract Net. A free unit bids for a call it can
serve, with its time of arrival as the price, and declines otherwise. Because an
accepted bid commits it, a unit bids for one call at a time.

Once awarded, it travels to the incident, as ``traffic.policies.incidents`` models the
trip, and only there learns whether there is a blockage and how much work it
needs. It reports ``TaskDone`` once the link is clear, or a ``TaskFailed`` with
reason ``nothing found`` if the alarm was false. It then stays where the
incident was, which is where its next trip starts.

A unit told to cancel on its way stops at the last intersection it passed, and
its next trip starts there.
"""

from dataclasses import dataclass

from traffic.agents.base import Outgoing
from traffic.agents.contracts import NOTHING_FOUND
from traffic.mas.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.mas.messages import (
    CallForProposals,
    NotUnderstood,
    Payload,
    Proposal,
    ProposalAccepted,
    ProposalDeclined,
    ProposalRejected,
    TaskCancel,
    TaskCancelled,
    TaskDone,
    TaskFailed,
    decode,
    not_understood,
)
from traffic.mas.views import OnSiteAccess
from traffic.policies.incidents import UnitConfig, travel_time_s
from traffic.sim.network import RoadNetwork

# Seconds after the bidding deadline that a bid stays binding. An award lost on
# the way would otherwise keep the unit waiting for ever.
BID_VALID_AFTER_DEADLINE_S = 10


@dataclass(frozen=True)
class _Bid:
    incident_id: str
    link: str
    thread: str
    eta_s: int
    expires_at: int


@dataclass
class _Task:
    incident_id: str
    link: str
    thread: str
    manager: str
    arrive_at: int
    origin: str
    depart_at: int
    done_at: int | None = None


class UnitLogic:
    """The unit's side of the Contract Net, and its work, without SPADE.

    Attributes:
        config: Name, depot and capability of the unit.
        position: Node where the unit is, or will start its next trip from.
    """

    def __init__(
        self, config: UnitConfig, network: RoadNetwork, on_site: OnSiteAccess
    ) -> None:
        """Create a free unit at its depot.

        Args:
            config: Name, depot and capability of the unit.
            network: Topology of the roads, to estimate travel times.
            on_site: What the unit can do once at an incident.
        """
        self.config = config
        self.position = config.depot
        self._network = network
        self._on_site = on_site
        self._bid: _Bid | None = None
        self.task: _Task | None = None

    @property
    def busy(self) -> bool:
        """Whether the unit has a task or an outstanding bid."""
        return self.task is not None or self._bid is not None

    def handle(
        self, payload: Payload, sender: str, thread: str | None, now: int
    ) -> list[Outgoing]:
        """React to one message.

        Args:
            payload: The decoded message.
            sender: JID of the sender.
            thread: Conversation of the message.
            now: Current simulated second.

        Returns:
            The replies.

        Raises:
            ValueError: If the message is not one the unit understands.
        """
        if isinstance(payload, NotUnderstood):
            return []
        if isinstance(payload, CallForProposals):
            return [self._answer_call(payload, sender, thread, now)]
        if isinstance(payload, ProposalAccepted):
            return self._accepted(payload, sender, thread, now)
        if isinstance(payload, ProposalRejected):
            if self._bid is not None and self._bid.thread == thread:
                self._bid = None
            return []
        if isinstance(payload, TaskCancel):
            if self.task is not None and self.task.thread == thread:
                if self.task.done_at is None:
                    self.position = self._reached(self.task, now)
                self.task = None
                cancelled = TaskCancelled(sim_time=now, incident_id=payload.incident_id)
                return [Outgoing(sender, cancelled, thread)]
            return []
        raise ValueError(f"A unit does not handle {type(payload).__name__}")

    def _answer_call(
        self, call: CallForProposals, sender: str, thread: str, now: int
    ) -> Outgoing:
        if call.capability != self.config.capability:
            reason = f"this unit is a {self.config.capability}"
        elif self.busy:
            reason = "busy"
        else:
            eta_s = travel_time_s(self._network, self.position, call.link)
            self._bid = _Bid(
                call.incident_id,
                call.link,
                thread,
                eta_s,
                expires_at=call.reply_by + BID_VALID_AFTER_DEADLINE_S,
            )
            proposal = Proposal(sim_time=now, incident_id=call.incident_id, eta_s=eta_s)
            return Outgoing(sender, proposal, thread)
        declined = ProposalDeclined(sim_time=now, incident_id=call.incident_id, reason=reason)
        return Outgoing(sender, declined, thread)

    def _accepted(
        self, award: ProposalAccepted, sender: str, thread: str, now: int
    ) -> list[Outgoing]:
        bid = self._bid
        if bid is None or bid.thread != thread:
            failed = TaskFailed(sim_time=now, incident_id=award.incident_id, reason="no such bid")
            return [Outgoing(sender, failed, thread)]
        self._bid = None
        self.task = _Task(
            bid.incident_id, bid.link, thread, sender, arrive_at=now + bid.eta_s,
            origin=self.position, depart_at=now,
        )
        return []

    def _reached(self, task: _Task, now: int) -> str:
        """Last intersection passed on the way to a task, at second ``now``.

        The unit drives along a shortest route at free-flow speed, choosing the
        first link in name order where there is a choice, so the answer is the
        same in every run.
        """
        network = self._network
        target = network.links[task.link].source
        node = task.origin
        elapsed = now - task.depart_at
        while node != target:
            options = sorted(
                (link for link in network.out_links[node]
                 if not network.is_terminal(link.target)
                 and network.travel_s(link.target, target) + link.free_flow_s
                 == network.travel_s(node, target)),
                key=lambda link: link.id,
            )
            step = options[0]
            if elapsed < step.free_flow_s:
                break
            elapsed -= step.free_flow_s
            node = step.target
        return node

    def work(self, now: int) -> list[Outgoing]:
        """Travel, work and report, as time passes.

        Args:
            now: Current simulated second.

        Returns:
            The report to send when the task ends, if it ends now.
        """
        if self._bid is not None and now > self._bid.expires_at:
            self._bid = None
        task = self.task
        if task is None or now < task.arrive_at:
            return []
        if task.done_at is None:
            needed = self._on_site.work_needed_s(task.link)
            if needed is None:
                return self._finish(TaskFailed(
                    sim_time=now, incident_id=task.incident_id, reason=NOTHING_FOUND
                ))
            task.done_at = now + needed
        if now < task.done_at:
            return []
        self._on_site.clear(task.link)
        return self._finish(TaskDone(sim_time=now, incident_id=task.incident_id))

    def _finish(self, report: Payload) -> list[Outgoing]:
        task = self.task
        self.task = None
        self.position = self._network.links[task.link].target
        return [Outgoing(task.manager, report, task.thread)]

    def next_wake(self, now: int) -> int:
        """Second at which the unit next has something to do on its own."""
        if self._bid is not None:
            return now + 1
        if self.task is None:
            return 10**9
        if self.task.done_at is not None:
            return self.task.done_at
        return max(self.task.arrive_at, now + 1)


class ResponseUnit(SimAgent):
    """Agent that runs ``UnitLogic``.

    Attributes:
        logic: The protocol logic and the work.
    """

    def __init__(
        self, jid: str, password: str, sim: Simulation, config: UnitConfig
    ) -> None:
        """Create a free unit at its depot.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            config: Name, depot and capability of the unit.
        """
        super().__init__(jid, password, sim)
        self.logic = UnitLogic(config, sim.world.network, OnSiteAccess(sim.world))

    class Respond(SteppedBehaviour):
        """Answers the calls and carries out the task."""

        async def step(self, now: int) -> None:
            """Handle the mail, then work.

            Args:
                now: Current simulated second.
            """
            logic = self.agent.logic
            while (message := await self.receive()) is not None:
                try:
                    replies = logic.handle(
                        decode(message), str(message.sender), message.thread, now
                    )
                except ValueError as error:
                    await self.send(not_understood(message, str(error), now))
                    continue
                for reply in replies:
                    await self.send(reply.encode())
            for report in logic.work(now):
                self.agent.sim.log(
                    "unit_reported",
                    unit=logic.config.name,
                    schema=type(report.payload).__name__,
                )
                await self.send(report.encode())
            self.sleep_until(logic.next_wake(now))

    async def setup(self) -> None:
        """Register the behaviour that responds to calls."""
        self.add_behaviour(self.Respond())
