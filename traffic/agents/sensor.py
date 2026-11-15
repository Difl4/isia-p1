"""Roadside sensor agent (role MEDIÇÃO): measures one link for its subscribers.

It is the participant in FIPA-Subscribe. A subscription for the sensor's link,
with a valid period, is agreed, and the sensor then sends one ``SensorReading``
every period until the subscriber cancels. Any other request is refused. A
subscription repeated in the same conversation, after a lost reply, is agreed
again without starting a second stream of readings. A subscription from the
same subscriber in a new conversation replaces the old one: the subscriber has
restarted, as a controller does after a failure, and the old stream would only
send readings nobody reads.

A sensor given a verifier also watches its link every second for a stall:
vehicles queued and none leaving for ``stall_s`` seconds. It then sends one
``IncidentReport`` to the verifier, and repeats it every ``repeat_s`` while the
stall lasts, so that the report is still valid when other sources come in. A
stall is weak evidence, because a full link downstream stops traffic
just as a blockage does, so the report carries a modest confidence. A faulty
sensor also sends false suspicions at random times.
"""

import random
from dataclasses import dataclass

from traffic.agents.base import Outgoing
from traffic.mas.lockstep import SimAgent, Simulation, SteppedBehaviour
from traffic.mas.messages import (
    IncidentReport,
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
from traffic.mas.views import LinkSensing, Measurement

READING_TTL_PERIODS = 3
STALL_CONFIDENCE = 0.6
REPORT_TTL_S = 120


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

    def __init__(
        self,
        sensing: LinkSensing,
        verifier: str | None = None,
        rng: random.Random | None = None,
    ) -> None:
        """Create a sensor with no subscribers.

        Args:
            sensing: Access to the link the sensor covers.
            verifier: JID of the agent that verifies incidents on the link, or
                None for a sensor that only reports readings.
            rng: Source of the sensor's own randomness, for false alarms.
        """
        self.sensing = sensing
        self.verifier = verifier
        self._rng = rng or random.Random(0)
        self._subscribers: dict[str, _Subscriber] = {}
        self._measured: tuple[int, Measurement] | None = None
        self._last_departures = 0
        self._moving_at = 0
        self._reported_at: int | None = None
        faulty = [f for f in sensing.config.faulty if f.link == sensing.link]
        self._false_every_s = faulty[0].false_report_every_s if faulty else None
        self._next_false_at = self._draw_false_alarm(0)

    def _draw_false_alarm(self, now: int) -> int | None:
        if self._false_every_s is None:
            return None
        return now + max(1, round(self._rng.expovariate(1 / self._false_every_s)))

    def _measure(self, now: int) -> Measurement:
        """Measure the link at most once per second, so all uses agree."""
        if self._measured is None or self._measured[0] != now:
            self._measured = (now, self.sensing.measure())
        return self._measured[1]

    def observe(self, now: int) -> list[Outgoing]:
        """Watch the link for a stall, and raise a false alarm if faulty.

        Call it every second while the sensor has a verifier.

        Args:
            now: Current simulated second.

        Returns:
            The incident reports to send, if any.
        """
        if self.verifier is None:
            return []
        measurement = self._measure(now)
        if (
            measurement.departures != self._last_departures
            or measurement.queue < self.sensing.config.min_queue
        ):
            # Traffic moves, or there is too little of it to tell: no stall.
            self._last_departures = measurement.departures
            self._moving_at = now
            self._reported_at = None
        reports = []
        config = self.sensing.config
        stalled = now - self._moving_at >= config.stall_s
        due = self._reported_at is None or now - self._reported_at >= config.repeat_s
        if stalled and due:
            self._reported_at = now
            reports.append(self._report(now, STALL_CONFIDENCE))
        if self._next_false_at is not None and now >= self._next_false_at:
            self._next_false_at = self._draw_false_alarm(now)
            reports.append(self._report(now, STALL_CONFIDENCE))
        return reports

    def _report(self, now: int, confidence: float) -> Outgoing:
        report = IncidentReport(
            sim_time=now,
            ttl_s=REPORT_TTL_S,
            link=self.sensing.link,
            kind="blockage",
            confidence=confidence,
        )
        return Outgoing(self.verifier, report)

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
            for old_thread, subscriber in list(self._subscribers.items()):
                if subscriber.to == sender:
                    del self._subscribers[old_thread]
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
        measurement = self._measure(now)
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

    def next_wake(self, now: int) -> int | None:
        """Second at which the sensor next has something to do.

        Args:
            now: Current simulated second.

        Returns:
            The next second for a sensor that watches its link, the next
            reading otherwise, or None while nobody subscribes.
        """
        if self.verifier is not None:
            return now + 1
        if not self._subscribers:
            return None
        return min(subscriber.next_at for subscriber in self._subscribers.values())


class LinkSensor(SimAgent):
    """Agent that runs ``SensorLogic`` for one link.

    Attributes:
        logic: The protocol logic.
    """

    def __init__(
        self,
        jid: str,
        password: str,
        sim: Simulation,
        sensing: LinkSensing,
        verifier: str | None = None,
    ) -> None:
        """Create the sensor of one link.

        Args:
            jid: The agent's JID.
            password: Password for the XMPP server.
            sim: The simulation the agent lives in.
            sensing: Access to the link the sensor covers.
            verifier: JID of the agent that verifies incidents on the link, or
                None for a sensor that only reports readings.
        """
        super().__init__(jid, password, sim)
        self.logic = SensorLogic(sensing, verifier, sim.rng_for(f"{jid}/faults"))

    class Serve(SteppedBehaviour):
        """Answers subscriptions, sends the readings and reports stalls."""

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
            for item in logic.observe(now) + logic.readings_due(now):
                await self.send(item.encode())
            wake = logic.next_wake(now)
            self.sleep_until(wake if wake is not None else 10**9)

    async def setup(self) -> None:
        """Register the behaviour that serves the subscriptions."""
        self.add_behaviour(self.Serve())
