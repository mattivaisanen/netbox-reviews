from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("netbox_reviews", "0012_first_review_at"),
    ]

    operations = [
        migrations.AddField(
            model_name="review",
            name="submitted_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="review",
            name="submitted_by",
            field=models.CharField(blank=True, max_length=150),
        ),
    ]
