from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0016_sequencenode_layout_fields"),
    ]

    operations = [
        migrations.AddField(
            model_name="sequencenode",
            name="delay_unit",
            field=models.CharField(default="days", max_length=10),
        ),
        migrations.AddField(
            model_name="sequencenode",
            name="delay_value",
            field=models.PositiveIntegerField(default=0),
        ),
    ]

