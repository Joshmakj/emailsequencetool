from contextlib import ExitStack

from django.core.management.base import BaseCommand
from django.utils import timezone
from unittest.mock import patch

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
    help = "Broad QA for long sequence chains, mixed delay units, tracking, stop rules, and branch-heavy graphs."

    def _mk_contact(self, tag):
        stamp = int(timezone.now().timestamp() * 1_000_000)
        return Contact.objects.create(
            email=f"qa_{tag}_{stamp}@example.test",
            first_name="QA",
            last_name=tag,
        )

    def _mk_campaign(self, sender_email, name, **overrides):
        payload = dict(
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
            stop_on_open=False,
            stop_on_click=False,
        )
        payload.update(overrides)
        return EmailSequenceCampaign.objects.create(**payload)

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
        EmailSequenceRecipient.objects.filter(campaign=campaign, status="pending").update(next_send_at=due)

    def _tick(self, campaign, passes=1):
        for _ in range(max(int(passes), 1)):
            _tick_sequence_campaign(campaign, ignore_window=True)

    def _subjects(self, campaign_id):
        return list(
            OutboundEmail.objects.filter(campaign_id=campaign_id)
            .order_by("id")
            .values_list("subject", flat=True)
        )

    def _seconds_for(self, value, unit):
        unit = (unit or "days").lower()
        value = max(int(value or 0), 0)
        if unit == "minutes":
            return value * 60
        if unit == "hours":
            return value * 3600
        if unit == "weeks":
            return value * 604800
        if unit == "months":
            return value * 2592000
        return value * 86400

    def _make_email(self, campaign, subject, name=None):
        return SequenceNode.objects.create(
            campaign=campaign,
            node_type=SequenceNode.TYPE_EMAIL,
            name=name or subject,
            subject=subject,
            body_html=f"<p>{subject.lower()}</p>",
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

    def _make_delay(self, campaign, value, unit, name):
        return SequenceNode.objects.create(
            campaign=campaign,
            node_type=SequenceNode.TYPE_DELAY,
            name=name,
            subject="",
            body_html="",
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=value,
            delay_unit=unit,
            condition_type=SequenceNode.CONDITION_ALWAYS,
            pos_x=0,
            pos_y=0,
        )

    def _make_condition(self, campaign, condition_type, name):
        return SequenceNode.objects.create(
            campaign=campaign,
            node_type=SequenceNode.TYPE_CONDITION,
            name=name,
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

    def _build_linear_chain(self, campaign, prefix, email_count, delay_specs):
        emails = []
        delays = []
        for idx in range(email_count):
            email_node = self._make_email(campaign, f"{prefix}-E{idx + 1}", name=f"E{idx + 1}")
            emails.append(email_node)
            if idx < email_count - 1:
                spec = delay_specs[idx] if idx < len(delay_specs) else None
                if spec is None:
                    continue
                delay_value, delay_unit = spec
                delay_node = self._make_delay(campaign, delay_value, delay_unit, name=f"D{idx + 1}")
                delays.append(delay_node)
                email_node.next_node = delay_node.id
                email_node.save(update_fields=["next_node"])
        for idx, delay_node in enumerate(delays):
            delay_node.next_node = emails[idx + 1].id
            delay_node.save(update_fields=["next_node"])
        for idx in range(email_count - 1):
            if not emails[idx].next_node:
                emails[idx].next_node = emails[idx + 1].id
                emails[idx].save(update_fields=["next_node"])
        campaign.start_node = emails[0].id
        campaign.save(update_fields=["start_node", "updated_at"])
        return emails, delays

    def _run_linear_chain_case(self, sender_email, name_prefix, email_count, delay_specs):
        campaign = self._mk_campaign(sender_email, name_prefix)
        emails, delays = self._build_linear_chain(campaign, name_prefix, email_count, delay_specs)
        recipient = self._add_recipient(campaign, self._mk_contact(name_prefix), emails[0].id)
        self._enqueue(campaign, recipient, emails[0], "send")

        delta_checks = []
        with ExitStack() as stack:
            stack.enter_context(patch("dashboard.views._send_email_message"))
            stack.enter_context(patch("dashboard.views._smtp_sequence_ready", return_value=True))
            stack.enter_context(patch("dashboard.views._campaign_send_window_is_open", return_value=True))

            _tick_sequence_campaign(campaign, ignore_window=True)

            for idx, delay_node in enumerate(delays):
                recipient.refresh_from_db()
                pending = EmailSequenceQueue.objects.filter(
                    campaign=campaign,
                    status=EmailSequenceQueue.STATUS_PENDING,
                ).order_by("id").first()
                if not pending:
                    delta_checks.append((idx + 1, False, None, delay_node.id))
                    break
                expected = self._seconds_for(delay_specs[idx][0], delay_specs[idx][1])
                observed = (pending.due_at - recipient.last_sent_at).total_seconds() if recipient.last_sent_at else None
                ok = observed is not None and abs(observed - expected) <= 5
                delta_checks.append((idx + 1, ok, observed, expected))
                self._force_due(campaign)
                _tick_sequence_campaign(campaign, ignore_window=True)

            for _ in range(email_count + len(delays) + 4):
                if not EmailSequenceQueue.objects.filter(campaign=campaign, status=EmailSequenceQueue.STATUS_PENDING).exists():
                    break
                self._force_due(campaign)
                _tick_sequence_campaign(campaign, ignore_window=True)

        subjects = self._subjects(campaign.id)
        all_ok = len(subjects) == email_count and subjects[0] == f"{name_prefix}-E1" and subjects[-1] == f"{name_prefix}-E{email_count}"
        all_ok = all_ok and all(item[1] for item in delta_checks)
        return campaign.id, all_ok, subjects, delta_checks

    def _run_tracking_chain_case(self, sender_email, name_prefix, condition_type, flag_attr):
        campaign = self._mk_campaign(sender_email, name_prefix)
        e1 = self._make_email(campaign, f"{name_prefix}-E1", name="E1")
        d1 = self._make_delay(campaign, 1, "minutes", name="D1")
        e2 = self._make_email(campaign, f"{name_prefix}-E2", name="E2")
        d2 = self._make_delay(campaign, 1, "minutes", name="D2")
        condition = self._make_condition(campaign, condition_type, name="C1")
        yes_node = self._make_email(campaign, f"{name_prefix}-YES", name="YES")
        d3 = self._make_delay(campaign, 1, "minutes", name="D3")
        e3 = self._make_email(campaign, f"{name_prefix}-E3", name="E3")
        e4 = self._make_email(campaign, f"{name_prefix}-E4", name="E4")
        no_node = self._make_email(campaign, f"{name_prefix}-NO", name="NO")

        e1.next_node = d1.id
        d1.next_node = e2.id
        e2.next_node = d2.id
        d2.next_node = condition.id
        condition.true_node = yes_node.id
        condition.false_node = no_node.id
        yes_node.next_node = d3.id
        d3.next_node = e3.id
        e3.next_node = e4.id
        e1.save(update_fields=["next_node"])
        d1.save(update_fields=["next_node"])
        e2.save(update_fields=["next_node"])
        d2.save(update_fields=["next_node"])
        condition.save(update_fields=["true_node", "false_node"])
        yes_node.save(update_fields=["next_node"])
        d3.save(update_fields=["next_node"])
        e3.save(update_fields=["next_node"])
        e4.save(update_fields=["next_node"])
        campaign.start_node = e1.id
        campaign.save(update_fields=["start_node", "updated_at"])

        recipient = self._add_recipient(campaign, self._mk_contact(name_prefix), e1.id)
        self._enqueue(campaign, recipient, e1, "send")

        with ExitStack() as stack:
            stack.enter_context(patch("dashboard.views._send_email_message"))
            stack.enter_context(patch("dashboard.views._smtp_sequence_ready", return_value=True))
            stack.enter_context(patch("dashboard.views._campaign_send_window_is_open", return_value=True))

            _tick_sequence_campaign(campaign, ignore_window=True)
            self._force_due(campaign)
            _tick_sequence_campaign(campaign, ignore_window=True)

            setattr(recipient, flag_attr, True)
            if flag_attr == "has_opened":
                recipient.opened_at = timezone.now()
                recipient.save(update_fields=["has_opened", "opened_at", "updated_at"])
            else:
                recipient.clicked_at = timezone.now()
                recipient.save(update_fields=["has_clicked", "clicked_at", "updated_at"])

            self._force_due(campaign)
            _tick_sequence_campaign(campaign, ignore_window=True)
            self._force_due(campaign)
            _tick_sequence_campaign(campaign, ignore_window=True)
            self._force_due(campaign)
            _tick_sequence_campaign(campaign, ignore_window=True)

        subjects = self._subjects(campaign.id)
        expected_yes = f"{name_prefix}-YES"
        expected_no = f"{name_prefix}-NO"
        ok = expected_yes in subjects and expected_no not in subjects and subjects[:4] == [
            f"{name_prefix}-E1",
            f"{name_prefix}-E2",
            expected_yes,
            f"{name_prefix}-E3",
        ]
        return campaign.id, ok, subjects

    def _run_stop_case(self, sender_email, name_prefix, stop_field, flag_attr):
        campaign = self._mk_campaign(sender_email, name_prefix, **{stop_field: True})
        e1 = self._make_email(campaign, f"{name_prefix}-E1", name="E1")
        d1 = self._make_delay(campaign, 1, "minutes", name="D1")
        e2 = self._make_email(campaign, f"{name_prefix}-E2", name="E2")
        d2 = self._make_delay(campaign, 1, "minutes", name="D2")
        e3 = self._make_email(campaign, f"{name_prefix}-E3", name="E3")

        e1.next_node = d1.id
        d1.next_node = e2.id
        e2.next_node = d2.id
        d2.next_node = e3.id
        e1.save(update_fields=["next_node"])
        d1.save(update_fields=["next_node"])
        e2.save(update_fields=["next_node"])
        d2.save(update_fields=["next_node"])
        e3.save(update_fields=["next_node"])
        campaign.start_node = e1.id
        campaign.save(update_fields=["start_node", "updated_at"])

        recipient = self._add_recipient(campaign, self._mk_contact(name_prefix), e1.id)
        self._enqueue(campaign, recipient, e1, "send")

        with ExitStack() as stack:
            stack.enter_context(patch("dashboard.views._send_email_message"))
            stack.enter_context(patch("dashboard.views._smtp_sequence_ready", return_value=True))
            stack.enter_context(patch("dashboard.views._campaign_send_window_is_open", return_value=True))

            _tick_sequence_campaign(campaign, ignore_window=True)
            setattr(recipient, flag_attr, True)
            if flag_attr == "has_opened":
                recipient.opened_at = timezone.now()
                recipient.save(update_fields=["has_opened", "opened_at", "updated_at"])
            else:
                recipient.clicked_at = timezone.now()
                recipient.save(update_fields=["has_clicked", "clicked_at", "updated_at"])
            self._force_due(campaign)
            _tick_sequence_campaign(campaign, ignore_window=True)

        subjects = self._subjects(campaign.id)
        ok = subjects == [f"{name_prefix}-E1"]
        return campaign.id, ok, subjects

    def _run_branch_heavy_case(self, sender_email, name_prefix, take_yes_path):
        campaign = self._mk_campaign(sender_email, name_prefix)
        e1 = self._make_email(campaign, f"{name_prefix}-E1", name="E1")
        d1 = self._make_delay(campaign, 1, "minutes", name="D1")
        c1 = self._make_condition(campaign, SequenceNode.CONDITION_OPENED, name="C1")
        e2 = self._make_email(campaign, f"{name_prefix}-E2", name="E2")
        e3 = self._make_email(campaign, f"{name_prefix}-E3", name="E3")
        d2 = self._make_delay(campaign, 1, "minutes", name="D2")
        c2 = self._make_condition(campaign, SequenceNode.CONDITION_CLICKED, name="C2")
        e4 = self._make_email(campaign, f"{name_prefix}-E4", name="E4")
        e5 = self._make_email(campaign, f"{name_prefix}-E5", name="E5")
        e6 = self._make_email(campaign, f"{name_prefix}-E6", name="E6")

        e1.next_node = d1.id
        d1.next_node = c1.id
        c1.true_node = e2.id
        c1.false_node = e3.id
        e2.next_node = d2.id
        d2.next_node = c2.id
        c2.true_node = e4.id
        c2.false_node = e5.id
        e3.next_node = e6.id
        e4.next_node = e6.id
        e5.next_node = e6.id

        e1.save(update_fields=["next_node"])
        d1.save(update_fields=["next_node"])
        c1.save(update_fields=["true_node", "false_node"])
        e2.save(update_fields=["next_node"])
        d2.save(update_fields=["next_node"])
        c2.save(update_fields=["true_node", "false_node"])
        e3.save(update_fields=["next_node"])
        e4.save(update_fields=["next_node"])
        e5.save(update_fields=["next_node"])
        e6.save(update_fields=["next_node"])
        campaign.start_node = e1.id
        campaign.save(update_fields=["start_node", "updated_at"])

        recipient = self._add_recipient(campaign, self._mk_contact(name_prefix), e1.id)
        self._enqueue(campaign, recipient, e1, "send")

        with ExitStack() as stack:
            stack.enter_context(patch("dashboard.views._send_email_message"))
            stack.enter_context(patch("dashboard.views._smtp_sequence_ready", return_value=True))
            stack.enter_context(patch("dashboard.views._campaign_send_window_is_open", return_value=True))

            _tick_sequence_campaign(campaign, ignore_window=True)
            if take_yes_path:
                recipient.has_opened = True
                recipient.opened_at = timezone.now()
                recipient.has_clicked = True
                recipient.clicked_at = timezone.now()
                recipient.save(update_fields=["has_opened", "opened_at", "has_clicked", "clicked_at", "updated_at"])
            self._force_due(campaign)
            _tick_sequence_campaign(campaign, ignore_window=True)
            self._force_due(campaign)
            _tick_sequence_campaign(campaign, ignore_window=True)
            self._force_due(campaign)
            _tick_sequence_campaign(campaign, ignore_window=True)

        subjects = self._subjects(campaign.id)
        if take_yes_path:
            ok = subjects[:4] == [f"{name_prefix}-E1", f"{name_prefix}-E2", f"{name_prefix}-E4", f"{name_prefix}-E6"]
            ok = ok and f"{name_prefix}-E3" not in subjects and f"{name_prefix}-E5" not in subjects
        else:
            ok = subjects[:2] == [f"{name_prefix}-E1", f"{name_prefix}-E3"] and f"{name_prefix}-E2" not in subjects
        return campaign.id, ok, subjects

    def handle(self, *args, **options):
        sender_email = "joshmakj2001@gmail.com"
        rows = []

        flat_specs = [None] * 19
        mixed_specs = [
            (1, "minutes"),
            (2, "hours"),
            (3, "days"),
            (4, "minutes"),
            (1, "hours"),
            (2, "days"),
            (5, "minutes"),
            (1, "weeks"),
            (2, "hours"),
            (3, "minutes"),
            (4, "days"),
            (1, "months"),
            (6, "minutes"),
            (7, "hours"),
            (8, "days"),
            (9, "minutes"),
            (10, "hours"),
            (11, "days"),
            (12, "minutes"),
        ]

        cid1, ok1, subjects1, checks1 = self._run_linear_chain_case(sender_email, "QA_LONG_FLAT", 20, flat_specs)
        rows.append(("flat_20_email_chain", cid1, ok1, subjects1, checks1))

        cid2, ok2, subjects2, checks2 = self._run_linear_chain_case(sender_email, "QA_LONG_MIXED", 20, mixed_specs)
        rows.append(("mixed_delay_20_email_chain", cid2, ok2, subjects2, checks2))

        cid3, ok3, subjects3 = self._run_tracking_chain_case(sender_email, "QA_TRACK_OPEN", SequenceNode.CONDITION_OPENED, "has_opened")
        rows.append(("tracking_open_chain", cid3, ok3, subjects3, []))

        cid4, ok4, subjects4 = self._run_tracking_chain_case(sender_email, "QA_TRACK_CLICK", SequenceNode.CONDITION_CLICKED, "has_clicked")
        rows.append(("tracking_click_chain", cid4, ok4, subjects4, []))

        cid5, ok5, subjects5 = self._run_stop_case(sender_email, "QA_STOP_OPEN", "stop_on_open", "has_opened")
        rows.append(("stop_on_open", cid5, ok5, subjects5, []))

        cid6, ok6, subjects6 = self._run_stop_case(sender_email, "QA_STOP_CLICK", "stop_on_click", "has_clicked")
        rows.append(("stop_on_click", cid6, ok6, subjects6, []))

        cid7, ok7, subjects7 = self._run_branch_heavy_case(sender_email, "QA_LEGACY_NO", take_yes_path=False)
        rows.append(("legacy_branch_heavy_NO", cid7, ok7, subjects7, []))

        cid8, ok8, subjects8 = self._run_branch_heavy_case(sender_email, "QA_LEGACY_YES", take_yes_path=True)
        rows.append(("legacy_branch_heavy_YES", cid8, ok8, subjects8, []))

        self.stdout.write("RESULTS_START")
        for name, cid, ok, subjects, checks in rows:
            self.stdout.write(f"{name}|CID={cid}|PASS={ok}|subjects={subjects}")
            if checks:
                for step_no, step_ok, observed, expected in checks[:25]:
                    self.stdout.write(f"  delay_step_{step_no}|PASS={step_ok}|observed={observed}|expected={expected}")
        self.stdout.write("RESULTS_END")
