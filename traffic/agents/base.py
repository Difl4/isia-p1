"""What the agents of the system share: outgoing messages and identifiers.

The protocol logic of each agent lives in a plain class that takes decoded
payloads and returns the messages to send. It never touches SPADE, so it can be
tested directly, and the SPADE agent around it only moves messages between the
logic and the simulated network.
"""

import itertools
from dataclasses import dataclass

from spade.message import Message

from traffic.mas.messages import Payload, encode


@dataclass(frozen=True)
class Outgoing:
    """A message the logic of an agent wants sent.

    Attributes:
        to: JID of the recipient.
        payload: Content of the message.
        thread: Conversation it belongs to, required inside a protocol.
    """

    to: str
    payload: Payload
    thread: str | None = None

    def encode(self) -> Message:
        """Build the SPADE message."""
        return encode(self.payload, self.to, self.thread)


class ConversationIds:
    """Conversation identifiers that are unique and the same in every run.

    ``messages.new_conversation_id`` draws a random identifier, which would make
    the event log differ between runs with the same seed. An agent's JID is
    unique within a run, so a counter after it is enough.
    """

    def __init__(self, owner: str) -> None:
        """Start the counter of one agent.

        Args:
            owner: The agent's JID.
        """
        self._owner = owner
        self._counter = itertools.count(1)

    def new(self, kind: str) -> str:
        """Return a new identifier.

        Args:
            kind: Short name of the protocol, for readability in the log.

        Returns:
            The identifier.
        """
        return f"{self._owner}/{kind}/{next(self._counter)}"
