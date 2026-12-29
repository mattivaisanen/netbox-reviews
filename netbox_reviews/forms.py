from django import forms
from django.contrib.contenttypes.models import ContentType
from django.template.defaultfilters import filesizeformat
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.utils.translation import gettext_lazy as _

from netbox.forms import NetBoxModelBulkEditForm, NetBoxModelFilterSetForm, NetBoxModelForm
from users.models import Group, Owner, User
from utilities.forms.fields import (
    CommentField,
    ContentTypeChoiceField,
    ContentTypeMultipleChoiceField,
    DynamicModelChoiceField,
    DynamicModelMultipleChoiceField,
    TagFilterField,
)
from utilities.forms.rendering import FieldSet
from utilities.forms.widgets import DatePicker, DateTimePicker, HTMXSelect

from . import conditions
from .bundles import bundle_choices, default_bundle_by, reviews_each_group
from .choices import (
    AccountTypeChoices,
    CheckResultChoices,
    DecisionChoices,
    FollowUpChoices,
    ReviewStatusChoices,
    RoundStatusChoices,
    ScopeChoices,
    SourceKindChoices,
)
from .filters import reviewable_types
from .form_sections import FoldedFieldSet, FoldedFormMixin
from .models import DirectoryAccount, DirectoryGroup, DirectoryMembership, Review, ReviewItem, ReviewPolicy, Source
from .models.reviews import BUNDLE_ALL, BUNDLE_OBJECT
from .proof import CONTENT_TYPES, check_file, max_size
from .reports import visible
from .sources.config import missing_settings

# The setting began with Approve only, and its field keeps that name.
BULK_LABEL = _('Allow deciding several objects at once')
YES_NO = forms.Select(choices=(('', '---------'), ('true', _('Yes')), ('false', _('No'))))


#
# Small fields
#

class ChecklistWidget(forms.Widget):
    """
    A checklist edited as rows, the way a calendar event's tasks are: a text
    box per item, arrows to move it, a bin to remove it and an Add button
    (templates/netbox_reviews/widgets/checklist.html). Every row's text box
    has the field's name, so the browser sends the items in the listed order.
    """
    template_name = 'netbox_reviews/widgets/checklist.html'

    def format_value(self, value):
        return list(value) if isinstance(value, (list, tuple)) else []

    def value_from_datadict(self, data, files, name):
        return data.getlist(name) if hasattr(data, 'getlist') else data.get(name, [])

    def value_omitted_from_data(self, data, files, name):
        # A form with every row removed sends nothing: that is an empty
        # checklist, not "leave the checklist as it is".
        return False


class ChecklistField(forms.Field):
    """A list of texts from ChecklistWidget. Empty rows are dropped."""
    widget = ChecklistWidget

    def to_python(self, value):
        if isinstance(value, str):
            value = [value]
        return [item.strip() for item in value or () if item and item.strip()]


class ObjectFilterWidget(forms.Widget):
    """
    A policy's filter as rows of "include or exclude, a field, its values"
    with a live result, the way a calendar event's objects are selected
    (templates/netbox_reviews/widgets/object_filter.html). Its value is the
    filter as text. The form sets `model` and `user`.
    """
    template_name = 'netbox_reviews/widgets/object_filter.html'
    model = None
    user = None
    #: Rows sent without a value. They are shown again, and the form asks for the value.
    incomplete = ()
    #: The rows were made for another object type than the one sent.
    outdated = False

    def value_from_datadict(self, data, files, name):
        text = conditions.last_value(data, name)
        made_for = conditions.sent_type(data)
        if self.model is None or made_for is None:
            return text
        if made_for != str(ContentType.objects.get_for_model(self.model).pk):
            self.outdated = True
            return text
        rows = conditions.sent_rows(self.model, data)
        self.incomplete = [row for row in rows if not row.values]
        return conditions.join(rows, text)

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        if self.model is None:
            return context
        rows, rest = conditions.split(self.model, value, self.user)
        available = conditions.conditions_for(self.model)
        context.update({
            'model': self.model, 'object_type': ContentType.objects.get_for_model(self.model),
            'rows': [filter_row(self.model, available, row.mode, row.condition, row.values, self.user)
                     for row in [*rows, *self.incomplete]],
            'rest': rest,
        })
        return context


def filter_row(model, available, mode, condition=None, values=(), user=None):
    """What widgets/object_filter_row.html needs to draw one row. `available` is conditions_for(model)."""
    if condition is not None and not condition.param(mode):
        condition = None
    value_field = None
    if condition is not None:
        name = conditions.value_name(mode, condition.name)
        field = condition.form_field(user)
        field.widget.attrs['aria-label'] = condition.label
        # An ID of its own for every row, because two rows can have the same field.
        form = forms.Form(auto_id=f'id_{get_random_string(8)}_%s', initial={
            name: list(values) if condition.multiple and condition.kind != conditions.TEXT else ''.join(values[:1]),
        })
        form.fields[name] = field
        value_field = form[name]
    return {
        'mode': mode, 'condition': condition, 'value_field': value_field,
        'menu': conditions.menu(available, mode),
        'object_type': ContentType.objects.get_for_model(model),
    }


class TextListField(forms.CharField):
    """A list of texts typed with commas between them: "status, site, owner"."""

    def prepare_value(self, value):
        return ', '.join(str(item) for item in value) if isinstance(value, (list, tuple)) else value

    def to_python(self, value):
        value = super().to_python(value)
        return [item.strip() for item in value.split(',') if item.strip()]


class DayListField(TextListField):
    """A list of whole numbers of days: "14, 7, 3, 2, 1". Kept in falling order."""

    def to_python(self, value):
        items = super().to_python(value)
        try:
            days = sorted({int(item) for item in items}, reverse=True)
        except ValueError:
            raise forms.ValidationError(_('Enter whole numbers of days, separated by commas.'))
        if any(day < 0 for day in days):
            raise forms.ValidationError(_('The number of days cannot be negative.'))
        return days


class ProofInput(forms.FileInput):
    allow_multiple_selected = True

    def value_from_datadict(self, data, files, name):
        return files.getlist(name) if hasattr(files, 'getlist') else files.get(name)


class ProofField(forms.FileField):
    """One or more documents or screenshots."""
    widget = ProofInput

    def __init__(self, **kwargs):
        super().__init__(**{'label': _('Proof'), **kwargs})
        self.widget.attrs['accept'] = ','.join(CONTENT_TYPES)
        self.help_text = self.help_text or _(
            'Documents or screenshots that show what was checked. You can select several files. The maximum size '
            'of a file is {size}.'
        ).format(size=filesizeformat(max_size()))

    def clean(self, data, initial=None):
        if not data:
            if self.required:
                raise forms.ValidationError(_('Add a document or screenshot.'))
            return []
        uploads = [super(ProofField, self).clean(upload, initial) for upload in data]
        for upload in uploads:
            check_file(upload)
        return uploads


#
# Review policies
#

class ReviewPolicyForm(FoldedFormMixin, NetBoxModelForm):
    object_type = ContentTypeChoiceField(
        queryset=ContentType.objects.none(), label=_('Object type'),
        # Re-draws the form, so "One review per" lists this type's fields.
        widget=HTMXSelect(),
    )
    filter = forms.CharField(
        label=_('Objects'), required=False, max_length=1000, widget=ObjectFilterWidget(),
        error_messages={'max_length': _('Too many values are selected. Select a tag, role or other field that the '
                                        'objects have in common instead.')},
    )
    bundle_by = forms.ChoiceField(
        label=_('One review per'), required=False,
        help_text=_('How objects are grouped into reviews. Each review has its own reviewers and due date.'),
    )
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))
    escalation_group = DynamicModelChoiceField(
        queryset=Group.objects.all(), required=False, label=_('Escalation group'),
        help_text=_('This group is notified about overdue reviews, completed reviews and follow-ups that are '
                    'still open.'),
    )
    reminder_days = DayListField(
        label=_('Reminders (days before due)'), required=False, initial='14, 7, 3, 2, 1',
        help_text=_('The reviewers receive a reminder on each of these days if objects still need a decision or '
                    'required proof is missing.'),
    )
    columns = TextListField(
        label=_('Columns'), required=False,
        help_text=_('The object fields that are shown to reviewers and in reports, for example <code>status, '
                    'site, owner</code>. Leave blank to use the default fields of the object type.'),
    )
    retired_statuses = TextListField(
        label=_('Retired statuses'), required=False,
        help_text=_('When an object has one of these statuses, its follow-up for the decision Remove is '
                    'closed. For example, <code>decommissioning, offline</code>.'),
    )
    checklist = ChecklistField(
        label=_('Checklist'), required=False,
        help_text=_('The reviewer must answer each item with Pass, Fail or Not applicable.'),
    )
    instructions = CommentField(label=_('Instructions'), required=False)

    fieldsets = (
        FieldSet('name', 'object_type', 'filter', 'bundle_by', name=_('Policy')),
        FieldSet('interval_days', 'first_review_due', name=_('Schedule')),
        FieldSet('reviewer_group', 'checklist', 'require_proof', name=_('Review')),
        FoldedFieldSet(
            'description', 'control_reference', 'enabled', 'columns', 'instructions', 'tags',
            name=_('Additional Information'),
        ),
        FoldedFieldSet(
            'review_days', 'due_soon_days', 'reminder_days', 'escalation_group', 'allow_bulk_approve',
            'block_self_review', 'follow_up_days', 'retired_statuses',
            name=_('Reminders, Rules and Follow-up'),
        ),
    )

    class Meta:
        model = ReviewPolicy
        fields = (
            'name', 'description', 'control_reference', 'enabled', 'object_type', 'filter', 'bundle_by', 'columns',
            'interval_days', 'review_days', 'first_review_due', 'due_soon_days', 'reminder_days', 'reviewer_group',
            'escalation_group', 'allow_bulk_approve', 'block_self_review', 'checklist', 'require_proof',
            'instructions', 'follow_up_days', 'retired_statuses', 'tags',
        )
        widgets = {'first_review_due': DatePicker()}
        labels = {'allow_bulk_approve': BULK_LABEL}
        help_texts = {
            'allow_bulk_approve': _('Reviewers can save one decision for all selected objects at the same time. '
                                    'Checklist items are still answered for each object.'),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['object_type'].queryset = reviewable_types()
        model = self._chosen_model()
        self._setup_filter(model)
        if model is None:
            self.fields['bundle_by'].choices = [
                (BUNDLE_OBJECT, _('Object (each object separately)')), (BUNDLE_ALL, _('Policy (all objects together)')),
            ]
            # Disabled fields are not sent when the form is redrawn, so the
            # object type picked then gets its own default below.
            self.fields['bundle_by'].widget.attrs['disabled'] = True
            self.fields['bundle_by'].help_text = _('Select an object type first.')
            return
        self.fields['bundle_by'].choices = bundle_choices(model)
        if not self.instance.pk and not self.is_bound:
            # Also when the type was changed and the new one lacks the picked field.
            picked = (kwargs.get('initial') or {}).get('bundle_by')
            if picked not in dict(self.fields['bundle_by'].choices):
                self.initial['bundle_by'] = default_bundle_by(model)

    def _setup_filter(self, model):
        """Give the Objects field what it needs to show the filter as rows."""
        widget = self.fields['filter'].widget
        # Set by the edit view. Rows show only what this user may view.
        widget.model, widget.user = model, getattr(self.instance, '_editor', None)
        if not self.is_bound and conditions.sent_type(self.initial) is not None:
            # Redrawn after the object type was changed: read the rows as they were sent.
            self.initial['filter'] = widget.value_from_datadict(self.initial, None, 'filter')

    def clean_filter(self):
        value, widget = self.cleaned_data['filter'], self.fields['filter'].widget
        if widget.outdated:
            raise forms.ValidationError(_('The object type was changed. Check the objects and save again.'))
        if widget.incomplete:
            raise forms.ValidationError(_('Select a value for {fields}, or remove the row.').format(
                fields=', '.join(row.condition.label for row in widget.incomplete),
            ))
        # Saving a policy for another reason does not rewrite its filter, even
        # where the rows would write the same filter in another way.
        saved = self.instance.filter
        if widget.model and saved and self.instance.object_type.model_class() is widget.model \
                and conditions.same_filter(widget.model, value, saved, widget.user):
            return saved
        return value

    def _chosen_model(self):
        """The model of the object type picked in the form (or saved on the policy)."""
        value = self.data.get('object_type') or self.initial.get('object_type') or self.instance.object_type_id
        if isinstance(value, ContentType):
            return value.model_class()
        content_type = ContentType.objects.filter(pk=value).first() if str(value or '').isdigit() else None
        return content_type.model_class() if content_type else None


class ReviewPolicyFilterForm(NetBoxModelFilterSetForm):
    model = ReviewPolicy
    fieldsets = (FieldSet('q', 'filter_id', 'tag', 'object_type_id', 'reviewer_group_id', 'enabled'),)
    object_type_id = ContentTypeMultipleChoiceField(
        queryset=ContentType.objects.none(), required=False, label=_('Object type'),
    )
    reviewer_group_id = DynamicModelMultipleChoiceField(
        queryset=Group.objects.all(), required=False, label=_('Reviewer group'),
    )
    enabled = forms.NullBooleanField(required=False, label=_('Enabled'), widget=YES_NO)
    tag = TagFilterField(model)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['object_type_id'].queryset = reviewable_types()


class ReviewPolicyBulkEditForm(NetBoxModelBulkEditForm):
    model = ReviewPolicy
    enabled = forms.NullBooleanField(required=False, label=_('Enabled'), widget=YES_NO)
    interval_days = forms.IntegerField(required=False, min_value=1, label=_('Interval (days)'))
    review_days = forms.IntegerField(required=False, min_value=1, label=_('Time to review (days)'))
    due_soon_days = forms.IntegerField(required=False, min_value=0, label=_('Due soon (days)'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))
    escalation_group = DynamicModelChoiceField(
        queryset=Group.objects.all(), required=False, label=_('Escalation group'),
    )
    allow_bulk_approve = forms.NullBooleanField(required=False, label=BULK_LABEL,
                                                widget=YES_NO)
    require_proof = forms.NullBooleanField(required=False, label=_('Require proof'), widget=YES_NO)

    fieldsets = (FieldSet(
        'enabled', 'interval_days', 'review_days', 'due_soon_days', 'reviewer_group', 'escalation_group',
        'allow_bulk_approve', 'require_proof',
    ),)
    nullable_fields = ('reviewer_group', 'escalation_group')


#
# Reviews
#

class OpenReviewForm(forms.Form):
    """Open a review by hand, from the policy's page."""
    bundle = forms.ChoiceField(label=_('Objects'))
    due_date = forms.DateField(label=_('Due date'), widget=DatePicker())
    name = forms.CharField(label=_('Name'), max_length=200, required=False,
                           help_text=_('Leave blank to use the name of the policy and the reviewed objects, '
                                       'with the month.'))

    def __init__(self, bundles, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['bundle'].choices = bundles


class ReviewEditForm(forms.Form):
    """What may change on an open review: its name, due date and reviewers."""
    name = forms.CharField(label=_('Name'), max_length=200)
    due_date = forms.DateField(label=_('Due date'), widget=DatePicker())
    reviewer = DynamicModelChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))
    owner = DynamicModelChoiceField(queryset=Owner.objects.all(), required=False, label=_('Owner'))
    require_proof = forms.BooleanField(
        required=False, label=_('Require proof'),
        help_text=_('The review cannot be completed until a document or screenshot is added as proof.'),
    )

    def __init__(self, review, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Whoever may edit the review may not waive what its policy asks for.
        if review.require_proof and review.policy.require_proof:
            self.fields['require_proof'].disabled = True
            self.fields['require_proof'].help_text = _('Required by the review policy.')
            self.initial['require_proof'] = True


class ChecklistForm(forms.Form):
    """One object's checklist answers, and the version of the decision that the reviewer saw."""
    version = forms.CharField(widget=forms.HiddenInput(), required=False)

    def __init__(self, checklist, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.check_names = []
        for index, item in enumerate(checklist):
            name = f'check_{index}'
            self.fields[name] = forms.ChoiceField(
                choices=CheckResultChoices, label=item, widget=forms.RadioSelect(attrs={'class': 'btn-check'}),
            )
            self.check_names.append(name)

    @property
    def check_fields(self):
        return [self[name] for name in self.check_names]

    @property
    def check_answers(self):
        """The answers in checklist order, for recording.decide()."""
        return [self.cleaned_data[name] for name in self.check_names]


class DecisionForm(ChecklistForm):
    """One object's checklist answers and decision ("Submit and Next")."""
    decision = forms.ChoiceField(
        choices=[(value, label) for value, label in DecisionChoices if value != DecisionChoices.PENDING],
        widget=forms.RadioSelect(attrs={'class': 'btn-check'}), label=_('Decision'),
    )
    comment = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3}), required=False, label=_('Comment'),
        help_text=_('A comment is required for all decisions except Approve.'),
    )

    def clean(self):
        data = super().clean()
        decision = data.get('decision')
        if decision and decision != DecisionChoices.APPROVE and not (data.get('comment') or '').strip():
            self.add_error('comment', _('Describe what was corrected, what the issue is, or why the object '
                                        'should be removed.'))
        failed = any(data.get(name) == CheckResultChoices.FAIL for name in self.check_names)
        if decision == DecisionChoices.APPROVE and failed:
            self.add_error('decision', _('You cannot select Approve because a checklist item failed.'))
        return data


class DecisionRowForm(DecisionForm):
    """One row of the table where several objects are reviewed at once: its own answers and decision."""

    def __init__(self, checklist, *args, **kwargs):
        super().__init__(checklist, *args, **kwargs)
        self.fields['decision'].initial = DecisionChoices.APPROVE
        self.fields['decision'].widget = forms.Select(
            attrs={'class': 'form-select form-select-sm no-ts', 'aria-label': _('Decision')},
            choices=self.fields['decision'].choices,
        )
        self.fields['comment'].widget = forms.TextInput(
            attrs={'class': 'form-control form-control-sm', 'aria-label': _('Comment')},
        )


def decision_rows(checklist, objects, prefix, data=None, initial=None, form_class=DecisionRowForm):
    """
    A form for each object, as (object, form) pairs. `initial`
    gives a row's starting values. The field names carry `prefix` and the
    object's ID, so one object's answers are never taken for another's.
    """
    return [
        (obj, form_class(checklist, data, prefix=f'{prefix}_{obj.pk}', initial=initial(obj) if initial else None))
        for obj in objects
    ]


class BulkDecisionForm(forms.Form):
    """One decision and comment for all selected objects. Approve has its own button, without this form."""
    decision = forms.ChoiceField(
        choices=[(value, label) for value, label in DecisionChoices if value in DecisionChoices.NEEDS_COMMENT],
        widget=forms.HiddenInput(),
    )
    comment = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3}), label=_('Comment'),
        help_text=_('Describe what was corrected, what the issue is, or why the objects should be removed. '
                    'The comment is saved on every object below.'),
    )


class CompleteReviewForm(forms.Form):
    comment = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3}), required=False, label=_('Closing comment'),
        help_text=_('This comment is shown in the report. For example, describe what you agreed with the owner.'),
    )

    def __init__(self, review, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if review.require_proof:
            # Files added earlier count too.
            fields = {'proof': ProofField(required=review.lacks_proof), **self.fields}
            self.fields.clear()
            self.fields.update(fields)


class AddProofForm(forms.Form):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Made here, because its help text depends on the settings and the user's language.
        self.fields['proof'] = ProofField()


class CancelReviewForm(forms.Form):
    reason = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}), label=_('Reason'))


class ReopenReviewForm(forms.Form):
    reason = forms.CharField(widget=forms.Textarea(attrs={'rows': 2}), label=_('Reason'))


class FollowUpForm(forms.Form):
    note = forms.CharField(
        max_length=500, label=_('Action taken'),
        help_text=_('For example, "Removed from the group, ticket 1234".'),
    )


class ReviewFilterForm(NetBoxModelFilterSetForm):
    model = Review
    fieldsets = (
        FieldSet('q', 'filter_id'),
        FieldSet('policy_id', 'status', 'bundled', name=_('Review')),
        FieldSet('reviewer_id', 'reviewer_group_id', 'owner_id', name=_('Reviewers')),
        FieldSet('due_after', 'due_before', 'completed_after', 'completed_before', name=_('When')),
    )
    policy_id = DynamicModelMultipleChoiceField(queryset=ReviewPolicy.objects.all(), required=False, label=_('Policy'))
    status = forms.MultipleChoiceField(choices=RoundStatusChoices, required=False, label=_('Status'))
    bundled = forms.NullBooleanField(
        required=False, label=_('Grouped'), widget=YES_NO,
        help_text=_('Select No to see only the reviews of single objects that were created with "Mark '
                    'Reviewed".'),
    )
    reviewer_id = DynamicModelMultipleChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group_id = DynamicModelMultipleChoiceField(
        queryset=Group.objects.all(), required=False, label=_('Reviewer group'),
    )
    owner_id = DynamicModelMultipleChoiceField(queryset=Owner.objects.all(), required=False, label=_('Owner'))
    due_after = forms.DateField(required=False, label=_('Due from'), widget=DatePicker())
    due_before = forms.DateField(required=False, label=_('Due until'), widget=DatePicker())
    completed_after = forms.DateField(required=False, label=_('Completed from'), widget=DatePicker())
    completed_before = forms.DateField(required=False, label=_('Completed until'), widget=DatePicker())


class ReviewItemFilterForm(NetBoxModelFilterSetForm):
    model = ReviewItem
    fieldsets = (
        FieldSet('q', 'filter_id'),
        FieldSet('policy_id', 'review_id', 'object_type_id', name=_('Review')),
        FieldSet('decision', 'failed', 'follow_up', 'scope_state', 'decided_by_id', name=_('Decision')),
        FieldSet('decided_after', 'decided_before', name=_('When')),
    )
    policy_id = DynamicModelMultipleChoiceField(queryset=ReviewPolicy.objects.all(), required=False, label=_('Policy'))
    review_id = DynamicModelMultipleChoiceField(queryset=Review.objects.all(), required=False, label=_('Review'))
    object_type_id = ContentTypeMultipleChoiceField(
        queryset=ContentType.objects.none(), required=False, label=_('Object type'),
    )
    decision = forms.MultipleChoiceField(choices=DecisionChoices, required=False, label=_('Decision'))
    failed = forms.NullBooleanField(required=False, label=_('A checklist item failed'), widget=YES_NO)
    follow_up = forms.MultipleChoiceField(choices=FollowUpChoices, required=False, label=_('Follow-up'))
    scope_state = forms.MultipleChoiceField(choices=ScopeChoices, required=False, label=_('Scope'))
    decided_by_id = DynamicModelMultipleChoiceField(queryset=User.objects.all(), required=False,
                                                    label=_('Decided by'))
    decided_after = forms.DateField(required=False, label=_('From'), widget=DatePicker())
    decided_before = forms.DateField(required=False, label=_('Until'), widget=DatePicker())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['object_type_id'].queryset = reviewable_types()


class MarkReviewedForm(forms.Form):
    """
    Mark one object, or many at once, reviewed under a one-object-per-review
    policy. Several objects under a policy with a checklist get a row each
    (`rows`) with their own answers, decision and comment.
    """
    pk = forms.ModelMultipleChoiceField(queryset=ContentType.objects.none(), widget=forms.MultipleHiddenInput())
    policy = forms.ModelChoiceField(queryset=ReviewPolicy.objects.none(), label=_('Policy'))
    decision = forms.ChoiceField(
        choices=[(value, label) for value, label in DecisionChoices if value != DecisionChoices.PENDING],
        initial=DecisionChoices.APPROVE, label=_('Decision'),
    )
    comment = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3}), required=False, label=_('Comment'),
        help_text=_('A comment is required for all decisions except Approve.'),
    )

    def __init__(self, model, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['pk'].queryset = model.objects.all()
        policies = ReviewPolicy.objects.restrict(user, 'view').filter(
            enabled=True, bundle_by=BUNDLE_OBJECT, object_type=ContentType.objects.get_for_model(model),
        )
        self.fields['policy'].queryset = policies
        if not self.is_bound and not self.initial.get('policy') and policies.count() == 1:
            self.initial['policy'] = policies.first().pk

        # One required answer per checklist item of the chosen policy. The field
        # names carry the policy's ID, so answers given before the reviewer
        # switched to another policy are never taken for this one's.
        try:
            self.policy = policies.filter(pk=self['policy'].value()).first()
        except (TypeError, ValueError):
            self.policy = None
        self.check_names = []
        self.rows = []
        checklist = self.policy.checklist if self.policy else ()
        chosen = self['pk'].value() or []
        if self.policy and self.policy.require_proof:
            self.fields['proof'] = ProofField()
            if len(chosen) > 1:
                self.fields['proof'].help_text += ' ' + _('The files are added to the review of each object.')
        if checklist and len(chosen) > 1:
            self.rows = decision_rows(
                checklist, visible(user, model).filter(pk__in=chosen), f'policy_{self.policy.pk}',
                data=self.data if self.is_bound else None,
            )
        if self.rows:
            del self.fields['decision'], self.fields['comment']
            return
        for index, item in enumerate(checklist):
            name = f'check_{self.policy.pk}_{index}'
            self.fields[name] = forms.ChoiceField(
                choices=CheckResultChoices, label=item, widget=forms.RadioSelect(attrs={'class': 'btn-check'}),
            )
            self.check_names.append(name)

    def is_valid(self):
        # Every row is checked, so that all mistakes show at once.
        rows_valid = [form.is_valid() for _obj, form in self.rows]
        return super().is_valid() and all(rows_valid)

    @property
    def check_fields(self):
        return [self[name] for name in self.check_names]

    @property
    def check_answers(self):
        return [self.cleaned_data[name] for name in self.check_names]

    def clean(self):
        data = super().clean()
        if self.rows:
            return data
        decision = data.get('decision')
        if decision != DecisionChoices.APPROVE and not (data.get('comment') or '').strip():
            self.add_error('comment', _('Describe what was corrected, what the issue is, or why the object '
                                        'should be removed.'))
        failed = any(data.get(name) == CheckResultChoices.FAIL for name in self.check_names)
        if decision == DecisionChoices.APPROVE and failed:
            self.add_error('decision', _('You cannot select Approve because a checklist item failed.'))
        return data


class StatusFilterForm(forms.Form):
    """Filters of the Review Status report."""
    policy_id = forms.ModelMultipleChoiceField(queryset=ReviewPolicy.objects.none(), required=False, label=_('Policy'))
    status = forms.MultipleChoiceField(choices=ReviewStatusChoices, required=False, label=_('Status'))
    mine = forms.BooleanField(required=False, label=_('Reviews I can complete'))

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['policy_id'].queryset = ReviewPolicy.objects.restrict(user, 'view').filter(enabled=True)


class AuditPeriodForm(forms.Form):
    after = forms.DateField(required=False, label=_('From'), widget=DatePicker())
    before = forms.DateField(required=False, label=_('Until'), widget=DatePicker())
    control = forms.CharField(required=False, label=_('Control'),
                              help_text=_('Part of the control reference of the policy, for example 5.18.'))
    source = forms.ModelChoiceField(queryset=Source.objects.none(), required=False, label=_('Source'))

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['source'].queryset = Source.objects.restrict(user, 'view')


#
# Sources
#

class SourceForm(NetBoxModelForm):
    comments = CommentField()

    fieldsets = (
        FieldSet('name', 'kind', 'description', 'enabled', 'sync_interval', 'tags', name=_('Source')),
    )

    class Meta:
        model = Source
        fields = ('name', 'kind', 'description', 'enabled', 'sync_interval', 'comments', 'tags')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Settings are found by name, so a rename alone disconnects the source.
        if self.instance.pk and not missing_settings(self.instance):
            self.fields['name'].help_text = _(
                'The connection settings in configuration.py are found by this name. If you change it, change the '
                'key there too and restart NetBox and its worker. Otherwise the source can no longer be synced.'
            )


class SourceFilterForm(NetBoxModelFilterSetForm):
    model = Source
    fieldsets = (FieldSet('q', 'filter_id', 'tag', 'kind', 'enabled'),)
    kind = forms.MultipleChoiceField(choices=SourceKindChoices, required=False, label=_('Type'))
    enabled = forms.NullBooleanField(required=False, label=_('Enabled'), widget=YES_NO)
    tag = TagFilterField(model)


class DirectoryGroupForm(NetBoxModelForm):
    """Only the review settings are edited; the rest comes from the source."""
    policy = forms.ModelChoiceField(
        queryset=ReviewPolicy.objects.none(), required=False, label=_('Review policy'),
        help_text=_('The policy for reviewing the members of the group. Leave blank if the group is not '
                    'reviewed.'),
    )
    reviewer = DynamicModelChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))
    comments = CommentField()

    fieldsets = (
        FieldSet('policy', 'first_review_at', name=_('Review')),
        FieldSet('reviewer', 'reviewer_group', name=_('Reviewers')),
        FieldSet('tags', name=_('Tags')),
    )

    class Meta:
        model = DirectoryGroup
        fields = ('policy', 'first_review_at', 'reviewer', 'reviewer_group', 'comments', 'tags')
        widgets = {'first_review_at': DateTimePicker()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['policy'].queryset = membership_policies()


def membership_policies():
    """Policies that review group memberships: the ones a directory group can be put under."""
    return ReviewPolicy.objects.filter(object_type=ContentType.objects.get_for_model(DirectoryMembership))


class DirectoryGroupBulkEditForm(NetBoxModelBulkEditForm):
    """Put many groups under a policy (or take them out) at once."""
    model = DirectoryGroup
    policy = forms.ModelChoiceField(queryset=ReviewPolicy.objects.none(), required=False, label=_('Review policy'))
    reviewer = DynamicModelChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))

    fieldsets = (FieldSet('policy', 'reviewer', 'reviewer_group'),)
    nullable_fields = ('policy', 'reviewer', 'reviewer_group')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['policy'].queryset = membership_policies()


class DirectoryGroupFilterForm(NetBoxModelFilterSetForm):
    model = DirectoryGroup
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('source_id', 'policy_id', 'under_review', 'in_directory', name=_('Review')),
        FieldSet('reviewer_id', 'reviewer_group_id', name=_('Reviewers')),
    )
    source_id = DynamicModelMultipleChoiceField(queryset=Source.objects.all(), required=False, label=_('Source'))
    policy_id = DynamicModelMultipleChoiceField(queryset=ReviewPolicy.objects.all(), required=False,
                                                label=_('Review policy'))
    under_review = forms.NullBooleanField(required=False, label=_('Under review'), widget=YES_NO)
    in_directory = forms.NullBooleanField(required=False, label=_('In source'), widget=YES_NO)
    reviewer_id = DynamicModelMultipleChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group_id = DynamicModelMultipleChoiceField(
        queryset=Group.objects.all(), required=False, label=_('Reviewer group'),
    )
    tag = TagFilterField(model)


class FindGroupsForm(forms.Form):
    """The search box of the "Add Groups" page."""
    q = forms.CharField(
        min_length=2, max_length=100, label=_('Group name'),
        help_text=_('Enter a part of the group name or description. The whole directory is searched.'),
    )


#: When the first review of added groups opens.
FIRST_NOW, FIRST_LATER = 'now', 'later'


class AddGroupsForm(forms.Form):
    """Review settings given to the groups added from a source."""
    policy = forms.ModelChoiceField(
        queryset=ReviewPolicy.objects.none(), required=False, label=_('Review policy'),
        help_text=_('The policy for reviewing the groups. If you leave this blank, the groups are added but '
                    'not reviewed.'),
    )
    first_review = forms.ChoiceField(
        choices=((FIRST_NOW, _('Now')), (FIRST_LATER, _('At a set time'))), initial=FIRST_NOW,
        label=_('First review'), help_text=_('Later reviews use the interval of the policy.'),
    )
    first_review_at = forms.DateTimeField(required=False, label=_('First review opens'), widget=DateTimePicker())
    reviewer = DynamicModelChoiceField(queryset=User.objects.all(), required=False, label=_('Reviewer'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['policy'].queryset = membership_policies()
        if self.fields['policy'].queryset.count() == 1:
            self.initial.setdefault('policy', self.fields['policy'].queryset.first().pk)

    def clean(self):
        """first_review_at becomes the time the first review opens, None when nothing is reviewed per group."""
        data = super().clean()
        policy, now = data.get('policy'), timezone.now()
        if policy is None or not reviews_each_group(policy):
            data['first_review_at'] = None
        elif data.get('first_review') == FIRST_NOW:
            data['first_review_at'] = now
        elif 'first_review_at' not in self.errors:
            if data.get('first_review_at') is None:
                self.add_error('first_review_at', _('Select when the first review opens.'))
            elif data['first_review_at'] < now:
                self.add_error('first_review_at', _('Enter a time in the future.'))
        return data

    def group_settings(self):
        """The review settings to save on each added group."""
        names = ('policy', 'reviewer', 'reviewer_group', 'first_review_at')
        return {name: self.cleaned_data[name] for name in names}


class DirectoryAccountFilterForm(NetBoxModelFilterSetForm):
    model = DirectoryAccount
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('source_id', 'group_id', 'account_type', 'enabled', name=_('Account')),
    )
    source_id = DynamicModelMultipleChoiceField(queryset=Source.objects.all(), required=False, label=_('Source'))
    group_id = DynamicModelMultipleChoiceField(queryset=DirectoryGroup.objects.all(), required=False,
                                               label=_('Group'))
    account_type = forms.MultipleChoiceField(choices=AccountTypeChoices, required=False, label=_('Type'))
    enabled = forms.NullBooleanField(required=False, label=_('Enabled'), widget=YES_NO)
    tag = TagFilterField(model)


class DirectoryMembershipFilterForm(NetBoxModelFilterSetForm):
    model = DirectoryMembership
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('source_id', 'group_id', 'group_policy_id', 'account_type', 'current', name=_('Membership')),
    )
    source_id = DynamicModelMultipleChoiceField(queryset=Source.objects.all(), required=False, label=_('Source'))
    group_id = DynamicModelMultipleChoiceField(queryset=DirectoryGroup.objects.all(), required=False,
                                               label=_('Group'))
    group_policy_id = DynamicModelMultipleChoiceField(
        queryset=ReviewPolicy.objects.all(), required=False, label=_('Review policy of the group'),
    )
    account_type = forms.MultipleChoiceField(choices=AccountTypeChoices, required=False, label=_('Type'))
    current = forms.NullBooleanField(required=False, label=_('Current'), widget=YES_NO)
    tag = TagFilterField(model)
