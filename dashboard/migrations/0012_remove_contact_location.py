from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0011_contact_location"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="contact",
            name="location",
        ),
    ]
