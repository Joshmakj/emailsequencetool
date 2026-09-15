from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0015_sequence_nodes_graph"),
    ]

    operations = [
        migrations.AddField(
            model_name="sequencenode",
            name="name",
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name="sequencenode",
            name="pos_x",
            field=models.IntegerField(default=0),
        ),
        migrations.AddField(
            model_name="sequencenode",
            name="pos_y",
            field=models.IntegerField(default=0),
        ),
    ]
