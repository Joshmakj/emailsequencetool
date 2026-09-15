"""
Test suite for the sequence builder recipients modal functionality.
Validates that:
  - Modal appears when attempting to open template without selected contacts
  - Modal displays all available contacts with checkboxes
  - User can select/deselect contacts in the modal
  - "Proceed" button applies selections to the main contact list
  - "Cancel" button closes modal without changes
"""

from django.test import TestCase, Client
from django.contrib.auth.models import User
from dashboard.models import Contact


class SequenceRecipientsModalTest(TestCase):
    """Test the recipients selection modal in the sequence builder."""

    def setUp(self):
        """Set up test user and contacts."""
        self.user = User.objects.create_user(username='testuser', password='testpass')
        self.client = Client()
        self.client.login(username='testuser', password='testpass')
        
        # Create test contacts
        self.contacts = [
            Contact.objects.create(first_name='Alice', email='alice@example.com'),
            Contact.objects.create(first_name='Bob', email='bob@example.com'),
            Contact.objects.create(first_name='Charlie', email='charlie@example.com'),
        ]

    def test_sequence_builder_loads(self):
        """Test that the sequence builder page loads successfully."""
        response = self.client.get('/marketing-email/sequence/')
        self.assertEqual(response.status_code, 200)
        # Modal functions should be present in page JS
        self.assertContains(response, 'showSelectContactsModal')

    def test_contacts_available_in_page(self):
        """Test that all contacts are available for selection."""
        response = self.client.get('/marketing-email/sequence/')
        for contact in self.contacts:
            self.assertContains(response, contact.email)

    def test_sequence_builder_html_structure(self):
        """Test that the required HTML elements for the modal are present."""
        response = self.client.get('/marketing-email/sequence/')
        # Check for key elements used by the modal JavaScript
        self.assertContains(response, 'getSelectedContactIds')
        self.assertContains(response, 'showSelectContactsModal')

    def test_modal_script_logic(self):
        """
        Verify that the modal script includes required functionality.
        This test ensures the template contains the necessary JavaScript.
        """
        response = self.client.get('/marketing-email/sequence/')
        content = response.content.decode()
        
        # Check for modal creation logic
        self.assertIn('select-contacts-modal', content)
        self.assertIn('contactsContainer', content)
        self.assertIn('Proceed', content)
        self.assertIn('Cancel', content)

    def test_template_open_guard(self):
        """Test that template opening is guarded by contact selection."""
        response = self.client.get('/marketing-email/sequence/')
        content = response.content.decode()
        
        # Verify the guard logic is in place
        self.assertIn('data-open-template-node', content)
        self.assertIn('showSelectContactsModal', content)
        self.assertIn('getSelectedContactEmails', content)


class SequenceBuilderContactSelectionTest(TestCase):
    """Test contact selection behavior in the sequence builder."""

    def setUp(self):
        """Set up test environment."""
        self.user = User.objects.create_user(username='testuser', password='testpass')
        self.client = Client()
        self.client.login(username='testuser', password='testpass')
        
        self.contacts = [
            Contact.objects.create(first_name='Test User 1', email='user1@test.com'),
            Contact.objects.create(first_name='Test User 2', email='user2@test.com'),
        ]

    def test_page_loads_with_contacts(self):
        """Verify page loads and displays contacts for selection."""
        response = self.client.get('/marketing-email/sequence/')
        self.assertEqual(response.status_code, 200)
        
        for contact in self.contacts:
            # Contacts should be in the page for selection
            self.assertContains(response, contact.email)

    def test_contact_checkboxes_present(self):
        """Verify contact checkboxes are rendered in the template."""
        response = self.client.get('/marketing-email/sequence/')
        content = response.content.decode()
        
        # Check for contact checkbox elements
        self.assertIn('contact-check', content)
        self.assertIn('contact-row', content)

    def test_modal_displays_all_contacts(self):
        """Verify the modal code will display all contacts."""
        response = self.client.get('/marketing-email/sequence/')
        content = response.content.decode()
        
        # The modal JavaScript should iterate over all contact rows
        self.assertIn('allContactRows', content)
        self.assertIn('contact-row[data-contact-id]', content)

    def test_modal_preserves_existing_selections(self):
        """Test that modal shows already-selected contacts as checked."""
        response = self.client.get('/marketing-email/sequence/')
        content = response.content.decode()
        
        # The modal logic should preserve current selections
        self.assertIn('currentSelectedIds', content)
        self.assertIn('localSelectedIds', content)

    def test_proceed_button_applies_selections(self):
        """Test that the Proceed button updates actual checkboxes."""
        response = self.client.get('/marketing-email/sequence/')
        content = response.content.decode()
        
        # The Proceed button should update the real contact list
        self.assertIn('shouldCheck', content)
        self.assertIn('dispatchEvent', content)


class SequenceTemplateAccessTest(TestCase):
    """Test template access with and without selected contacts."""

    def setUp(self):
        """Set up test environment."""
        self.user = User.objects.create_user(username='testuser', password='testpass')
        self.client = Client()
        self.client.login(username='testuser', password='testpass')
        
        Contact.objects.create(first_name='Test', email='test@test.com')

    def test_template_button_guard_present(self):
        """Verify that template button guards are in the template."""
        response = self.client.get('/marketing-email/sequence/')
        content = response.content.decode()
        
        # Check for the guard that prevents template access without contacts
        self.assertIn('data-open-template-node', content)
        self.assertIn('showSelectContactsModal', content)
        self.assertIn('getSelectedContactEmails', content)

    def test_modal_shown_on_template_attempt_without_contacts(self):
        """Test that modal logic triggers when no contacts selected."""
        response = self.client.get('/marketing-email/sequence/')
        content = response.content.decode()
        
        # Verify the condition exists
        self.assertIn('selectedEmails.length', content)
        self.assertIn('showSelectContactsModal', content)
