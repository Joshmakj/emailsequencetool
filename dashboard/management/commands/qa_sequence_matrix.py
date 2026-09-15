from django.core.management.base import BaseCommand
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


class Command(BaseCommand):
    help = "Create and validate multiple sequence types (send, delay, branch) with pass/fail output."

    def _mk_contact(self, tag):
        stamp = int(timezone.now().timestamp() * 1_000_000)
        return Contact.objects.create(
            email=f"qa_{tag}_{stamp}@example.test",
            first_name="QA",
            last_name=tag,
        )

    def _mk_campaign(self, sender_email, name):
        return EmailSequenceCampaign.objects.create(
            template_key="sequence_builder_graph",
            sender_name=name,
            sender_email=sender_email,
            schedule_type="now",
            scheduled_at=None,
            daily_limit=10000,
            include_unsubscribe=True,
            select_mode="all",
            status="running",
            advanced_mode=True,
            preferred_send_hour=10,
            preferred_send_minute=0,
        )

    def _add_recipient(self, campaign, contact, start_node):
        return EmailSequenceRecipient.objects.create(
            campaign=campaign,
            contact=contact,
            status="pending",
            current_step=0,
            current_node=start_node,
            next_send_at=timezone.now(),
            has_opened=False,
            has_clicked=False,
            has_replied=False,
            has_applied=False,
        )

    def _enqueue(self, campaign, recipient, node, item_type="send"):
        return EmailSequenceQueue.objects.create(
            campaign=campaign,
            recipient=recipient,
            step_number=1,
            item_type=item_type,
            due_at=timezone.now(),
            status="pending",
            metadata={"node_id": str(node.id), "hop": 1, "visits": {str(node.id): 1}},
        )

    def _force_due(self, campaign):
        due = timezone.now()
        EmailSequenceQueue.objects.filter(campaign=campaign, status="pending").update(
            due_at=due,
            error_message="",
        )
        EmailSequenceRecipient.objects.filter(campaign=campaign, status="pending").update(
            next_send_at=due
        )

    def _tick(self, campaign, passes=1):
        for _ in range(max(int(passes), 1)):
            _tick_sequence_campaign(campaign, ignore_window=True)

    def _subjects(self, campaign_id):
        return list(
            OutboundEmail.objects.filter(campaign_id=campaign_id)
            .order_by("id")
            .values_list("subject", flat=True)
        )

    def _run_condition_case(self, sender_email, name_prefix, condition_type, mark_true, yes_subject, no_subject):
        campaign = self._mk_campaign(sender_email, name_prefix)
        email_node = SequenceNode.objects.create(
            campaign=campaign,
            node_type="email",
            name="E",
            subject=f"{name_prefix}-A",
            body_html="<p>a</p>",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=0,
            delay_unit="days",
            condition_type="always",
            pos_x=0,
            pos_y=0,
        )
        condition = SequenceNode.objects.create(
            campaign=campaign,
            node_type="condition",
            name="C",
            subject="",
            body_html="",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=0,
            delay_unit="days",
            condition_type=condition_type,
            pos_x=0,
            pos_y=0,
        )
        yes_node = SequenceNode.objects.create(
            campaign=campaign,
            node_type="email",
            name="Y",
            subject=yes_subject,
            body_html="<p>y</p>",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=0,
            delay_unit="days",
            condition_type="always",
            pos_x=0,
            pos_y=0,
        )
        no_node = SequenceNode.objects.create(
            campaign=campaign,
            node_type="email",
            name="N",
            subject=no_subject,
            body_html="<p>n</p>",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=0,
            delay_unit="days",
            condition_type="always",
            pos_x=0,
            pos_y=0,
        )
        email_node.next_node = condition.id
        email_node.save(update_fields=["next_node"])
        condition.true_node = yes_node.id
        condition.false_node = no_node.id
        condition.save(update_fields=["true_node", "false_node"])
        campaign.start_node = email_node.id
        campaign.save(update_fields=["start_node", "updated_at"])

        recipient = self._add_recipient(campaign, self._mk_contact(name_prefix), email_node.id)
        self._enqueue(campaign, recipient, email_node, "send")
        self._tick(campaign, 1)

        if mark_true == "open":
            recipient.has_opened = True
            recipient.opened_at = timezone.now()
            recipient.save(update_fields=["has_opened", "opened_at", "updated_at"])
        elif mark_true == "click":
            recipient.has_clicked = True
            recipient.clicked_at = timezone.now()
            recipient.save(update_fields=["has_clicked", "clicked_at", "updated_at"])

        self._force_due(campaign)
        self._tick(campaign, 3)
        return campaign.id, self._subjects(campaign.id)

    def handle(self, *args, **options):
        sender_email = "joshmakj2001@gmail.com"
        rows = []

        # 1) single
        c1 = self._mk_campaign(sender_email, "QA_MATRIX_single")
        n1 = SequenceNode.objects.create(
            campaign=c1,
            node_type="email",
            name="E1",
            subject="M-SINGLE-1",
            body_html="<p>x</p>",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=0,
            delay_unit="days",
            condition_type="always",
            pos_x=0,
            pos_y=0,
        )
        c1.start_node = n1.id
        c1.save(update_fields=["start_node", "updated_at"])
        r1 = self._add_recipient(c1, self._mk_contact("single"), n1.id)
        self._enqueue(c1, r1, n1, "send")
        self._tick(c1, 2)
        s1 = self._subjects(c1.id)
        rows.append(("single_email", c1.id, len(s1) >= 1, s1))

        # 2) delay
        c2 = self._mk_campaign(sender_email, "QA_MATRIX_delay")
        a2 = SequenceNode.objects.create(campaign=c2, node_type="email", name="A", subject="M-DELAY-A", body_html="<p>a</p>", next_node=None, true_node=None, false_node=None, delay_days=0, delay_value=0, delay_unit="days", condition_type="always", pos_x=0, pos_y=0)
        d2 = SequenceNode.objects.create(campaign=c2, node_type="delay", name="D", subject="", body_html="", next_node=None, true_node=None, false_node=None, delay_days=0, delay_value=1, delay_unit="minutes", condition_type="always", pos_x=0, pos_y=0)
        b2 = SequenceNode.objects.create(campaign=c2, node_type="email", name="B", subject="M-DELAY-B", body_html="<p>b</p>", next_node=None, true_node=None, false_node=None, delay_days=0, delay_value=0, delay_unit="days", condition_type="always", pos_x=0, pos_y=0)
        a2.next_node = d2.id
        a2.save(update_fields=["next_node"])
        d2.next_node = b2.id
        d2.save(update_fields=["next_node"])
        c2.start_node = a2.id
        c2.save(update_fields=["start_node", "updated_at"])
        r2 = self._add_recipient(c2, self._mk_contact("delay"), a2.id)
        self._enqueue(c2, r2, a2, "send")
        self._tick(c2, 1)
        q2 = EmailSequenceQueue.objects.filter(campaign=c2, status="pending").order_by("id").first()
        r2.refresh_from_db()
        delta_ok = False
        if q2 and r2.last_sent_at:
            sec = (q2.due_at - r2.last_sent_at).total_seconds()
            delta_ok = 55 <= sec <= 65
        self._force_due(c2)
        self._tick(c2, 2)
        s2 = self._subjects(c2.id)
        rows.append(("email_delay_email", c2.id, delta_ok and len(s2) >= 2, s2))

        # 3-6) branch tests
        cid3, s3 = self._run_condition_case(sender_email, "M_OPEN_NO", "opened", None, "M-OPEN-YES", "M-OPEN-NO")
        rows.append(("opened_branch_NO", cid3, ("M-OPEN-NO" in s3 and "M-OPEN-YES" not in s3), s3))
        cid4, s4 = self._run_condition_case(sender_email, "M_OPEN_YES", "opened", "open", "M-OPEN2-YES", "M-OPEN2-NO")
        rows.append(("opened_branch_YES", cid4, ("M-OPEN2-YES" in s4 and "M-OPEN2-NO" not in s4), s4))
        cid5, s5 = self._run_condition_case(sender_email, "M_CLICK_NO", "clicked", None, "M-CLICK-YES", "M-CLICK-NO")
        rows.append(("clicked_branch_NO", cid5, ("M-CLICK-NO" in s5 and "M-CLICK-YES" not in s5), s5))
        cid6, s6 = self._run_condition_case(sender_email, "M_CLICK_YES", "clicked", "click", "M-CLICK2-YES", "M-CLICK2-NO")
        rows.append(("clicked_branch_YES", cid6, ("M-CLICK2-YES" in s6 and "M-CLICK2-NO" not in s6), s6))

        # 7) start condition
        c7 = self._mk_campaign(sender_email, "M_START_COND")
        sc = SequenceNode.objects.create(campaign=c7, node_type="condition", name="SC", subject="", body_html="", next_node=None, true_node=None, false_node=None, delay_days=0, delay_value=0, delay_unit="days", condition_type="always", pos_x=0, pos_y=0)
        sy = SequenceNode.objects.create(campaign=c7, node_type="email", name="Y", subject="M-START-YES", body_html="<p>y</p>", next_node=None, true_node=None, false_node=None, delay_days=0, delay_value=0, delay_unit="days", condition_type="always", pos_x=0, pos_y=0)
        sn = SequenceNode.objects.create(campaign=c7, node_type="email", name="N", subject="M-START-NO", body_html="<p>n</p>", next_node=None, true_node=None, false_node=None, delay_days=0, delay_value=0, delay_unit="days", condition_type="always", pos_x=0, pos_y=0)
        sc.true_node = sy.id
        sc.false_node = sn.id
        sc.save(update_fields=["true_node", "false_node"])
        c7.start_node = sc.id
        c7.save(update_fields=["start_node", "updated_at"])
        r7 = self._add_recipient(c7, self._mk_contact("start"), sc.id)
        self._enqueue(c7, r7, sc, "evaluate")
        self._tick(c7, 3)
        s7 = self._subjects(c7.id)
        rows.append(("start_condition", c7.id, ("M-START-YES" in s7 and "M-START-NO" not in s7), s7))

        self.stdout.write("RESULTS_START")
        for name, cid, ok, subjects in rows:
            self.stdout.write(f"{name}|CID={cid}|PASS={ok}|subjects={subjects}")
        self.stdout.write("RESULTS_END")
