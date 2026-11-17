"""Incident verification (role VERIFICAÇÃO_INCIDENTES), without SPADE.

Reports of a blockage on a link are pooled for a time window. The incident is
confirmed when at least ``min_sources`` different sources have reported it and
their combined weight reaches ``min_weight``. A report weighs the reputation of
its source times the confidence the source declared.

Sources can be scarce: a link that fills up behind a blockage lets no more
connected vehicles in, and leaves only its sensor. So a single source can also
confirm, if it keeps reporting the same stall (``persistence`` reports in a row,
each at least ``persistence_spacing_s`` and at most ``window_s`` after the
previous one, so that the stall has lasted), its reputation is at least
``persistence_min_reputation``, and the caller cannot explain the stall in
another way, such as a full link downstream. A faulty sensor raises isolated
alarms, and each one that proves false halves its reputation, so it soon falls
below the threshold.

Reputation is what makes the votes unequal over time:

* When a confirmed incident turns out to be real, every source that reported
  it gains reputation.
* When it turns out to be false, because the unit found nothing, they lose it.
* A report that expires without anyone corroborating it costs its source a
  little, so a sensor that keeps raising lone alarms ends up weighing little.
  A report the caller could explain otherwise, such as a stall behind a full
  link downstream, costs nothing: the source told the truth about what it
  measures, and only its interpretation was wrong.

Requiring more sources or more weight cuts false alarms and slows detection.
The scenarios measure that trade-off by varying these parameters.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class VerificationConfig:
    """When reports are enough to confirm an incident.

    Attributes:
        min_sources: Different sources needed. With 1 there is no verification:
            any report confirms an incident at once.
        min_weight: Combined weight needed, where a report weighs the
            reputation of its source times its confidence.
        window_s: Seconds a report stays valid while waiting for corroboration.
        initial_reputation: Reputation of a source never heard of before.
        reward: Share of the distance to 1 gained by each source of a real
            incident.
        penalty: Factor applied to the reputation of each source of a false one.
        lone_penalty: Factor applied when a report expires uncorroborated,
            unless the caller explained it otherwise when it came in.
        persistence: Reports in a row from one source that confirm on their own;
            0 turns the rule off, so that only independent sources confirm.
        persistence_min_reputation: Reputation a source needs for its
            persistent reports to confirm.
        persistence_spacing_s: Shortest time between two reports of one source
            for them to count as a lasting stall. A report sooner than that is
            a duplicate and is ignored.
    """

    min_sources: int = 2
    min_weight: float = 0.8
    window_s: int = 300
    initial_reputation: float = 0.7
    reward: float = 0.2
    penalty: float = 0.5
    lone_penalty: float = 0.9
    persistence: int = 2
    persistence_min_reputation: float = 0.5
    persistence_spacing_s: int = 120

    def __post_init__(self) -> None:
        """Reject thresholds and factors that make no sense."""
        if self.min_sources < 1 or self.min_weight < 0 or self.window_s < 1:
            raise ValueError("Invalid confirmation thresholds")
        if self.persistence < 0 or self.persistence == 1:
            raise ValueError("Persistence needs at least 2 reports, or 0 to turn it off")
        if not 0 < self.persistence_spacing_s <= self.window_s:
            raise ValueError("The persistence spacing must be positive and within the window")
        for value in (
            self.initial_reputation,
            self.reward,
            self.penalty,
            self.lone_penalty,
            self.persistence_min_reputation,
        ):
            if not 0 <= value <= 1:
                raise ValueError("Reputations and their factors must be from 0 to 1")


@dataclass(frozen=True)
class Confirmation:
    """An incident just confirmed.

    Attributes:
        incident_id: Identifier for the incident.
        link: The link blocked.
        sources: The sources whose reports confirmed it, sorted.
        persistent: True if one source confirmed it by repeating its report.
    """

    incident_id: str
    link: str
    sources: tuple[str, ...]
    persistent: bool = False


@dataclass
class _Report:
    at: int
    confidence: float
    streak: int = 1
    explained: bool = False


@dataclass
class _Open:
    incident_id: str
    sources: set[str] = field(default_factory=set)


class Verifier:
    """Pools reports per link and keeps the reputation of each source."""

    def __init__(self, owner: str, config: VerificationConfig | None = None) -> None:
        """Create a verifier with no reports.

        Args:
            owner: Name of the agent, used to make incident identifiers unique.
            config: When reports are enough to confirm an incident.
        """
        self.config = config or VerificationConfig()
        self._owner = owner
        self._count = 0
        self._reports: dict[str, dict[str, _Report]] = {}
        self._open: dict[str, _Open] = {}
        self._reputation: dict[str, float] = {}

    def reputation(self, source: str) -> float:
        """Return the current reputation of a source."""
        return self._reputation.get(source, self.config.initial_reputation)

    def is_confirmed(self, link: str) -> bool:
        """Return whether a confirmed incident on the link is still open."""
        return link in self._open

    def report(
        self,
        link: str,
        source: str,
        confidence: float,
        now: int,
        explained: bool = False,
    ) -> Confirmation | None:
        """Take one report into account.

        Args:
            link: Link the report is about.
            source: JID of the agent that reported.
            confidence: Confidence the source declared.
            now: Current simulated second.
            explained: Whether the caller can explain the report otherwise,
                which stops a single persistent source from confirming and
                spares the source the penalty if the report expires.

        Returns:
            The confirmation, if this report completes one, or None. Reports on
            a link already confirmed only add their source to it.
        """
        if link in self._open:
            self._open[link].sources.add(source)
            return None
        reports = self._reports.setdefault(link, {})
        previous = reports.get(source)
        streak = 1
        if previous is not None and now - previous.at <= self.config.window_s:
            if now - previous.at < self.config.persistence_spacing_s:
                return None
            streak = previous.streak + 1
        reports[source] = _Report(
            at=now, confidence=confidence, streak=streak, explained=explained
        )
        weight = sum(
            self.reputation(name) * report.confidence for name, report in reports.items()
        )
        if len(reports) >= self.config.min_sources and weight >= self.config.min_weight:
            return self._confirm(link, set(reports))
        if (
            self.config.persistence
            and streak >= self.config.persistence
            and self.reputation(source) >= self.config.persistence_min_reputation
            and not explained
        ):
            return self._confirm(link, {source}, persistent=True)
        return None

    def _confirm(self, link: str, sources: set[str], persistent: bool = False) -> Confirmation:
        self._count += 1
        incident_id = f"{self._owner}/incident/{self._count}"
        del self._reports[link]
        self._open[link] = _Open(incident_id, set(sources))
        return Confirmation(incident_id, link, tuple(sorted(sources)), persistent)

    def expire(self, now: int) -> None:
        """Drop the reports older than the window, penalising their sources.

        A report that was explained otherwise when it came in is dropped
        without a penalty.

        Args:
            now: Current simulated second.
        """
        for link, reports in list(self._reports.items()):
            for source, report in list(reports.items()):
                if now - report.at > self.config.window_s:
                    del reports[source]
                    if not report.explained:
                        self._scale(source, self.config.lone_penalty)
            if not reports:
                del self._reports[link]

    def close(self, link: str) -> str | None:
        """Close the incident on a link without judging its sources.

        For an incident whose outcome nobody reported, such as one whose link
        flows again after the unit arrived and its report was lost.

        Args:
            link: The link.

        Returns:
            The identifier of the incident closed, or None if none was open.
        """
        incident = self._open.pop(link, None)
        return None if incident is None else incident.incident_id

    def resolve(self, link: str, real: bool) -> str | None:
        """Close the incident on a link once a unit has been there.

        Args:
            link: The link.
            real: Whether the unit found a blockage.

        Returns:
            The identifier of the incident closed, or None if none was open.
        """
        incident = self._open.pop(link, None)
        if incident is None:
            return None
        for source in incident.sources:
            if real:
                reputation = self.reputation(source)
                self._reputation[source] = reputation + self.config.reward * (1 - reputation)
            else:
                self._scale(source, self.config.penalty)
        return incident.incident_id

    def _scale(self, source: str, factor: float) -> None:
        self._reputation[source] = self.reputation(source) * factor
