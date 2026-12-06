"""
Removes exceptions (accepted risks) and with them findings, which only
exceptions used.

Before the table goes, NetBox's own rows that point at exceptions are
removed, because NetBox pages fail on rows whose object type no longer
exists: notifications, subscriptions, bookmarks, changelog entries and the
"Exception expiring" notices. Event rules lose that event type.
"""
from django.db import IntegrityError, migrations, transaction

APP_LABEL = 'netbox_reviews'
MODEL = 'riskexception'
EXCEPTION_EXPIRING = 'netbox_reviews.exception_expiring'


def remove_exception_references(apps, schema_editor):
    ContentType = apps.get_model('contenttypes', 'ContentType')
    ObjectType = apps.get_model('core', 'ObjectType')
    Notification = apps.get_model('extras', 'Notification')
    EventRule = apps.get_model('extras', 'EventRule')

    Notification.objects.filter(event_type=EXCEPTION_EXPIRING).delete()
    for rule in EventRule.objects.filter(event_types__contains=[EXCEPTION_EXPIRING]):
        rule.event_types = [name for name in rule.event_types if name != EXCEPTION_EXPIRING]
        if rule.event_types:
            rule.save()
        else:
            rule.delete()

    content_type = ContentType.objects.filter(app_label=APP_LABEL, model=MODEL).first()
    if content_type is None:
        return

    # Rows that block deleting the object type (on_delete=PROTECT).
    for app_label, model, field in (
        ('extras', 'Notification', 'object_type'),
        ('extras', 'Subscription', 'object_type'),
        ('extras', 'Bookmark', 'object_type'),
        ('extras', 'CustomField', 'related_object_type'),
        ('core', 'ObjectChange', 'changed_object_type'),
        ('core', 'ObjectChange', 'related_object_type'),
    ):
        apps.get_model(app_label, model).objects.filter(**{field: content_type.pk}).delete()

    # The rest (journal entries, tags, search index, jobs, object type
    # assignments on custom fields and permissions) goes with the object
    # type. If another plugin still points at it, the type is left in place.
    try:
        with transaction.atomic():
            ObjectType.objects.filter(pk=content_type.pk).delete()
            content_type.delete()
    except IntegrityError:
        pass


class Migration(migrations.Migration):

    dependencies = [
        ('netbox_reviews', '0003_checklist'),
        # The oldest NetBox release supported (4.7.0), so its tables are known.
        ('core', '0026_populate_job_execution_time'),
        ('extras', '0144_customfield_status'),
        ('users', '0016_default_ordering_indexes'),
    ]

    operations = [
        migrations.RunPython(remove_exception_references, migrations.RunPython.noop),
        migrations.DeleteModel(name='RiskException'),
    ]
