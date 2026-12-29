"""
Completed reviews get their submission date. Those with open follow-ups are
no longer completed: they wait until the last follow-up is closed. The
audit trail keeps the old completion and gets an entry about the change.
"""
from django.db import migrations
from django.db.models import F


def forward(apps, schema_editor):
    Review = apps.get_model('netbox_reviews', 'Review')
    ReviewEvent = apps.get_model('netbox_reviews', 'ReviewEvent')
    SentNotice = apps.get_model('netbox_reviews', 'SentNotice')

    completed = Review.objects.filter(status='completed')
    completed.update(submitted_at=F('completed_at'), submitted_by=F('completed_by'))

    waiting = list(completed.filter(items__follow_up='open').distinct().values_list('pk', flat=True))
    ReviewEvent.objects.bulk_create([
        ReviewEvent(
            review_id=pk, actor_name='system', action='status_changed',
            detail='Completed → Follow-ups open. The review is completed when all follow-ups are closed.',
        )
        for pk in waiting
    ], batch_size=1000)
    Review.objects.filter(pk__in=waiting).update(status='follow_up', completed_at=None, completed_by='')
    # Tell the escalation group again when they really are completed.
    SentNotice.objects.filter(key__in=[f'netbox_reviews.review_completed:{pk}' for pk in waiting]).delete()


def backward(apps, schema_editor):
    Review = apps.get_model('netbox_reviews', 'Review')
    Review.objects.filter(status='follow_up').update(
        status='completed', completed_at=F('submitted_at'), completed_by=F('submitted_by'),
    )


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_reviews', '0013_review_submitted'),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
