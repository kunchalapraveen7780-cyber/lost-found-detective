"""Connect successful matches and claims to notification and handover steps."""

from uuid import UUID

from app.agents.handover import HandoverAgent
from app.agents.notification import Event, NotificationAgent
from app.handover_store import Handover
from app.models import Match
from app.orchestrator import Orchestrator


class RecoveryWorkflow:
    """Run the post-matching steps with sanitized activity metadata."""

    def __init__(
        self, orchestrator: Orchestrator, handover: HandoverAgent, notifications: NotificationAgent,
    ) -> None:
        self.orchestrator = orchestrator
        self.handover = handover
        self.notifications = notifications

    def matched(self, match: Match) -> None:
        """Tell the report owner that a candidate is ready for review."""
        lost = self.orchestrator.repository.metadata(match.lost_report_id)
        found = self.orchestrator.repository.metadata(match.found_item_id)
        if found and found.owner_id and (not lost or found.owner_id != lost.owner_id):
            self._notify("finder_match", match.id, found.id, {found.owner_id})
        if lost and lost.owner_id:
            self._notify("match_found", match.id, match.lost_report_id, {lost.owner_id})

    def verified(self, match: Match, owner: UUID) -> bool:
        """Book a pickup after a passing ownership decision."""
        found = self.orchestrator.repository.metadata(match.found_item_id)
        if found is None or found.owner_id is None:
            return False
        handover = self.handover.store.for_match(match.id)
        if handover:
            return True
        with self.orchestrator.step("handover", found.id):
            handover = self.handover.schedule(match, owner, found.owner_id)
        if handover is None:
            return False
        recipients = {owner, found.owner_id}
        self._notify("verification_passed", match.id, found.id, recipients)
        self._notify("handover_scheduled", handover.id, found.id, recipients)
        return True

    def returned(self, handover: Handover) -> None:
        """Notify both parties after the pickup is resolved."""
        self._notify("item_returned", handover.id, handover.found_id, {handover.owner_id, handover.finder_id})

    def _notify(self, event: Event, reference: UUID, item: UUID, recipients: set[UUID]) -> None:
        """Log and deliver a privacy-safe event."""
        with self.orchestrator.step("notification", item):
            self.notifications.notify(event, reference, recipients)
