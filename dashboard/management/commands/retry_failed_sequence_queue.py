from django.core.management.base import BaseCommand
from django.utils import timezone

from dashboard.models import EmailSequenceCampaign, EmailSequenceQueue, EmailSequenceRecipient


class Command(BaseCommand):
    help = "Requeue failed sequence queue items so the worker can retry delivery."

    def add_arguments(self, parser):
        parser.add_argument("--campaign-id", type=int, default=0, help="Optional campaign id filter.")
        parser.add_argument("--limit", type=int, default=500, help="Max failed items to requeue.")
        parser.add_argument(
            "--include-nonpending-recipients",
            action="store_true",
            help="Also requeue failed items for recipients not in pending status.",
        )

    def handle(self, *args, **options):
        campaign_id = max(int(options.get("campaign_id", 0) or 0), 0)
        limit = max(int(options.get("limit", 500) or 500), 1)
        include_nonpending = bool(options.get("include_nonpending_recipients", False))

        failed_qs = EmailSequenceQueue.objects.filter(status=EmailSequenceQueue.STATUS_FAILED).select_related(
            "campaign",
            "recipient",
        )
        if campaign_id:
            failed_qs = failed_qs.filter(campaign_id=campaign_id)
        failed_items = list(failed_qs.order_by("due_at", "id")[:limit])

        requeued = 0
        skipped = 0
        touched_campaign_ids = set()
        for item in failed_items:
            recipient = item.recipient
            if not recipient:
                skipped += 1
                continue
            if not include_nonpending and recipient.status != EmailSequenceRecipient.STATUS_PENDING:
                skipped += 1
                continue
            metadata = dict(item.metadata or {})
            metadata["delivery_retries"] = 0
            item.status = EmailSequenceQueue.STATUS_PENDING
            item.error_message = ""
            item.metadata = metadata
            item.due_at = timezone.now()
            item.save(update_fields=["status", "error_message", "metadata", "due_at", "updated_at"])
            touched_campaign_ids.add(item.campaign_id)
            requeued += 1

        if touched_campaign_ids:
            EmailSequenceCampaign.objects.filter(id__in=touched_campaign_ids).exclude(
                status=EmailSequenceCampaign.STATUS_RUNNING
            ).update(status=EmailSequenceCampaign.STATUS_RUNNING, updated_at=timezone.now())

        self.stdout.write(
            self.style.SUCCESS(
                f"Failed queue recovery complete. Requeued={requeued}, Skipped={skipped}, CampaignsTouched={len(touched_campaign_ids)}"
            )
        )
