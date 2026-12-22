"""
Every review recorded before 0.2.0 becomes a completed one-object review,
so status, history and reports read old and new reviews the same way.
Decisions map one to one: Confirmed becomes Approve, Issues found becomes
Issue found, Corrected stays.
"""
from django.db import migrations

BATCH = 1000

DECISIONS = {'confirmed': 'approve', 'issues': 'issue'}
REVERSE = {new: old for old, new in DECISIONS.items()}


def forward(apps, schema_editor):
    Review = apps.get_model('netbox_reviews', 'Review')
    ReviewItem = apps.get_model('netbox_reviews', 'ReviewItem')
    ReviewEvent = apps.get_model('netbox_reviews', 'ReviewEvent')

    items = ReviewItem.objects.filter(review__isnull=True).select_related('policy').order_by('pk')
    while batch := list(items[:BATCH]):
        for item in batch:
            item.decision = DECISIONS.get(item.decision, item.decision)
            if item.decision in ('issue',):
                # Findings recorded before follow-ups existed are left closed.
                item.follow_up = 'none'
            review = Review.objects.create(
                policy=item.policy,
                name=f'{item.policy.name}: {item.object_repr}'[:200],
                bundle_key=f'object:{item.object_id}',
                bundle_type_id=item.object_type_id,
                bundle_id=item.object_id,
                bundle_repr=item.object_repr,
                status='completed',
                due_date=item.decided_at.date(),
                data_as_of=item.decided_at,
                opened_by=item.decided_by_name,
                completed_at=item.decided_at,
                completed_by=item.decided_by_name,
                checklist=[check['check'] for check in item.checks or ()],
            )
            item.review = review
            item.save(update_fields=('review', 'decision', 'follow_up'))
            ReviewEvent.objects.create(
                review=review, item=item, time=item.decided_at, actor_name=item.decided_by_name,
                action='imported', detail=f'{item.object_repr}: {item.decision}',
            )


def backward(apps, schema_editor):
    Review = apps.get_model('netbox_reviews', 'Review')
    ReviewItem = apps.get_model('netbox_reviews', 'ReviewItem')
    for old, new in REVERSE.items():
        ReviewItem.objects.filter(decision=old).update(decision=new)
    ReviewItem.objects.update(review=None)
    Review.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_reviews', '0005_review_rounds'),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
