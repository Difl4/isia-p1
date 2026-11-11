"""Roadside sensor agent (role MEDIÇÃO): measures one link for its subscribers.

It is the participant in FIPA-Subscribe. A subscription for the sensor's link,
with a valid period, is agreed, and the sensor then sends one ``SensorReading``
every period until the subscriber cancels. Any other request is refused. A
subscription repeated in the same conversation, after a lost reply, is agreed
again without starting a second stream of readings.
"""

from dataclasses import dataclass

from traffic.agents.base import Outgoing
from traffic.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.messages import (
    NotUnderstood,
    Payload,
    ReadingSubscription,
    SensorReading,
    SubscriptionAgreed,
    SubscriptionCancel,
    SubscriptionCancelled,
    SubscriptionRefused,
    decode,
    not_understood,
)
from traffic.views import LinkSensing

READING_TTL_PERIODS = 3


@dataclass
class _Subscriber:
    to: str
    period_s: int
    next_at: int


class SensorLogic:
    """The sensor's side of FIPA-Subscribe, without SPADE.

    Attributes:
        sensing: Access to the link the sensor covers.
    """

    def __init__(self, sensing: LinkSensing) -> None:
        """Create a sensor with no subscribers.

        Args:
            sensing: Access to the link the sensor covers.
        """
        self.sensing = sensing
        self._subscribers: dict[str, _Subscriber] = {}

    @property
    def subscribers(self) -> int:
        """Number of active subscriptions."""
        return len(self._subscribers)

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
            The replies, if any.

        Raises:
            ValueError: If the message is not one the sensor understands. The
                agent answers it with ``not-understood``.
        """
        if isinstance(payload, NotUnderstood):
            # Answering it in kind could start an endless exchange of refusals.
            return []
        if isinstance(payload, ReadingSubscription):
            return [self._subscribe(payload, sender, thread, now)]
        if isinstance(payload, SubscriptionCancel):
            if thread in self._subscribers:
                del self._subscribers[thread]
                return [Outgoing(sender, SubscriptionCancelled(sim_time=now), thread)]
            return []
        raise ValueError(f"A sensor does not handle {type(payload).__name__}")

    def _subscribe(
        self, request: ReadingSubscription, sender: str, thread: str, now: int
    ) -> Outgoing:
        if set(request.links) != {self.sensing.link}:
            reason = f"this sensor covers only {self.sensing.link}"
            return Outgoing(sender, SubscriptionRefused(sim_time=now, reason=reason), thread)
        if request.period_s < 1:
            reason = "the period must be at least one second"
            return Outgoing(sender, SubscriptionRefused(sim_time=now, reason=reason), thread)
        if thread not in self._subscribers:
            self._subscribers[thread] = _Subscriber(sender, request.period_s, now)
        return Outgoing(sender, SubscriptionAgreed(sim_time=now), thread)

    def readings_due(self, now: int) -> list[Outgoing]:
        """Measure the link for every subscriber whose period has come round.

        The link is measured once per second, however many subscribers want it,
        so all of them get the same value.

        Args:
            now: Current simulated second.

        Returns:
            The readings to send.
        """
        due = [
            (thread, subscriber)
            for thread, subscriber in self._subscribers.items()
            if subscriber.next_at <= now
        ]
        if not due:
            return []
        measurement = self.sensing.measure()
        readings = []
        for thread, subscriber in due:
            subscriber.next_at = now + subscriber.period_s
            reading = SensorReading(
                sim_time=now,
                ttl_s=READING_TTL_PERIODS * subscriber.period_s,
                link=self.sensing.link,
                queue=measurement.queue,
                occupancy=measurement.occupancy,
                confidence=self.sensing.config.confidence,
            )
            readings.append(Outgoing(subscriber.to, reading, thread))
        return readings

    def next_wake(self) -> int | None:
        """Second of the next reading, or None while nobody subscribes."""
        if not self._subscribers:
            return None
        return min(subscriber.next_at for subscriber in self._subscribers.values())


class LinkSensor(SimAgent):
    """Agent that runs ``SensorLogic`` for one link.

    Attributes:
        logic: The protocol logic.
    """

    def __init__(
        self, jid: str, password: str, sim: Simulation, sensing: LinkSensing
    ) -> None:
        """Create the sensor of one link.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            sensing: Access to the link the sensor covers.
        """
        super().__init__(jid, password, sim)
        self.logic = SensorLogic(sensing)

    class Serve(SteppedBehaviour):
        """Answers subscriptions and sends the readings when they are due."""

        async def step(self, now: int) -> None:
            """Handle the mail, then send the readings due.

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
            for reading in logic.readings_due(now):
                await self.send(reading.encode())
            wake = logic.next_wake()
            self.sleep_until(wake if wake is not None else 10**9)

    async def setup(self) -> None:
        """Register the behaviour that serves the subscriptions."""
        self.add_behaviour(self.Serve())
