"""Check the environment by having two agents exchange one FIPA-ACL message.

The message goes through the real schemas in ``traffic.mas.messages``, so this
also checks that their metadata and templates work between running agents.

Run with ``python -m traffic.mas.smoke``. The exit code is 0 only if the message
arrives intact.
"""

from spade.agent import Agent
from spade.behaviour import OneShotBehaviour

from traffic.mas.messages import (
    SensorReading,
    decode,
    encode,
    new_conversation_id,
    template_for,
)
from traffic.mas.runtime import XMPP_CLIENT_PORT, run_checked

SENDER_JID = "smoke_sender@localhost"
RECEIVER_JID = "smoke_receiver@localhost"
PASSWORD = "smoke"
PAYLOAD = SensorReading(sim_time=0, link="a>b", queue=3, occupancy=5, confidence=0.9)
CONVERSATION = new_conversation_id()
RECEIVE_TIMEOUT_S = 10
RUN_TIMEOUT_S = 30


class SenderAgent(Agent):
    """Sends a single ``inform`` message to the receiver."""

    class SendOnce(OneShotBehaviour):
        """Builds and sends the message."""

        async def run(self) -> None:
            """Send the payload."""
            await self.send(encode(PAYLOAD, RECEIVER_JID, thread=CONVERSATION))

    async def setup(self) -> None:
        """Register the sending behaviour."""
        self.add_behaviour(self.SendOnce())


class ReceiverAgent(Agent):
    """Waits for the ``inform`` message and stores it.

    Attributes:
        received: The message, or None if it did not arrive in time.
        listener: The behaviour waiting for the message.
    """

    class ReceiveOnce(OneShotBehaviour):
        """Stores the first matching message on the agent."""

        async def run(self) -> None:
            """Wait for the message."""
            self.agent.received = await self.receive(timeout=RECEIVE_TIMEOUT_S)

    async def setup(self) -> None:
        """Register the listening behaviour with its template."""
        self.received = None
        self.listener = self.ReceiveOnce()
        self.add_behaviour(self.listener, template_for(SensorReading, CONVERSATION))


async def main() -> None:
    """Exchange the message and verify its content.

    Raises:
        RuntimeError: If the message is missing or its content differs.
    """
    receiver = ReceiverAgent(RECEIVER_JID, PASSWORD, port=XMPP_CLIENT_PORT)
    sender = SenderAgent(SENDER_JID, PASSWORD, port=XMPP_CLIENT_PORT)
    await receiver.start()
    await sender.start()

    await receiver.listener.join()
    await sender.stop()
    await receiver.stop()

    if receiver.received is None:
        raise RuntimeError(f"No message received within {RECEIVE_TIMEOUT_S} s")
    content = decode(receiver.received)
    if content != PAYLOAD:
        raise RuntimeError(f"Unexpected message content: {content!r}")
    print("Smoke test passed: the message arrived intact.")


if __name__ == "__main__":
    run_checked(main, timeout=RUN_TIMEOUT_S)