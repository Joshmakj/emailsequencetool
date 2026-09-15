from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("dashboard", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="contact",
            name="contact_type",
            field=models.CharField(
                choices=[("jobseeker", "Jobseeker"), ("recruiter", "Recruiter")],
                default="jobseeker",
                max_length=20,
            ),
        ),
    ]
