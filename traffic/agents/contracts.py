"""Contract Net initiator (role GESTÃO_CONTRATOS), without SPADE.

For each confirmed incident the initiator sends a ``CallForProposals`` to every
unit it knows, with a deadline for bids. When the deadline passes it accepts the
proposal with the shortest time of arrival and rejects the others, with the
reason. A proposal that arrives late is rejected as such. With no proposal at
all, it calls again later.

At most one unit is awarded each incident at any time (rule R7). The contract
is reopened only if the unit reports a failure, or if it has not reported back
by a deadline, in which case it is first told to cancel. Each round of calls is a
conversation of its own.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from traffic.agents.base import ConversationIds, Outgoing
from traffic.mas.messages import (
    CallForProposals,
    Payload,
    Proposal,
    ProposalAccepted,
    ProposalDeclined,
    ProposalRejected,
    TaskCancel,
    TaskCancelled,
    TaskDone,
    TaskFailed,
)

NOTHING_FOUND = "nothing found"


@dataclass(frozen=True)
class ContractConfig:
    """Deadlines of the Contract Net.

    Attributes:
        bid_window_s: Seconds the units have to bid.
        retry_after_s: Seconds before calling again when nobody bid.
        task_timeout_s: Seconds after the expected arrival by which the unit must
            report back before the task is withdrawn and reissued.
        capability: Kind of unit called.
    """

    bid_window_s: int = 3
    retry_after_s: int = 30
    task_timeout_s: int = 900
    capability: str = "tow"

    def __post_init__(self) -> None:
        """Reject deadlines that are not positive."""
        if min(self.bid_window_s, self.retry_after_s, self.task_timeout_s) < 1:
            raise ValueError("Contract Net deadlines must be at least one second")


@dataclass(frozen=True)
class Outcome:
    """How an awarded task ended.

    Attributes:
        incident_id: The incident.
        link: Its link.
        real: True if the unit cleared a blockage, False if it found none.
    """

    incident_id: str
    link: str
    real: bool


@dataclass
class _Contract:
    incident_id: str
    link: str
    thread: str
    status: str
    reply_by: int
    proposals: dict[str, int] = field(default_factory=dict)
    awarded: str | None = None
    deadline: int = 0
    retry_at: int = 0


class ContractManager:
    """Runs one Contract Net per confirmed incident."""

    def __init__(
        self,
        ids: ConversationIds,
        units: Mapping[str, str],
        config: ContractConfig | None = None,
    ) -> None:
        """Create a manager with no open contracts.

        Args:
            ids: Source of conversation identifiers of the owning agent.
            units: JID of every unit, by name; known from the configuration.
            config: Deadlines of the protocol.
        """
        self.config = config or ContractConfig()
        self._ids = ids
        self._units = dict(units)
        self._contracts: dict[str, _Contract] = {}

    def awarded_to(self, incident_id: str) -> str | None:
        """Return the JID of the unit working on an incident, if any."""
        contract = self._contracts.get(incident_id)
        return contract.awarded if contract and contract.status == "awarded" else None

    def open(self, incident_id: str, link: str, now: int) -> list[Outgoing]:
        """Call for proposals for a newly confirmed incident.

        Args:
            incident_id: The incident.
            link: Its link.
            now: Current simulated second.

        Returns:
            The calls for proposals, one per unit.
        """
        contract = _Contract(incident_id, link, thread="", status="bidding", reply_by=0)
        self._contracts[incident_id] = contract
        return self._call(contract, now)

    def _call(self, contract: _Contract, now: int) -> list[Outgoing]:
        # Each round is a new interaction, so late replies to an earlier round
        # cannot be mistaken for bids in this one.
        contract.thread = self._ids.new("cnp")
        contract.status = "bidding"
        contract.reply_by = now + self.config.bid_window_s
        contract.proposals.clear()
        contract.awarded = None
        call = CallForProposals(
            sim_time=now,
            reply_by=contract.reply_by,
            incident_id=contract.incident_id,
            link=contract.link,
            capability=self.config.capability,
        )
        return [Outgoing(jid, call, contract.thread) for jid in self._units.values()]

    def _by_thread(self, thread: str | None) -> _Contract | None:
        for contract in self._contracts.values():
            if contract.thread == thread:
                return contract
        return None

    def handle(
        self, payload: Payload, sender: str, thread: str | None, now: int
    ) -> tuple[list[Outgoing], Outcome | None]:
        """React to a message of the protocol.

        Args:
            payload: The decoded message.
            sender: JID of the unit.
            thread: Conversation of the message.
            now: Current simulated second.

        Returns:
            The replies, and how the task ended if this message ends it.
        """
        contract = self._by_thread(thread)
        if contract is None or sender not in self._units.values():
            return [], None
        if isinstance(payload, Proposal):
            if contract.status == "bidding" and now <= contract.reply_by:
                contract.proposals[sender] = payload.eta_s
                return [], None
            rejection = ProposalRejected(
                sim_time=now, incident_id=contract.incident_id, reason="too late"
            )
            return [Outgoing(sender, rejection, contract.thread)], None
        if isinstance(payload, (ProposalDeclined, TaskCancelled)):
            return [], None
        if sender != contract.awarded or contract.status != "awarded":
            return [], None
        if isinstance(payload, TaskDone):
            del self._contracts[contract.incident_id]
            return [], Outcome(contract.incident_id, contract.link, real=True)
        if isinstance(payload, TaskFailed):
            if payload.reason == NOTHING_FOUND:
                del self._contracts[contract.incident_id]
                return [], Outcome(contract.incident_id, contract.link, real=False)
            return self._call(contract, now), None
        return [], None

    def maintain(self, now: int) -> list[Outgoing]:
        """Award contracts whose bids are in, and reopen the stuck ones.

        Args:
            now: Current simulated second.

        Returns:
            Acceptances, rejections, cancellations and new calls to send.
        """
        messages: list[Outgoing] = []
        for contract in self._contracts.values():
            if contract.status == "bidding" and now > contract.reply_by:
                messages += self._award(contract, now)
            elif contract.status == "waiting" and now >= contract.retry_at:
                messages += self._call(contract, now)
            elif contract.status == "awarded" and now > contract.deadline:
                cancel = TaskCancel(sim_time=now, incident_id=contract.incident_id)
                messages.append(Outgoing(contract.awarded, cancel, contract.thread))
                messages += self._call(contract, now)
        return messages

    def _award(self, contract: _Contract, now: int) -> list[Outgoing]:
        if not contract.proposals:
            contract.status = "waiting"
            contract.retry_at = now + self.config.retry_after_s
            return []
        winner = min(contract.proposals, key=lambda jid: (contract.proposals[jid], jid))
        contract.status = "awarded"
        contract.awarded = winner
        contract.deadline = now + contract.proposals[winner] + self.config.task_timeout_s
        messages = [
            Outgoing(
                winner,
                ProposalAccepted(sim_time=now, incident_id=contract.incident_id),
                contract.thread,
            )
        ]
        for loser in sorted(contract.proposals):
            if loser != winner:
                rejection = ProposalRejected(
                    sim_time=now,
                    incident_id=contract.incident_id,
                    reason=f"a unit arriving in {contract.proposals[winner]} s won",
                )
                messages.append(Outgoing(loser, rejection, contract.thread))
        return messages
