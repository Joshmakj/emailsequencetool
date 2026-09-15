import time

from django.core.management.base import BaseCommand

from dashboard.models import EmailSequenceCampaign
from dashboard.views import _activate_due_campaigns, _tick_sequence_campaign


class Command(BaseCommand):
    help = "Continuously process due automation and sequence campaigns."

    def add_arguments(self, parser):
        parser.add_argument("--interval", type=int, default=60, help="Tick interval in seconds (default: 60).")

    def handle(self, *args, **options):
        interval = max(int(options.get("interval", 60)), 10)
        self.stdout.write(self.style.SUCCESS(f"Tick worker started. interval={interval}s"))

        while True:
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
                f"[tick] sent={total_sent} skipped={total_skipped} campaigns={campaigns.count()}"
            )
            time.sleep(interval)
