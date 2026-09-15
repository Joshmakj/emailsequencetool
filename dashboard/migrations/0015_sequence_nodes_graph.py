import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0014_emailsequencecampaign_ab_test_sample_size_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="emailsequencecampaign",
            name="start_node",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="emailsequencerecipient",
            name="current_node",
            field=models.UUIDField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name="SequenceNode",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("node_type", models.CharField(choices=[("email", "Email"), ("delay", "Delay"), ("condition", "Condition")], max_length=20)),
                ("next_node", models.UUIDField(blank=True, null=True)),
                ("true_node", models.UUIDField(blank=True, null=True)),
                ("false_node", models.UUIDField(blank=True, null=True)),
                ("subject", models.TextField(blank=True)),
                ("body_html", models.TextField(blank=True)),
                ("delay_days", models.PositiveIntegerField(default=0)),
                (
                    "condition_type",
                    models.CharField(
                        choices=[
                            ("always", "Always"),
                            ("opened", "Opened"),
                            ("not_opened", "Not opened"),
                            ("clicked", "Clicked"),
                            ("not_clicked", "Not clicked"),
                            ("replied", "Replied"),
                            ("applied", "Applied"),
                        ],
                        default="always",
                        max_length=20,
                    ),
                ),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "campaign",
                    models.ForeignKey(on_delete=models.deletion.CASCADE, related_name="nodes", to="dashboard.emailsequencecampaign"),
                ),
            ],
            options={"ordering": ["created_at"]},
        ),
    ]
