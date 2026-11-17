"""Simulated network that carries messages between agents in simulated time.

Every message takes at least one simulated second, so an agent never sees a
message in the second it was sent. On top of that, a scenario can add random
delay (jitter) and loss. Both are drawn from a seeded generator, in an order that
does not depend on how the event loop schedules the agents, so a run with the
same seed delivers, delays and loses exactly the same messages.

An agent can be given a generator of its own (:meth:`SimulatedNetwork.isolate`),
for the messages it sends and receives. Its messages then draw nothing from the
shared generator, so adding that agent to a run leaves the jitter and loss of
every other message as they were, and the two runs compare seed by seed.

This module does not import SPADE. It works with anything that looks like a SPADE
agent: an object with a ``jid`` and a list of ``behaviours``, each with ``match``
and a ``queue``.
"""

import heapq
import json
import random
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from spade.message import Message

EventSink = Callable[[dict], None]
OrderKey = tuple[Any, ...]

#: Schemas whose content stays out of the event log. They are nearly all the
#: messages of a run, and their content would multiply the size of the log.
UNLOGGED_CONTENT = frozenset({"SensorReading", "NeighbourState"})


@dataclass(frozen=True)
class NetworkConfig:
    """How the simulated network treats every message.

    Attributes:
        latency_s: Simulated seconds between sending and delivery. At least 1, so
            a reply always comes in a later second than the message it answers.
        jitter_s: Extra delay, drawn uniformly from 0 to this value. With jitter,
            two messages between the same agents can arrive out of order.
        loss: Probability that a message is never delivered.
    """

    latency_s: int = 1
    jitter_s: int = 0
    loss: float = 0.0

    def __post_init__(self) -> None:
        """Reject settings that have no physical meaning."""
        if self.latency_s < 1:
            raise ValueError("Latency must be at least one simulated second")
        if self.jitter_s < 0:
            raise ValueError("Jitter cannot be negative")
        if not 0 <= self.loss < 1:
            raise ValueError("Loss must be at least 0 and below 1")


class SimulatedNetwork:
    """Carries messages between the agents attached to it.

    A message sent to an agent that is not attached, because it does not exist or
    has failed, is dropped, as a real network would drop it.

    Attributes:
        config: Latency, jitter and loss applied to every message.
    """

    def __init__(
        self,
        config: NetworkConfig,
        rng: random.Random,
        sink: EventSink | None = None,
    ) -> None:
        """Create an empty network.

        Args:
            config: Latency, jitter and loss applied to every message.
            rng: Source of randomness for jitter and loss.
            sink: Receives an event for every message sent or dropped, if given.
        """
        self.config = config
        self._rng = rng
        self._sink = sink
        self._agents: dict[str, Any] = {}
        self._outbox: list[tuple[OrderKey, "Message"]] = []
        self._in_transit: list[tuple[int, int, OrderKey, "Message"]] = []
        self._isolated: dict[str, random.Random] = {}

    def attach(self, agent: Any) -> None:
        """Make an agent reachable at its JID."""
        self._agents[str(agent.jid)] = agent

    def detach(self, jid: str) -> None:
        """Make an agent unreachable, for example because it has failed."""
        self._agents.pop(str(jid), None)

    def isolate(self, jid: str, rng: random.Random) -> None:
        """Draw the jitter and loss of an agent's messages from its own generator.

        Args:
            jid: The agent, whose messages sent and received use ``rng``.
            rng: Its generator, seeded from the run's seed.
        """
        self._isolated[str(jid)] = rng

    @property
    def in_transit(self) -> int:
        """Messages accepted and not yet delivered or dropped."""
        return len(self._outbox) + len(self._in_transit)

    def post(self, message: "Message", order: OrderKey) -> None:
        """Accept a message sent during the current second.

        Args:
            message: The message, with sender and recipient set.
            order: Key that fixes where the message stands among those sent in
                the same second. It must be unique and must not depend on the
                order in which the event loop runs the agents.
        """
        self._outbox.append((order, message))

    def flush(self, now: int) -> None:
        """Decide when each message sent this second arrives, or that it is lost.

        Args:
            now: The second in which the messages were sent.
        """
        self._outbox.sort(key=lambda item: item[0])
        for order, message in self._outbox:
            rng = (
                self._isolated.get(str(message.sender))
                or self._isolated.get(str(message.to))
                or self._rng
            )
            lost = self.config.loss > 0 and rng.random() < self.config.loss
            delay_s = self.config.latency_s
            if self.config.jitter_s:
                delay_s += rng.randint(0, self.config.jitter_s)
            deliver_at = None if lost else now + delay_s
            self._emit(now, "message_sent", message, lost=lost, deliver_at=deliver_at)
            if not lost:
                heapq.heappush(self._in_transit, (now + delay_s, now, order, message))
        self._outbox.clear()

    def deliver(self, now: int) -> None:
        """Put every message due by now in the mailboxes of its recipient.

        A message goes to every behaviour of the recipient whose template matches
        it, as in SPADE. It is placed in the mailbox at once, instead of through
        ``Agent.dispatch``, which enqueues it in a task scheduled by the event loop.

        Args:
            now: Current simulated second.
        """
        while self._in_transit and self._in_transit[0][0] <= now:
            _, _, _, message = heapq.heappop(self._in_transit)
            agent = self._agents.get(str(message.to))
            if agent is None:
                self._emit(now, "message_dropped", message, reason="unreachable")
                continue
            matched = [
                behaviour for behaviour in agent.behaviours if behaviour.match(message)
            ]
            if not matched:
                self._emit(now, "message_dropped", message, reason="unmatched")
                continue
            for behaviour in matched:
                behaviour.queue.put_nowait(message)

    def _emit(self, now: int, kind: str, message: "Message", **fields) -> None:
        if self._sink is None:
            return
        schema = message.get_metadata("schema")
        if schema not in UNLOGGED_CONTENT and message.body:
            content = json.loads(message.body)
            # The message id is random, and would make two runs with the same
            # seed write different logs.
            content.pop("msg_id", None)
            fields["content"] = content
        self._sink(
            {
                "t": now,
                "type": kind,
                "sender": str(message.sender),
                "to": str(message.to),
                "performative": message.get_metadata("performative"),
                "protocol": message.get_metadata("protocol"),
                "schema": message.get_metadata("schema"),
                "thread": message.thread,
                **fields,
            }
        )
