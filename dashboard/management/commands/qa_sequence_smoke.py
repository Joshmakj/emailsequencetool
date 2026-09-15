from django.core.management.base import BaseCommand
from django.utils import timezone

from dashboard.models import EmailSequenceCampaign, EmailSequenceQueue, EmailSequenceRecipient
from dashboard.views import _delivery_not_ready_message, _smtp_sequence_ready


class Command(BaseCommand):
    help = "One-shot QA report for sequence scheduling, delays, branching, retries, and SMTP readiness."

    def add_arguments(self, parser):
        parser.add_argument("--campaign-ids", type=str, default="", help="Comma-separated campaign ids to scope the report.")

    def handle(self, *args, **options):
        now = timezone.now()
        raw_ids = (options.get("campaign_ids") or "").strip()
        ids = []
        if raw_ids:
            for token in raw_ids.split(","):
                token = token.strip()
                if token.isdigit():
                    ids.append(int(token))

        campaigns = EmailSequenceCampaign.objects.filter(is_automation=False)
        if ids:
            campaigns = campaigns.filter(id__in=ids)

        running = campaigns.filter(status=EmailSequenceCampaign.STATUS_RUNNING).count()
        scheduled = campaigns.filter(status=EmailSequenceCampaign.STATUS_SCHEDULED).count()

        due_pending = EmailSequenceRecipient.objects.filter(
            campaign__in=campaigns,
            status=EmailSequenceRecipient.STATUS_PENDING,
            next_send_at__isnull=False,
            next_send_at__lte=now,
        ).count()
        future_pending = EmailSequenceRecipient.objects.filter(
            campaign__in=campaigns,
            status=EmailSequenceRecipient.STATUS_PENDING,
            next_send_at__gt=now,
        ).count()

        failed_queue = EmailSequenceQueue.objects.filter(campaign__in=campaigns, status=EmailSequenceQueue.STATUS_FAILED).count()
        pending_queue = EmailSequenceQueue.objects.filter(campaign__in=campaigns, status=EmailSequenceQueue.STATUS_PENDING).count()

        recent_retried = EmailSequenceQueue.objects.filter(
            campaign__in=campaigns,
            status=EmailSequenceQueue.STATUS_PENDING,
            error_message__isnull=False,
        ).exclude(error_message="").order_by("-updated_at")[:20]
        retry_examples = [
            f"Q#{row.id} campaign={row.campaign_id} due_at={timezone.localtime(row.due_at).isoformat()} err={row.error_message[:120]}"
            for row in recent_retried
        ]

        self.stdout.write("")
        self.stdout.write("=== Sequence QA Smoke Report ===")
        self.stdout.write(f"Generated at: {timezone.localtime(now).isoformat()}")
        self.stdout.write(f"Campaign scope: {'all' if not ids else ','.join(str(x) for x in ids)}")
        self.stdout.write("")
        self.stdout.write(f"1) Due-time gating: due_now_pending={due_pending}, future_pending={future_pending}")
        self.stdout.write(f"2) Delay progression: pending_queue_items={pending_queue} (future due items indicate delay holding is active)")
        self.stdout.write("3) Condition branch progression: verify by presence of evaluate queue items and follow-up send queue items")
        eval_count = EmailSequenceQueue.objects.filter(campaign__in=campaigns, item_type=EmailSequenceQueue.TYPE_EVALUATE).count()
        send_count = EmailSequenceQueue.objects.filter(campaign__in=campaigns, item_type=EmailSequenceQueue.TYPE_SEND).count()
        self.stdout.write(f"   evaluate_items={eval_count}, send_items={send_count}")
        self.stdout.write(f"4) Queue retry timing: failed_queue={failed_queue}, pending_with_error={len(retry_examples)}")
        if retry_examples:
            self.stdout.write("   Retry examples:")
            for line in retry_examples[:8]:
                self.stdout.write(f"   - {line}")
        self.stdout.write(f"5) SMTP readiness: {'READY' if _smtp_sequence_ready() else 'BLOCKED'}")
        if not _smtp_sequence_ready():
            self.stdout.write(f"   Reason: {_delivery_not_ready_message()}")
        self.stdout.write("")
        self.stdout.write(f"Campaign status summary: running={running}, scheduled={scheduled}")
        self.stdout.write("=== End Report ===")
