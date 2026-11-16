"""AgentSpeak reasoning that runs on the simulated clock.

SPADE-BDI 0.3.3 runs its plans with python-agentspeak, the AgentSpeak(L)
interpreter it depends on, inside a plain ``CyclicBehaviour``: one reasoning
step each time the event loop gives it a turn, as many as real time allows. Its
``.send`` action knows only the illocutionary forces of AgentSpeak (``tell``,
``achieve`` and the like) and sends them all with the performative ``BDI``.
Neither fits the lockstep execution of ``traffic.mas.lockstep``, so this module
drives the same interpreter in a different way:

* **Clock.** The agent calls :meth:`Mind.run` once per simulated second, from its
  ``SteppedBehaviour``. The belief changes of that second become events, and the
  interpreter then runs until every intention has finished or is waiting.
  ``.wait(ms)`` counts simulated time.
* **Order.** python-agentspeak keeps the beliefs of each functor in a ``set``.
  Literals hash by their strings, which Python salts in every process, so a
  query that matches several beliefs would try them in an order that changes
  from run to run. Here the beliefs keep the order in which they were added, and
  a run stays exactly reproducible with the same seed.
* **Messages.** Plans act through actions written in Python, registered with
  :meth:`Mind.register`. They build FIPA-ACL messages with the schemas of
  ``traffic.mas.messages``, which carry the performatives and protocols that the
  rest of the system speaks.

The plans themselves are plain AgentSpeak, in a ``.asl`` file, as in SPADE-BDI:
beliefs, rules, achievement goals, plans triggered by the addition or removal
of beliefs and goals, and the intentions that the interpreter keeps for each
goal it pursues.
"""

import collections
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import agentspeak
import agentspeak.runtime
import agentspeak.stdlib

MAX_STEPS_PER_SECOND = 100_000


@dataclass(frozen=True)
class Atom:
    """A value to pass to AgentSpeak as an atom, such as ``awarded``.

    Plain Python strings become AgentSpeak strings, which suit identifiers such
    as JIDs. An atom can be written without quotes in the plans.

    Attributes:
        name: The atom, which must start with a lowercase letter.
    """

    name: str


class _OrderedBeliefs:
    """The beliefs of one functor, in the order they were added."""

    def __init__(self, items: Iterable = ()) -> None:
        self._items = dict.fromkeys(items)

    def add(self, item) -> None:
        self._items[item] = None

    def remove(self, item) -> None:
        del self._items[item]

    def __iter__(self) -> Iterator:
        # A copy, because the interpreter removes beliefs while it iterates.
        return iter(list(self._items))

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, item) -> bool:
        return item in self._items

    def __copy__(self) -> "_OrderedBeliefs":
        return _OrderedBeliefs(self._items)


class _Agent(agentspeak.runtime.Agent):
    """The interpreter's agent, with its beliefs in a fixed order."""

    def __init__(self, env, name, beliefs=None, rules=None, plans=None) -> None:
        super().__init__(env, name, beliefs, rules, plans)
        if beliefs is None:
            self.beliefs = collections.defaultdict(_OrderedBeliefs)


class _Environment(agentspeak.runtime.Environment):
    """The interpreter's environment, on simulated time."""

    def __init__(self) -> None:
        super().__init__()
        self.now = 0

    def time(self) -> float:
        """Current simulated second, which ``.wait`` uses for its timeouts."""
        return self.now


def to_term(value):
    """Convert a Python value into an AgentSpeak term.

    Args:
        value: A string, number, boolean, :class:`Atom`, or a tuple or list of them.

    Returns:
        The term.
    """
    if isinstance(value, Atom):
        return agentspeak.Literal(value.name)
    if isinstance(value, (tuple, list)):
        return tuple(to_term(item) for item in value)
    return value


def from_term(term):
    """Convert a ground AgentSpeak term into a Python value.

    Atoms become strings, lists become tuples, and other literals become a tuple
    of their functor and arguments.

    Args:
        term: The term.

    Returns:
        The value.
    """
    if isinstance(term, agentspeak.Literal):
        if not term.args:
            return term.functor
        return (term.functor, *(from_term(arg) for arg in term.args))
    if isinstance(term, (tuple, agentspeak.LinkedList)):
        return tuple(from_term(item) for item in term)
    return term


def _literal(name: str, args: Iterable) -> agentspeak.Literal:
    return agentspeak.Literal(name, tuple(to_term(arg) for arg in args))


class Mind:
    """An AgentSpeak agent, without SPADE, stepped by the simulated clock.

    The agent around it turns what it perceives and the messages it receives into
    belief changes, calls :meth:`run` once per second, and sends what the actions
    produced. Belief changes made between two calls of :meth:`run` are applied, in
    order, at the start of the next one, as SPADE-BDI does with its buffer.
    """

    def __init__(self, asl: Path, name: str) -> None:
        """Load the plans of an agent.

        Args:
            asl: The ``.asl`` file with the initial beliefs, rules, goals and plans.
            name: Name of the agent, for the interpreter's messages.
        """
        self._asl = asl
        self._name = name
        self._env = _Environment()
        self._actions = agentspeak.Actions(agentspeak.stdlib.actions)
        self._agent: _Agent | None = None
        self._pending: list[tuple] = []
        self.register(".now", 1, lambda: self._env.now, returns=True)

    @property
    def now(self) -> int:
        """Simulated second of the latest :meth:`run`."""
        return int(self._env.now)

    def register(
        self, name: str, arity: int, function: Callable, returns: bool = False
    ) -> None:
        """Make a Python function available to the plans as an action.

        Register every action before the first :meth:`run`, which loads the plans.

        Args:
            name: Name of the action, starting with a dot, such as ``.release``.
            arity: Number of arguments in the plans.
            function: Called with the arguments, converted by :func:`from_term`.
                With ``returns``, it gets all but the last one, and its result is
                unified with the last.
            returns: Whether the action gives a value back through its last
                argument.
        """

        @self._actions.add(name, arity)
        def _action(agent, term, intention):
            # With ``returns`` only the inputs need to be bound; the last
            # argument receives the result.
            given = term.args[:-1] if returns else term.args
            args = [from_term(agentspeak.grounded(arg, intention.scope)) for arg in given]
            if not returns:
                function(*args)
                yield
                return
            result = to_term(function(*args))
            if agentspeak.unify(term.args[-1], result, intention.scope, intention.stack):
                yield

    def _load(self) -> _Agent:
        with open(self._asl, encoding="utf-8") as source:
            return self._env.build_agent(source, self._actions, agent_cls=_Agent, name=self._name)

    def add_belief(self, name: str, *args) -> None:
        """Add a belief, unless the agent already holds it.

        Args:
            name: Functor of the belief.
            *args: Its arguments, converted by :func:`to_term`.
        """
        self._pending.append(("add", _literal(name, args)))

    def set_belief(self, name: str, *args, key: int = 1) -> None:
        """Replace the belief with the same functor and the same first arguments.

        It suits beliefs that hold one value at a time, such as the stage of an
        incident: ``set_belief("stage", incident, Atom("awarded"))`` drops the
        previous ``stage(incident, _)``.

        Args:
            name: Functor of the belief.
            *args: Its arguments.
            key: How many of the first arguments identify the belief.
        """
        self._pending.append(("set", _literal(name, args), key))

    def remove_belief(self, name: str, *args) -> None:
        """Drop a belief, if the agent holds it.

        Args:
            name: Functor of the belief.
            *args: Its arguments.
        """
        self._pending.append(("remove", _literal(name, args)))

    def forget(self, name: str, arity: int, *prefix) -> None:
        """Drop every belief with a functor, an arity and the given first arguments.

        Args:
            name: Functor of the beliefs.
            arity: Their number of arguments.
            *prefix: Values of their first arguments.
        """
        self._pending.append(("forget", name, arity, tuple(to_term(p) for p in prefix)))

    def achieve(self, goal: str, *args) -> None:
        """Give the agent an achievement goal, as ``!goal(args)`` would.

        Args:
            goal: Functor of the goal.
            *args: Its arguments.
        """
        self._pending.append(("achieve", _literal(goal, args)))

    def run(self, now: int) -> int:
        """Apply the pending belief changes and reason until nothing is left to do.

        Args:
            now: Current simulated second.

        Returns:
            How many reasoning steps the interpreter took.

        Raises:
            RuntimeError: If the plans keep the interpreter busy for too long,
                which means a plan loops without waiting.
            agentspeak.AslError: If a plan fails, or no plan applies to a goal.
        """
        if self._agent is None:
            self._agent = self._load()
        self._env.now = now
        pending, self._pending = self._pending, []
        for change in pending:
            self._apply(change)
        steps = 0
        while self._agent.step():
            steps += 1
            if steps > MAX_STEPS_PER_SECOND:
                raise RuntimeError(f"{self._name} reasoned for too long at second {now}")
        return steps

    def _apply(self, change: tuple) -> None:
        kind = change[0]
        if kind == "add":
            if change[1] not in self._agent.beliefs[change[1].literal_group()]:
                self._event(agentspeak.Trigger.addition, agentspeak.GoalType.belief, change[1])
        elif kind == "remove":
            if change[1] in self._agent.beliefs[change[1].literal_group()]:
                self._event(agentspeak.Trigger.removal, agentspeak.GoalType.belief, change[1])
        elif kind == "set":
            _, term, key = change
            existing = list(self._agent.beliefs[term.literal_group()])
            if term in existing:
                return
            for belief in existing:
                if belief.args[:key] == term.args[:key]:
                    self._event(agentspeak.Trigger.removal, agentspeak.GoalType.belief, belief)
            self._event(agentspeak.Trigger.addition, agentspeak.GoalType.belief, term)
        elif kind == "forget":
            _, name, arity, prefix = change
            for belief in list(self._agent.beliefs[(name, arity)]):
                if belief.args[: len(prefix)] == prefix:
                    self._event(agentspeak.Trigger.removal, agentspeak.GoalType.belief, belief)
        elif kind == "achieve":
            self._event(agentspeak.Trigger.addition, agentspeak.GoalType.achievement, change[1])

    def _event(self, trigger, goal_type, term) -> None:
        self._agent.call(trigger, goal_type, term, agentspeak.runtime.Intention())

    def beliefs(self, name: str) -> list[tuple]:
        """The beliefs with a functor, as tuples of their arguments, in order.

        Args:
            name: Functor of the beliefs.

        Returns:
            One tuple per belief.
        """
        if self._agent is None:
            self._agent = self._load()
        found = []
        for (functor, _), group in self._agent.beliefs.items():
            if functor == name:
                found += [tuple(from_term(arg) for arg in belief.args) for belief in group]
        return found

    def intentions(self) -> int:
        """Number of intentions the agent is pursuing, waiting or not."""
        if self._agent is None:
            return 0
        return sum(1 for stack in self._agent.intentions if stack)
