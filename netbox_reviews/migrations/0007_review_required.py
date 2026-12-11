"""Every review object now belongs to a review (filled in by 0006)."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_reviews', '0006_rounds_from_reviews'),
    ]

    operations = [
        migrations.AlterField(
            model_name='reviewitem',
            name='review',
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE, related_name='items', to='netbox_reviews.review',
            ),
        ),
    ]
