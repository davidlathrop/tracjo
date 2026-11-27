from django.apps import AppConfig

# Trac's wiki pages, tickets and milestones delete and reparent their
# attachments themselves. Here the parents know nothing of the attachments,
# which follow them through their signals. All of these are sent inside the
# transaction of the parent's operation, which therefore fails if the
# attachments cannot follow.


def _wiki_page_deleted(sender, page, **kwargs):
    """Delete the attachments of a wiki page with the page."""
    from .models import Attachment

    Attachment.delete_all(page.realm, page.name)


def _wiki_page_renamed(sender, page, old_name, **kwargs):
    """Make the attachments of a renamed wiki page follow the page."""
    from .models import Attachment

    Attachment.reparent_all(page.realm, old_name, page.realm, page.name)


def _ticket_deleted(sender, ticket, **kwargs):
    """Delete the attachments of a ticket with the ticket."""
    from .models import Attachment

    Attachment.delete_all(ticket.realm, ticket.id)


def _milestone_deleted(sender, milestone, **kwargs):
    """Delete the attachments of a milestone with the milestone."""
    from .models import Attachment

    Attachment.delete_all(milestone.realm, milestone.name)


def _milestone_changed(sender, milestone, old_values, **kwargs):
    """Make the attachments of a renamed milestone follow the milestone."""
    from .models import Attachment

    old_name = old_values.get("name")
    if old_name and old_name != milestone.name:
        Attachment.reparent_all(
            milestone.realm, old_name, milestone.realm, milestone.name
        )


class AttachmentsConfig(AppConfig):
    name = "tracjo.attachments"
    label = "attachments"
    verbose_name = "Attachments"

    def ready(self):
        from tracjo.tickets import signals as ticket_signals
        from tracjo.wiki import signals as wiki_signals

        # Importing these modules registers their components.
        from . import api, web_ui  # noqa: F401

        for signal, receiver in (
            (wiki_signals.wiki_page_deleted, _wiki_page_deleted),
            (wiki_signals.wiki_page_renamed, _wiki_page_renamed),
            (ticket_signals.ticket_deleted, _ticket_deleted),
            (ticket_signals.milestone_deleted, _milestone_deleted),
            (ticket_signals.milestone_changed, _milestone_changed),
        ):
            signal.connect(
                receiver, dispatch_uid=f"tracjo.attachments.{receiver.__name__}"
            )
