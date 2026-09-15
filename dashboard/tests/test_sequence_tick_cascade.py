from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from dashboard.models import (
    Contact,
    EmailSequenceCampaign,
    EmailSequenceQueue,
    EmailSequenceRecipient,
    OutboundEmail,
    SequenceNode,
)
from dashboard.views import _tick_sequence_campaign


class SequenceTickCascadeTest(TestCase):
    def setUp(self):
        self.contact = Contact.objects.create(email="cascade@example.test", first_name="Case", last_name="Delay")
        self.campaign = EmailSequenceCampaign.objects.create(
            template_key="sequence_builder_graph",
            sender_name="Cascade Test",
            sender_email="sender@example.test",
            schedule_type=EmailSequenceCampaign.SCHEDULE_NOW,
            daily_limit=100,
            include_unsubscribe=True,
            select_mode=EmailSequenceCampaign.SELECT_MODE_ALL,
            status=EmailSequenceCampaign.STATUS_RUNNING,
            advanced_mode=True,
            preferred_send_hour=10,
            preferred_send_minute=0,
        )

        self.email_1 = SequenceNode.objects.create(
            campaign=self.campaign,
            node_type=SequenceNode.TYPE_EMAIL,
            name="Email 1",
            subject="First",
            body_html="<p>first</p>",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=0,
            delay_unit="days",
            condition_type=SequenceNode.CONDITION_ALWAYS,
            pos_x=0,
            pos_y=0,
        )
        self.delay = SequenceNode.objects.create(
            campaign=self.campaign,
            node_type=SequenceNode.TYPE_DELAY,
            name="Delay",
            subject="",
            body_html="",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=1,
            delay_unit="minutes",
            condition_type=SequenceNode.CONDITION_ALWAYS,
            pos_x=0,
            pos_y=0,
        )
        self.condition = SequenceNode.objects.create(
            campaign=self.campaign,
            node_type=SequenceNode.TYPE_CONDITION,
            name="Condition",
            subject="",
            body_html="",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=0,
            delay_unit="days",
            condition_type=SequenceNode.CONDITION_ALWAYS,
            pos_x=0,
            pos_y=0,
        )
        self.email_2 = SequenceNode.objects.create(
            campaign=self.campaign,
            node_type=SequenceNode.TYPE_EMAIL,
            name="Email 2",
            subject="Second",
            body_html="<p>second</p>",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=0,
            delay_unit="days",
            condition_type=SequenceNode.CONDITION_ALWAYS,
            pos_x=0,
            pos_y=0,
        )

        self.email_1.next_node = self.delay.id
        self.email_1.save(update_fields=["next_node"])
        self.delay.next_node = self.condition.id
        self.delay.save(update_fields=["next_node"])
        self.condition.true_node = self.email_2.id
        self.condition.false_node = self.email_2.id
        self.condition.save(update_fields=["true_node", "false_node"])
        self.campaign.start_node = self.email_1.id
        self.campaign.save(update_fields=["start_node", "updated_at"])

        self.recipient = EmailSequenceRecipient.objects.create(
            campaign=self.campaign,
            contact=self.contact,
            status=EmailSequenceRecipient.STATUS_PENDING,
            current_step=0,
            current_node=self.email_1.id,
            next_send_at=timezone.now(),
        )
        EmailSequenceQueue.objects.create(
            campaign=self.campaign,
            recipient=self.recipient,
            step_number=1,
            item_type=EmailSequenceQueue.TYPE_SEND,
            due_at=timezone.now(),
            status=EmailSequenceQueue.STATUS_PENDING,
            metadata={"node_id": str(self.email_1.id), "hop": 1, "visits": {str(self.email_1.id): 1}},
        )

    @patch("dashboard.views._send_email_message")
    @patch("dashboard.views._smtp_sequence_ready", return_value=True)
    def test_delay_then_condition_cascade_finishes_in_one_tick(self, _ready, _send_email_message):
        _send_email_message.return_value = None

        with patch("dashboard.views._campaign_send_window_is_open", return_value=True):
            sent, skipped, error = _tick_sequence_campaign(self.campaign, ignore_window=True)
        self.assertEqual(error, "")
        self.assertEqual(sent, 1)
        self.assertEqual(skipped, 0)
        self.assertEqual(OutboundEmail.objects.filter(campaign=self.campaign).count(), 1)

        delay_queue = EmailSequenceQueue.objects.filter(campaign=self.campaign, status=EmailSequenceQueue.STATUS_PENDING, metadata__node_id=str(self.delay.id)).first()
        self.assertIsNotNone(delay_queue)
        EmailSequenceQueue.objects.filter(pk=delay_queue.pk).update(due_at=timezone.now())

        with patch("dashboard.views._campaign_send_window_is_open", return_value=True):
            sent, skipped, error = _tick_sequence_campaign(self.campaign, ignore_window=True)

        self.assertEqual(error, "")
        self.assertEqual(sent, 1)
        subjects = list(OutboundEmail.objects.filter(campaign=self.campaign).order_by("id").values_list("subject", flat=True))
        self.assertEqual(subjects, ["First", "Second"])
        self.assertFalse(EmailSequenceQueue.objects.filter(campaign=self.campaign, status=EmailSequenceQueue.STATUS_PENDING).exists())

    @patch("dashboard.views._send_email_message")
    @patch("dashboard.views._smtp_sequence_ready", return_value=True)
    def test_campaign_daily_limit_uses_campaign_count_not_global(self, _ready, _send_email_message):
        _send_email_message.return_value = None

        # Create unrelated outbound emails sent today to simulate a global send count.
        from django.utils import timezone
        from dashboard.models import OutboundEmail

        today = timezone.localdate()
        for i in range(300):
            OutboundEmail.objects.create(
                to_emails=f"other{i}@example.test",
                subject="Other",
                body_html="<p>other</p>",
                status=OutboundEmail.STATUS_SENT,
                sent_at=timezone.now(),
            )

        with patch("dashboard.views._campaign_send_window_is_open", return_value=True):
            sent, skipped, error = _tick_sequence_campaign(self.campaign, ignore_window=True)

        self.assertEqual(error, "")
        self.assertEqual(sent, 1)
        self.assertEqual(skipped, 0)
        self.assertEqual(OutboundEmail.objects.filter(campaign=self.campaign, status=OutboundEmail.STATUS_SENT).count(), 1)
