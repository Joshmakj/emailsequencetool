import uuid

from django.db import models


class Contact(models.Model):
    TYPE_JOBSEEKER = "jobseeker"
    TYPE_RECRUITER = "recruiter"
    CONTACT_TYPE_CHOICES = [
        (TYPE_JOBSEEKER, "Jobseeker"),
        (TYPE_RECRUITER, "Recruiter"),
    ]

    first_name = models.CharField(max_length=100, blank=True)
    last_name = models.CharField(max_length=100, blank=True)
    email = models.EmailField(unique=True)
    contact_type = models.CharField(
        max_length=20,
        choices=CONTACT_TYPE_CHOICES,
        default=TYPE_JOBSEEKER,
    )
    phone = models.CharField(max_length=50, blank=True)
    city = models.CharField(max_length=120, blank=True)
    state = models.CharField(max_length=120, blank=True)
    company = models.CharField(max_length=200, blank=True)
    title = models.CharField(max_length=200, blank=True)
    is_unsubscribed = models.BooleanField(default=False)
    unsubscribed_at = models.DateTimeField(blank=True, null=True)
    is_bounced = models.BooleanField(default=False)
    bounced_at = models.DateTimeField(blank=True, null=True)
    bounce_reason = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return self.email


class OutboundEmail(models.Model):
    STATUS_DRAFT = "draft"
    STATUS_SAVED = "saved"
    STATUS_SENT = "sent"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_SAVED, "Saved"),
        (STATUS_SENT, "Sent"),
    ]

    to_emails = models.TextField()
    cc_emails = models.TextField(blank=True)
    bcc_emails = models.TextField(blank=True)
    subject = models.CharField(max_length=255, blank=True)
    body_html = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    is_archived = models.BooleanField(default=False)
    is_starred = models.BooleanField(default=False)
    campaign = models.ForeignKey(
        "EmailSequenceCampaign",
        on_delete=models.SET_NULL,
        related_name="outbound_emails",
        blank=True,
        null=True,
    )
    recipient = models.ForeignKey(
        "EmailSequenceRecipient",
        on_delete=models.SET_NULL,
        related_name="outbound_emails",
        blank=True,
        null=True,
    )
    step_number = models.PositiveIntegerField(blank=True, null=True)
    opened_once = models.BooleanField(default=False)
    clicked_once = models.BooleanField(default=False)
    open_count = models.PositiveIntegerField(default=0)
    click_count = models.PositiveIntegerField(default=0)
    last_opened_at = models.DateTimeField(blank=True, null=True)
    last_clicked_at = models.DateTimeField(blank=True, null=True)
    sent_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.subject or '(No subject)'} [{self.status}]"


class EmailTemplate(models.Model):
    name = models.CharField(max_length=150)
    subject = models.CharField(max_length=255, blank=True)
    body_html = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "-id"]

    def __str__(self):
        return self.name


class EmailSequenceCampaign(models.Model):
    STATUS_DRAFT = "draft"
    STATUS_SCHEDULED = "scheduled"
    STATUS_RUNNING = "running"
    STATUS_PAUSED = "paused"
    STATUS_COMPLETED = "completed"
    STATUS_CHOICES = [
        (STATUS_DRAFT, "Draft"),
        (STATUS_SCHEDULED, "Scheduled"),
        (STATUS_RUNNING, "Running"),
        (STATUS_PAUSED, "Paused"),
        (STATUS_COMPLETED, "Completed"),
    ]

    SELECT_MODE_ALL = "all"
    SELECT_MODE_SELECTED = "selected"
    SELECT_MODE_CHOICES = [
        (SELECT_MODE_ALL, "All contacts"),
        (SELECT_MODE_SELECTED, "Selected contacts"),
    ]

    SCHEDULE_NOW = "now"
    SCHEDULE_LATER = "later"
    SCHEDULE_CHOICES = [
        (SCHEDULE_NOW, "Start immediately"),
        (SCHEDULE_LATER, "Schedule for later"),
    ]

    template_key = models.CharField(max_length=50, default="blank")
    sender_name = models.CharField(max_length=120)
    sender_email = models.EmailField()
    schedule_type = models.CharField(max_length=20, choices=SCHEDULE_CHOICES, default=SCHEDULE_NOW)
    scheduled_at = models.DateTimeField(blank=True, null=True)
    daily_limit = models.PositiveIntegerField(default=120)
    include_unsubscribe = models.BooleanField(default=True)
    select_mode = models.CharField(max_length=20, choices=SELECT_MODE_CHOICES, default=SELECT_MODE_SELECTED)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    is_automation = models.BooleanField(default=False)
    trigger_type = models.CharField(max_length=30, default="user_signup")
    stop_on_reply = models.BooleanField(default=True)
    stop_on_open = models.BooleanField(default=False)
    stop_on_click = models.BooleanField(default=False)
    send_window_start = models.CharField(max_length=5, default="09:00")
    send_window_end = models.CharField(max_length=5, default="18:00")
    send_timezone = models.CharField(max_length=50, default="Asia/Kolkata")
    advanced_mode = models.BooleanField(default=False)
    weekdays_only = models.BooleanField(default=False)
    preferred_send_hour = models.PositiveIntegerField(default=10)
    preferred_send_minute = models.PositiveIntegerField(default=0)
    ab_test_sample_size = models.PositiveIntegerField(default=40)
    start_node = models.UUIDField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"Sequence #{self.id} [{self.status}]"


class EmailSequenceStep(models.Model):
    CONDITION_ALWAYS = "always"
    CONDITION_OPENED = "opened"
    CONDITION_NOT_OPENED = "not_opened"
    CONDITION_CLICKED = "clicked"
    CONDITION_NOT_CLICKED = "not_clicked"
    CONDITION_REPLIED = "replied"
    CONDITION_APPLIED = "applied"
    CONDITION_CHOICES = [
        (CONDITION_ALWAYS, "Always"),
        (CONDITION_OPENED, "Opened"),
        (CONDITION_NOT_OPENED, "Not opened"),
        (CONDITION_CLICKED, "Clicked"),
        (CONDITION_NOT_CLICKED, "Not clicked"),
        (CONDITION_REPLIED, "Replied"),
        (CONDITION_APPLIED, "Applied"),
    ]

    ACTION_NEXT = "next"
    ACTION_RESEND = "resend"
    ACTION_STOP = "stop"
    ACTION_CHOICES = [
        (ACTION_NEXT, "Next step"),
        (ACTION_RESEND, "Resend current step"),
        (ACTION_STOP, "Stop sequence"),
    ]

    campaign = models.ForeignKey(
        EmailSequenceCampaign,
        on_delete=models.CASCADE,
        related_name="steps",
    )
    step_number = models.PositiveIntegerField()
    delay_days = models.PositiveIntegerField(default=0)
    subject = models.CharField(max_length=255)
    body_html = models.TextField()
    condition_type = models.CharField(max_length=20, choices=CONDITION_CHOICES, default=CONDITION_ALWAYS)
    condition_wait_value = models.PositiveIntegerField(default=0)
    condition_wait_unit = models.CharField(max_length=10, default="days")
    on_true_action = models.CharField(max_length=10, choices=ACTION_CHOICES, default=ACTION_NEXT)
    on_false_action = models.CharField(max_length=10, choices=ACTION_CHOICES, default=ACTION_NEXT)
    max_resends = models.PositiveIntegerField(default=0)
    resend_delay_value = models.PositiveIntegerField(default=1)
    resend_delay_unit = models.CharField(max_length=10, default="days")
    ab_enabled = models.BooleanField(default=False)
    ab_winner_variant = models.CharField(max_length=8, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["step_number"]
        unique_together = [("campaign", "step_number")]

    def __str__(self):
        return f"Sequence {self.campaign_id} - Step {self.step_number}"


class EmailSequenceRecipient(models.Model):
    STATUS_PENDING = "pending"
    STATUS_SUPPRESSED = "suppressed"
    STATUS_SENT = "sent"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_SUPPRESSED, "Suppressed"),
        (STATUS_SENT, "Sent"),
    ]

    campaign = models.ForeignKey(
        EmailSequenceCampaign,
        on_delete=models.CASCADE,
        related_name="recipients",
    )
    contact = models.ForeignKey(Contact, on_delete=models.CASCADE, related_name="sequence_recipients")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    suppression_reason = models.CharField(max_length=80, blank=True)
    current_step = models.PositiveIntegerField(default=0)
    current_node = models.UUIDField(blank=True, null=True)
    next_send_at = models.DateTimeField(blank=True, null=True)
    last_sent_at = models.DateTimeField(blank=True, null=True)
    has_replied = models.BooleanField(default=False)
    replied_at = models.DateTimeField(blank=True, null=True)
    has_opened = models.BooleanField(default=False)
    opened_at = models.DateTimeField(blank=True, null=True)
    has_clicked = models.BooleanField(default=False)
    clicked_at = models.DateTimeField(blank=True, null=True)
    has_applied = models.BooleanField(default=False)
    applied_at = models.DateTimeField(blank=True, null=True)
    ab_bucket = models.CharField(max_length=8, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("campaign", "contact")]
        ordering = ["id"]

    def __str__(self):
        return f"Campaign {self.campaign_id} -> {self.contact.email} ({self.status})"


class SequenceNode(models.Model):
    TYPE_EMAIL = "email"
    TYPE_DELAY = "delay"
    TYPE_CONDITION = "condition"
    TYPE_END = "end"
    NODE_TYPE_CHOICES = [
        (TYPE_EMAIL, "Email"),
        (TYPE_DELAY, "Delay"),
        (TYPE_CONDITION, "Condition"),
        (TYPE_END, "End"),
    ]

    CONDITION_ALWAYS = "always"
    CONDITION_OPENED = "opened"
    CONDITION_NOT_OPENED = "not_opened"
    CONDITION_CLICKED = "clicked"
    CONDITION_NOT_CLICKED = "not_clicked"
    CONDITION_SENT = "sent"
    CONDITION_NOT_SENT = "not_sent"
    CONDITION_REPLIED = "replied"
    CONDITION_APPLIED = "applied"
    CONDITION_CHOICES = [
        (CONDITION_ALWAYS, "Always"),
        (CONDITION_OPENED, "Opened"),
        (CONDITION_NOT_OPENED, "Not opened"),
        (CONDITION_CLICKED, "Clicked"),
        (CONDITION_NOT_CLICKED, "Not clicked"),
        (CONDITION_SENT, "Sent"),
        (CONDITION_NOT_SENT, "Not sent"),
        (CONDITION_REPLIED, "Replied"),
        (CONDITION_APPLIED, "Applied"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    campaign = models.ForeignKey(EmailSequenceCampaign, on_delete=models.CASCADE, related_name="nodes")
    node_type = models.CharField(max_length=20, choices=NODE_TYPE_CHOICES)
    next_node = models.UUIDField(blank=True, null=True)
    true_node = models.UUIDField(blank=True, null=True)
    false_node = models.UUIDField(blank=True, null=True)
    name = models.CharField(max_length=120, blank=True)
    subject = models.TextField(blank=True)
    body_html = models.TextField(blank=True)
    delay_days = models.PositiveIntegerField(default=0)
    delay_value = models.PositiveIntegerField(default=0)
    delay_unit = models.CharField(max_length=10, default="days")
    condition_type = models.CharField(max_length=20, choices=CONDITION_CHOICES, default=CONDITION_ALWAYS)
    pos_x = models.IntegerField(default=0)
    pos_y = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["created_at"]

    def __str__(self):
        return f"Node {self.id} [{self.node_type}]"


class EmailSequenceStepVariant(models.Model):
    step = models.ForeignKey(EmailSequenceStep, on_delete=models.CASCADE, related_name="variants")
    variant_key = models.CharField(max_length=8, default="A")
    subject = models.CharField(max_length=255)
    body_html = models.TextField()
    weight = models.PositiveIntegerField(default=50)
    is_active = models.BooleanField(default=True)
    sent_count = models.PositiveIntegerField(default=0)
    open_count = models.PositiveIntegerField(default=0)
    click_count = models.PositiveIntegerField(default=0)
    reply_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("step", "variant_key")]
        ordering = ["step_id", "variant_key"]

    def __str__(self):
        return f"Step {self.step_id} Variant {self.variant_key}"


class EmailSequenceQueue(models.Model):
    TYPE_SEND = "send"
    TYPE_EVALUATE = "evaluate"
    TYPE_CHOICES = [
        (TYPE_SEND, "Send"),
        (TYPE_EVALUATE, "Evaluate condition"),
    ]

    STATUS_PENDING = "pending"
    STATUS_PROCESSING = "processing"
    STATUS_SENT = "sent"
    STATUS_DONE = "done"
    STATUS_SKIPPED = "skipped"
    STATUS_FAILED = "failed"
    STATUS_CANCELLED = "cancelled"
    STATUS_CHOICES = [
        (STATUS_PENDING, "Pending"),
        (STATUS_PROCESSING, "Processing"),
        (STATUS_SENT, "Sent"),
        (STATUS_DONE, "Done"),
        (STATUS_SKIPPED, "Skipped"),
        (STATUS_FAILED, "Failed"),
        (STATUS_CANCELLED, "Cancelled"),
    ]

    campaign = models.ForeignKey(EmailSequenceCampaign, on_delete=models.CASCADE, related_name="queue_items")
    recipient = models.ForeignKey(EmailSequenceRecipient, on_delete=models.CASCADE, related_name="queue_items")
    step_number = models.PositiveIntegerField()
    item_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default=TYPE_SEND)
    due_at = models.DateTimeField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_PENDING)
    resend_attempt = models.PositiveIntegerField(default=0)
    variant_key = models.CharField(max_length=8, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    error_message = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_at", "id"]
        indexes = [
            models.Index(fields=["campaign", "status", "due_at"]),
            models.Index(fields=["recipient", "status", "due_at"]),
        ]

    def __str__(self):
        return f"Queue {self.id} [{self.item_type}] step={self.step_number} status={self.status}"


class EmailSequenceEvent(models.Model):
    TYPE_SENT = "sent"
    TYPE_DELIVERED = "delivered"
    TYPE_OPENED = "opened"
    TYPE_CLICKED = "clicked"
    TYPE_REPLIED = "replied"
    TYPE_APPLIED = "applied"
    TYPE_BOUNCED = "bounced"
    TYPE_CHOICES = [
        (TYPE_SENT, "Sent"),
        (TYPE_DELIVERED, "Delivered"),
        (TYPE_OPENED, "Opened"),
        (TYPE_CLICKED, "Clicked"),
        (TYPE_REPLIED, "Replied"),
        (TYPE_APPLIED, "Applied"),
        (TYPE_BOUNCED, "Bounced"),
    ]

    campaign = models.ForeignKey(EmailSequenceCampaign, on_delete=models.CASCADE, related_name="events")
    recipient = models.ForeignKey(
        EmailSequenceRecipient,
        on_delete=models.SET_NULL,
        related_name="events",
        blank=True,
        null=True,
    )
    outbound_email = models.ForeignKey(
        OutboundEmail,
        on_delete=models.SET_NULL,
        related_name="sequence_events",
        blank=True,
        null=True,
    )
    step_number = models.PositiveIntegerField(blank=True, null=True)
    event_type = models.CharField(max_length=20, choices=TYPE_CHOICES)
    event_time = models.DateTimeField()
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-event_time", "-id"]
        indexes = [
            models.Index(fields=["campaign", "event_type", "event_time"]),
            models.Index(fields=["recipient", "event_type", "event_time"]),
        ]

    def __str__(self):
        return f"Event {self.event_type} campaign={self.campaign_id} recipient={self.recipient_id}"


class CRMCompany(models.Model):
    name = models.CharField(max_length=180, unique=True)
    domain = models.CharField(max_length=160, blank=True)
    industry = models.CharField(max_length=120, blank=True)
    company_size = models.CharField(max_length=80, blank=True)
    owner_name = models.CharField(max_length=120, blank=True)
    owner_email = models.EmailField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class CRMDeal(models.Model):
    STAGE_NEW = "new"
    STAGE_QUALIFIED = "qualified"
    STAGE_MEETING = "meeting"
    STAGE_PROPOSAL = "proposal"
    STAGE_NEGOTIATION = "negotiation"
    STAGE_WON = "won"
    STAGE_LOST = "lost"
    STAGE_CHOICES = [
        (STAGE_NEW, "New"),
        (STAGE_QUALIFIED, "Qualified"),
        (STAGE_MEETING, "Meeting"),
        (STAGE_PROPOSAL, "Proposal"),
        (STAGE_NEGOTIATION, "Negotiation"),
        (STAGE_WON, "Won"),
        (STAGE_LOST, "Lost"),
    ]

    STAGE_ORDER = [
        STAGE_NEW,
        STAGE_QUALIFIED,
        STAGE_MEETING,
        STAGE_PROPOSAL,
        STAGE_NEGOTIATION,
        STAGE_WON,
        STAGE_LOST,
    ]

    CURRENCY_CHOICES = [
        ("USD", "USD"),
        ("INR", "INR"),
        ("EUR", "EUR"),
        ("GBP", "GBP"),
    ]

    title = models.CharField(max_length=220)
    company = models.ForeignKey(
        CRMCompany,
        on_delete=models.SET_NULL,
        related_name="deals",
        blank=True,
        null=True,
    )
    contact = models.ForeignKey(
        Contact,
        on_delete=models.SET_NULL,
        related_name="crm_deals",
        blank=True,
        null=True,
    )
    stage = models.CharField(max_length=20, choices=STAGE_CHOICES, default=STAGE_NEW)
    amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=5, choices=CURRENCY_CHOICES, default="USD")
    probability = models.PositiveIntegerField(default=20)
    expected_close_date = models.DateField(blank=True, null=True)
    owner_name = models.CharField(max_length=120, blank=True)
    owner_email = models.EmailField(blank=True)
    source = models.CharField(max_length=120, blank=True)
    tags = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    last_activity_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]

    def __str__(self):
        return f"{self.title} ({self.get_stage_display()})"


class CRMDealNote(models.Model):
    deal = models.ForeignKey(CRMDeal, on_delete=models.CASCADE, related_name="notes")
    body = models.TextField()
    created_by = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Note for deal {self.deal_id}"


class CRMTask(models.Model):
    STATUS_OPEN = "open"
    STATUS_DONE = "done"
    STATUS_CHOICES = [
        (STATUS_OPEN, "Open"),
        (STATUS_DONE, "Done"),
    ]

    PRIORITY_LOW = "low"
    PRIORITY_MEDIUM = "medium"
    PRIORITY_HIGH = "high"
    PRIORITY_CHOICES = [
        (PRIORITY_LOW, "Low"),
        (PRIORITY_MEDIUM, "Medium"),
        (PRIORITY_HIGH, "High"),
    ]

    deal = models.ForeignKey(CRMDeal, on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField(max_length=220)
    due_date = models.DateField(blank=True, null=True)
    priority = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default=PRIORITY_MEDIUM)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default=STATUS_OPEN)
    created_by = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["status", "due_date", "-updated_at"]

    def __str__(self):
        return self.title
