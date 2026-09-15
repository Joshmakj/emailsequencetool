from django.contrib.auth.models import User
from django.test import Client, TestCase

from dashboard.models import Contact, EmailSequenceCampaign, EmailSequenceRecipient, SequenceNode


class SequenceRecipientSaveTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='testuser', password='testpass')
        self.client = Client()
        self.client.login(username='testuser', password='testpass')

        self.contact_one = Contact.objects.create(email='one@example.test', first_name='One')
        self.contact_two = Contact.objects.create(email='two@example.test', first_name='Two')
        self.campaign = EmailSequenceCampaign.objects.create(
            template_key='sequence_builder_graph',
            sender_name='Test Sequence',
            sender_email='sender@example.test',
            schedule_type=EmailSequenceCampaign.SCHEDULE_NOW,
            daily_limit=100,
            include_unsubscribe=True,
            select_mode=EmailSequenceCampaign.SELECT_MODE_SELECTED,
            status=EmailSequenceCampaign.STATUS_DRAFT,
            advanced_mode=True,
            preferred_send_hour=10,
            preferred_send_minute=0,
        )
        self.start_node = SequenceNode.objects.create(
            campaign=self.campaign,
            node_type=SequenceNode.TYPE_EMAIL,
            name='Start',
            subject='Hello',
            body_html='<p>Hello</p>',
            next_node=None,
            true_node=None,
            false_node=None,
            delay_days=0,
            delay_value=0,
            delay_unit='days',
            condition_type=SequenceNode.CONDITION_ALWAYS,
            pos_x=0,
            pos_y=0,
        )
        self.campaign.start_node = self.start_node.id
        self.campaign.save(update_fields=['start_node', 'updated_at'])
        EmailSequenceRecipient.objects.create(
            campaign=self.campaign,
            contact=self.contact_one,
            status=EmailSequenceRecipient.STATUS_PENDING,
            current_step=0,
            current_node=self.start_node.id,
        )
        EmailSequenceRecipient.objects.create(
            campaign=self.campaign,
            contact=self.contact_two,
            status=EmailSequenceRecipient.STATUS_PENDING,
            current_step=0,
            current_node=self.start_node.id,
        )

    def test_graph_load_returns_selected_contacts(self):
        response = self.client.get(f'/marketing-email/sequence/graph/load/?campaign_id={self.campaign.id}')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertTrue(payload['ok'])
        self.assertEqual(sorted(payload['selected_ids']), sorted([str(self.contact_one.id), str(self.contact_two.id)]))

    def test_sequence_page_shows_save_contacts_button(self):
        response = self.client.get(f'/marketing-email/sequence/?campaign_id={self.campaign.id}')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Save')
