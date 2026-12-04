from django import forms
from django.contrib.contenttypes.models import ContentType
from django.utils.translation import gettext_lazy as _

from netbox.forms import NetBoxModelBulkEditForm, NetBoxModelFilterSetForm, NetBoxModelForm
from tenancy.models import Contact
from users.models import Group, User
from utilities.forms import add_blank_choice
from utilities.forms.fields import (
    CommentField, ContentTypeChoiceField, ContentTypeMultipleChoiceField, DynamicModelChoiceField,
    DynamicModelMultipleChoiceField, TagFilterField,
)
from utilities.forms.rendering import FieldSet
from utilities.forms.widgets import DatePicker

from . import findings
from .choices import ExceptionStatusChoices, ResultChoices, ReviewStatusChoices
from .filters import reviewable_types
from .models import Review, ReviewPolicy, RiskException

YES_NO = forms.Select(choices=(('', '---------'), ('true', _('Yes')), ('false', _('No'))))


#
# Review policies
#

class ReviewPolicyForm(NetBoxModelForm):
    object_type = ContentTypeChoiceField(queryset=ContentType.objects.none(), label=_('Object type'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))
    checklist = CommentField(label=_('Checklist'), required=False)

    fieldsets = (
        FieldSet('name', 'description', 'control_reference', 'enabled', 'tags', name=_('Policy')),
        FieldSet('object_type', 'filter', name=_('Objects')),
        FieldSet('interval_days', 'due_soon_days', 'first_review_due', name=_('Schedule')),
        FieldSet('reviewer_group', name=_('Reviewers')),
    )

    class Meta:
        model = ReviewPolicy
        fields = (
            'name', 'description', 'control_reference', 'enabled', 'object_type', 'filter', 'interval_days',
            'due_soon_days', 'first_review_due', 'reviewer_group', 'checklist', 'tags',
        )
        widgets = {'first_review_due': DatePicker()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['object_type'].queryset = reviewable_types()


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
    due_soon_days = forms.IntegerField(required=False, min_value=0, label=_('Due soon (days)'))
    reviewer_group = DynamicModelChoiceField(queryset=Group.objects.all(), required=False, label=_('Reviewer group'))

    fieldsets = (FieldSet('enabled', 'interval_days', 'due_soon_days', 'reviewer_group'),)
    nullable_fields = ('reviewer_group',)


#
# Reviews
#

class ReviewForm(forms.Form):
    """Record a review (of one object, or of many at once)."""
    result = forms.ChoiceField(choices=ResultChoices, initial=ResultChoices.CONFIRMED, label=_('Result'))
    comment = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3}), required=False, label=_('Comment'),
        help_text=_('Required unless the result is Confirmed.'),
    )

    def clean(self):
        data = super().clean()
        if data.get('result') != ResultChoices.CONFIRMED and not (data.get('comment') or '').strip():
            self.add_error('comment', _('Say what was corrected or found.'))
        return data


class BulkReviewForm(ReviewForm):
    pk = forms.ModelMultipleChoiceField(queryset=ContentType.objects.none(), widget=forms.MultipleHiddenInput())
    policy = forms.ModelChoiceField(queryset=ReviewPolicy.objects.none(), label=_('Policy'))

    def __init__(self, model, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['pk'].queryset = model.objects.all()
        self.fields['policy'].queryset = ReviewPolicy.objects.filter(
            enabled=True, object_type=ContentType.objects.get_for_model(model),
        )


class ReviewFilterForm(NetBoxModelFilterSetForm):
    model = Review
    fieldsets = (
        FieldSet('q', 'filter_id'),
        FieldSet('policy_id', 'object_type_id', 'result', 'reviewed_by_id', name=_('Review')),
        FieldSet('reviewed_after', 'reviewed_before', name=_('When')),
    )
    policy_id = DynamicModelMultipleChoiceField(
        queryset=ReviewPolicy.objects.all(), required=False, label=_('Policy'),
    )
    object_type_id = ContentTypeMultipleChoiceField(
        queryset=ContentType.objects.none(), required=False, label=_('Object type'),
    )
    result = forms.MultipleChoiceField(choices=ResultChoices, required=False, label=_('Result'))
    reviewed_by_id = DynamicModelMultipleChoiceField(
        queryset=User.objects.all(), required=False, label=_('Reviewed by'),
    )
    reviewed_after = forms.DateField(required=False, label=_('From'), widget=DatePicker())
    reviewed_before = forms.DateField(required=False, label=_('Until'), widget=DatePicker())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['object_type_id'].queryset = reviewable_types()


class StatusFilterForm(forms.Form):
    """Filters of the Review status report."""
    policy_id = forms.ModelMultipleChoiceField(queryset=ReviewPolicy.objects.none(), required=False, label=_('Policy'))
    status = forms.MultipleChoiceField(choices=ReviewStatusChoices, required=False, label=_('Status'))
    mine = forms.BooleanField(required=False, label=_('Only what I may review'))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['policy_id'].queryset = ReviewPolicy.objects.filter(enabled=True)


#
# Exceptions
#

def finding_choices(current=''):
    choices = [('', _('All findings on the object'))]
    choices += [(check.key, check.label) for check in findings.all_checks()]
    # An exception for a check that is no longer registered keeps its key.
    if current and not findings.get_check(current):
        choices.append((current, current))
    return choices


class RiskExceptionForm(NetBoxModelForm):
    object_type = ContentTypeChoiceField(queryset=ContentType.objects.none(), label=_('Object type'))
    object_id = forms.IntegerField(min_value=1, label=_('Object ID'))
    finding = forms.ChoiceField(choices=(), required=False, label=_('Finding'))
    risk_owner = DynamicModelChoiceField(queryset=Contact.objects.all(), required=False, label=_('Risk owner'))
    measures = CommentField(label=_('Compensating measures'), required=False)

    fieldsets = (
        FieldSet('object_type', 'object_id', 'finding', name=_('What')),
        FieldSet('reason', 'risk_owner', 'expires', 'tags', name=_('Acceptance')),
    )

    class Meta:
        model = RiskException
        fields = ('object_type', 'object_id', 'finding', 'reason', 'measures', 'risk_owner', 'expires', 'tags')
        widgets = {'expires': DatePicker(), 'reason': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['object_type'].queryset = reviewable_types()
        self.fields['finding'].choices = finding_choices(self.instance.finding if self.instance.pk else '')
        if self.instance.pk:
            # The object and finding are what was accepted; a different one is a new exception.
            for name in ('object_type', 'object_id', 'finding'):
                self.fields[name].disabled = True


class RiskExceptionCloseForm(forms.Form):
    closing_note = forms.CharField(
        widget=forms.Textarea(attrs={'rows': 3}), label=_('Closing note'),
        help_text=_('Why the exception is no longer needed, e.g. the finding was fixed.'),
    )


class RiskExceptionFilterForm(NetBoxModelFilterSetForm):
    model = RiskException
    fieldsets = (
        FieldSet('q', 'filter_id', 'tag'),
        FieldSet('status', 'expires_within', 'blanket', 'finding', name=_('Exception')),
        FieldSet('object_type_id', 'risk_owner_id', 'accepted_by_id', name=_('Who and what')),
    )
    status = forms.MultipleChoiceField(choices=ExceptionStatusChoices, required=False, label=_('Status'))
    expires_within = forms.IntegerField(required=False, min_value=0, label=_('Expiring within (days)'))
    blanket = forms.NullBooleanField(required=False, label=_('Covers all findings'), widget=YES_NO)
    finding = forms.ChoiceField(choices=(), required=False, label=_('Finding'))
    object_type_id = ContentTypeMultipleChoiceField(
        queryset=ContentType.objects.none(), required=False, label=_('Object type'),
    )
    risk_owner_id = DynamicModelMultipleChoiceField(
        queryset=Contact.objects.all(), required=False, label=_('Risk owner'),
    )
    accepted_by_id = DynamicModelMultipleChoiceField(
        queryset=User.objects.all(), required=False, label=_('Accepted by'),
    )
    tag = TagFilterField(model)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['object_type_id'].queryset = reviewable_types()
        self.fields['finding'].choices = add_blank_choice(
            [(check.key, check.label) for check in findings.all_checks()]
        )


class AuditPeriodForm(forms.Form):
    after = forms.DateField(required=False, label=_('From'), widget=DatePicker())
    before = forms.DateField(required=False, label=_('Until'), widget=DatePicker())
