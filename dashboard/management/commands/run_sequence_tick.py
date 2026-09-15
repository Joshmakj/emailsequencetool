from django.core.management.base import BaseCommand

from dashboard.models import EmailSequenceCampaign
from dashboard.views import _activate_due_campaigns, _tick_sequence_campaign


class Command(BaseCommand):
    help = "Process due automation and sequence campaigns and send pending emails."

    def handle(self, *args, **options):
        _activate_due_campaigns(is_automation=True)
        _activate_due_campaigns(is_automation=False)

        total_sent = 0
        total_skipped = 0
        campaigns = EmailSequenceCampaign.objects.filter(
            status=EmailSequenceCampaign.STATUS_RUNNING
        ).order_by("-updated_at")[:200]

        for campaign in campaigns:
            sent, skipped, _error = _tick_sequence_campaign(campaign)
            total_sent += sent
            total_skipped += skipped

        self.stdout.write(
            self.style.SUCCESS(
                f"Tick complete. Sent={total_sent}, Skipped={total_skipped}, Campaigns={campaigns.count()}"
            )
        )
