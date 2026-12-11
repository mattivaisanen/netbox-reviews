"""
Reviews become rounds: today's Review table becomes ReviewItem (one object
in one review) and a new Review table above it holds the round.

Django renames the content type with the model, so NetBox rows that
pointed at old reviews (change log, bookmarks, permissions) now point at
review objects, which is what they were.
"""
import django.db.models.deletion
import django.utils.timezone
import netbox.models.deletion
import netbox_reviews.models.reviews
from django.conf import settings
from django.db import migrations, models


OLD, NEW = 'netbox_reviews_review_', 'netbox_reviews_reviewitem_'

RENAME_INDEXES = '''
DO $$
DECLARE r record;
BEGIN
    FOR r IN SELECT indexname FROM pg_indexes
             WHERE tablename = 'netbox_reviews_reviewitem' AND starts_with(indexname, '{old}') LOOP
        EXECUTE format('ALTER INDEX %I RENAME TO %I', r.indexname,
                       left('{new}' || substr(r.indexname, length('{old}') + 1), 63));
    END LOOP;
    IF to_regclass('{old}id_seq') IS NOT NULL THEN
        EXECUTE 'ALTER SEQUENCE {old}id_seq RENAME TO {new}id_seq';
    END IF;
END $$;
'''


class Migration(migrations.Migration):

    dependencies = [
        ("contenttypes", "0002_remove_content_type_name"),
        ("netbox_reviews", "0004_remove_exceptions"),
        ("users", "0016_default_ordering_indexes"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RemoveIndex(model_name='review', name='netbox_revi_policy__f1099e_idx'),
        migrations.RenameModel('Review', 'ReviewItem'),
        # PostgreSQL keeps the old index and sequence names, which the new
        # Review table needs: give them the new table's name.
        migrations.RunSQL(RENAME_INDEXES.format(old=OLD, new=NEW), RENAME_INDEXES.format(old=NEW, new=OLD)),
        migrations.RenameField('reviewitem', 'result', 'decision'),
        migrations.RenameField('reviewitem', 'reviewed_by', 'decided_by'),
        migrations.RenameField('reviewitem', 'reviewer_name', 'decided_by_name'),
        migrations.RenameField('reviewitem', 'reviewed_at', 'decided_at'),
        migrations.CreateModel(
            name="ReviewEvent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False
                    ),
                ),
                ("time", models.DateTimeField(default=django.utils.timezone.now)),
                ("actor_name", models.CharField(blank=True, max_length=150)),
                ("action", models.CharField(max_length=30)),
                ("detail", models.TextField(blank=True)),
            ],
            options={
                "verbose_name": "review event",
                "verbose_name_plural": "review events",
                "ordering": ("time", "pk"),
            },
        ),
        migrations.AlterModelOptions(
            name="reviewitem",
            options={"ordering": ("review", "object_repr", "pk")},
        ),
        migrations.AddField(
            model_name="reviewitem",
            name="change_count",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="reviewitem",
            name="facts",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="reviewitem",
            name="follow_up",
            field=models.CharField(default="none", max_length=20),
        ),
        migrations.AddField(
            model_name="reviewitem",
            name="follow_up_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="reviewitem",
            name="follow_up_by",
            field=models.CharField(blank=True, max_length=150),
        ),
        migrations.AddField(
            model_name="reviewitem",
            name="follow_up_note",
            field=models.CharField(blank=True, max_length=500),
        ),
        migrations.AddField(
            model_name="reviewitem",
            name="scope_changed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="reviewitem",
            name="scope_state",
            field=models.CharField(default="in_scope", max_length=20),
        ),
        migrations.AddField(
            model_name="reviewpolicy",
            name="allow_bulk_approve",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="reviewpolicy",
            name="block_self_review",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="reviewpolicy",
            name="bundle_by",
            field=models.CharField(blank=True, default="object", max_length=100),
        ),
        migrations.AddField(
            model_name="reviewpolicy",
            name="columns",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="reviewpolicy",
            name="escalation_group",
            field=models.ForeignKey(
                blank=True,
                db_constraint=False,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="+",
                to="users.group",
            ),
        ),
        migrations.AddField(
            model_name="reviewpolicy",
            name="follow_up_days",
            field=models.PositiveIntegerField(default=30),
        ),
        migrations.AddField(
            model_name="reviewpolicy",
            name="reminder_days",
            field=models.JSONField(
                blank=True, default=netbox_reviews.models.reviews.default_reminder_days
            ),
        ),
        migrations.AddField(
            model_name="reviewpolicy",
            name="retired_statuses",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.AddField(
            model_name="reviewpolicy",
            name="review_days",
            field=models.PositiveIntegerField(default=30),
        ),
        migrations.AlterField(
            model_name="reviewitem",
            name="decided_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="reviewitem",
            name="decision",
            field=models.CharField(default="pending", max_length=20),
        ),
        migrations.AlterField(
            model_name="reviewitem",
            name="policy",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="items",
                to="netbox_reviews.reviewpolicy",
            ),
        ),
        migrations.CreateModel(
            name="Review",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True, primary_key=True, serialize=False
                    ),
                ),
                ("created", models.DateTimeField(auto_now_add=True, null=True)),
                ("last_updated", models.DateTimeField(auto_now=True, null=True)),
                ("name", models.CharField(max_length=200)),
                ("bundle_key", models.CharField(blank=True, max_length=100)),
                ("bundle_id", models.PositiveBigIntegerField(blank=True, null=True)),
                ("bundle_repr", models.CharField(blank=True, max_length=200)),
                ("status", models.CharField(default="open", max_length=20)),
                ("due_date", models.DateField()),
                ("data_as_of", models.DateTimeField(default=django.utils.timezone.now)),
                ("opened_by", models.CharField(blank=True, max_length=150)),
                ("completed_at", models.DateTimeField(blank=True, null=True)),
                ("completed_by", models.CharField(blank=True, max_length=150)),
                ("closing_comment", models.TextField(blank=True)),
                ("checklist", models.JSONField(blank=True, default=list)),
                ("instructions", models.TextField(blank=True)),
                ("imported_from", models.CharField(blank=True, max_length=100)),
                (
                    "bundle_type",
                    models.ForeignKey(
                        blank=True,
                        db_constraint=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="contenttypes.contenttype",
                    ),
                ),
                (
                    "owner",
                    models.ForeignKey(
                        blank=True,
                        db_constraint=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="users.owner",
                    ),
                ),
                (
                    "policy",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="reviews",
                        to="netbox_reviews.reviewpolicy",
                    ),
                ),
                (
                    "reviewer",
                    models.ForeignKey(
                        blank=True,
                        db_constraint=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
                (
                    "reviewer_group",
                    models.ForeignKey(
                        blank=True,
                        db_constraint=False,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="+",
                        to="users.group",
                    ),
                ),
            ],
            options={
                "verbose_name": "review",
                "verbose_name_plural": "reviews",
                "ordering": ("-created", "-pk"),
            },
            bases=(netbox.models.deletion.DeleteMixin, models.Model),
        ),
        migrations.AddField(
            model_name="reviewitem",
            name="review",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="items",
                to="netbox_reviews.review",
            ),
        ),
        migrations.AddIndex(
            model_name="reviewitem",
            index=models.Index(
                fields=["policy", "object_type", "object_id", "-decided_at"],
                name="netbox_revi_policy__9f8d12_idx",
            ),
        ),
        migrations.AddField(
            model_name="reviewevent",
            name="item",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="events",
                to="netbox_reviews.reviewitem",
            ),
        ),
        migrations.AddField(
            model_name="reviewevent",
            name="review",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="events",
                to="netbox_reviews.review",
            ),
        ),
        migrations.AddConstraint(
            model_name="review",
            constraint=models.UniqueConstraint(
                condition=models.Q(("status", "open")),
                fields=("policy", "bundle_key"),
                name="netbox_reviews_one_open_review",
            ),
        ),
    ]
