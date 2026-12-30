"""
Reviews and their objects.

The review page has tabs: Review (details, progress, Continue), Objects
(the list, where several can be decided at once), Audit trail, Report and NetBox's Changelog.
Continue opens the next object waiting for a decision on its own page;
"Submit and Next" saves it and opens the next one.
"""
from django.contrib import messages
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext
from django.views.generic import View

from netbox.object_actions import BulkExport, DeleteObject
from netbox.views import generic
from utilities.views import ConditionalLoginRequiredMixin, ViewTab, register_model_view

from .. import filtersets, forms, reports, tables
from ..access import allowed, check_saved, items_with_visible_data
from ..bundles import add_new_objects, new_objects
from ..choices import CheckResultChoices, DecisionChoices, FollowUpChoices, RoundStatusChoices, ScopeChoices
from ..filters import covered_objects, reviewable_types
from ..models import Review, ReviewEvent, ReviewItem
from ..recording import (
    cancel_review,
    close_follow_up,
    complete_review,
    decide,
    record_review,
    reopen_problem,
    reopen_review,
)
from ..settings import get_setting
from ..status import can_decide, can_manage, can_review, is_self_review
from .utils import PAGE_SIZE, error_text, require, safe_return_url


def with_progress(queryset):
    """Annotate reviews with item_count and done_count (decided, or gone before a decision)."""
    return queryset.annotate(
        item_count=Count('items', distinct=True),
        done_count=Count('items', distinct=True, filter=~Q(items__decision=DecisionChoices.PENDING)
                         | Q(items__scope_state__in=ScopeChoices.GONE)),
    )


def _changes_since(obj, since):
    """How often the object changed after `since` (NetBox's change log)."""
    from core.models import ObjectChange

    if obj is None:
        return None
    content_type = ContentType.objects.get_for_model(obj)
    changes = ObjectChange.objects.filter(changed_object_type=content_type, changed_object_id=obj.pk)
    if since is not None:
        changes = changes.filter(time__gt=since)
    return changes.count()


def decision_initial(item):
    """Starting values of a decision form: what is saved for the object so far."""
    initial = {'comment': item.comment, 'version': item.version}
    if not item.is_pending:
        initial['decision'] = item.decision
    for index, check in enumerate(item.checks):
        initial[f'check_{index}'] = check['result']
    return initial


def _stale_logon_days(obj):
    """Days since the last logon of the account behind a membership, if longer than stale_logon_days."""
    last_logon = getattr(getattr(obj, 'account', None), 'last_logon', None)
    if last_logon is None:
        return None
    days = (timezone.now() - last_logon).days
    return days if days >= get_setting('stale_logon_days') else None


#
# Reviews
#

@register_model_view(Review, 'list', path='', detail=False)
class ReviewListView(generic.ObjectListView):
    queryset = with_progress(Review.objects.select_related('policy', 'reviewer', 'reviewer_group', 'owner'))
    filterset = filtersets.ReviewFilterSet
    filterset_form = forms.ReviewFilterForm
    table = tables.ReviewTable
    # Reviews open on schedule or from a policy, never added or imported here.
    actions = (BulkExport,)


class ReviewTabMixin:
    """What every tab of a review shows in its header."""
    # Edit has its own button in review_controls.html.
    actions = (DeleteObject,)
    queryset = Review.objects.select_related('policy', 'policy__object_type', 'reviewer', 'reviewer_group', 'owner')

    def review_context(self, request, review):
        counts = review.counts()
        return {
            'counts': counts,
            'can_decide': review.is_open and can_decide(request.user, review),
            'can_manage': review.is_open and can_manage(request.user, review),
            'can_reopen': review.status == RoundStatusChoices.CANCELLED and can_manage(request.user, review),
            'excel': reports.excel_available(),
        }


@register_model_view(Review)
class ReviewView(ReviewTabMixin, generic.ObjectView):
    """The Review tab: what is reviewed, by whom, progress and Continue."""

    def get_extra_context(self, request, instance):
        context = self.review_context(request, instance)
        if instance.is_open:
            new = new_objects(instance)
            context['new_count'] = new.count() if new is not None else 0
            context['next_item'] = instance.pending_items().order_by('object_repr', 'pk').first()
        context['timeline'] = [
            (step, reports.as_text(when), by) for step, when, by in reports.review_timeline(instance)
        ]
        context['reviewers'] = reports.reviewers_text(instance)
        context['proof'] = instance.proof.all()
        return context


@register_model_view(Review, 'objects', path='objects')
class ReviewObjectsView(ReviewTabMixin, generic.ObjectView):
    """The Objects tab: every object with its decision, filterable, with decisions for several at once."""
    template_name = 'netbox_reviews/review_objects.html'
    tab = ViewTab(label=gettext_lazy('Objects'), badge=lambda review: review.items.count(), weight=500)

    FILTERS = (
        ('', gettext_lazy('All')),
        ('pending', gettext_lazy('Pending')),
        ('attention', gettext_lazy('Needs attention')),
        ('decided', gettext_lazy('Decided')),
        ('follow_up', gettext_lazy('Follow-up open')),
    )

    def get_extra_context(self, request, instance):
        items = instance.items.select_related('decided_by').order_by('object_repr', 'pk')
        show = request.GET.get('show', '')
        if show == 'pending':
            items = items.filter(decision=DecisionChoices.PENDING).exclude(scope_state__in=ScopeChoices.GONE)
        elif show == 'attention':
            # Failed checklist items, objects that left the scope, and decisions other than Approve.
            items = items.filter(
                Q(checks__contains=[{'result': CheckResultChoices.FAIL}])
                | ~Q(scope_state=ScopeChoices.IN_SCOPE)
                | Q(decision__in=(DecisionChoices.ISSUE, DecisionChoices.REMOVE, DecisionChoices.CORRECTED))
            )
        elif show == 'decided':
            items = items.exclude(decision=DecisionChoices.PENDING)
        elif show == 'follow_up':
            items = items.filter(follow_up=FollowUpChoices.OPEN)
        if query := request.GET.get('q', '').strip():
            items = items.filter(Q(object_repr__icontains=query) | Q(comment__icontains=query))
        page = Paginator(items, PAGE_SIZE).get_page(request.GET.get('page'))
        context = self.review_context(request, instance)
        context.update({
            'page': page,
            'show': show,
            'q': query,
            'filters': self.FILTERS,
            'fact_labels': reports.fact_labels(instance),
            'can_bulk_decide': context['can_decide'] and instance.policy.allow_bulk_approve,
        })
        return context


@register_model_view(Review, 'audit_trail', path='audit-trail')
class ReviewAuditTrailView(ReviewTabMixin, generic.ObjectView):
    """The Audit trail tab: every event with who and when."""
    template_name = 'netbox_reviews/review_audit_trail.html'
    tab = ViewTab(label=gettext_lazy('Audit trail'), badge=lambda review: review.events.count(), weight=510)

    def get_extra_context(self, request, instance):
        context = self.review_context(request, instance)
        context['page'] = Paginator(instance.events.select_related('item'), 100).get_page(request.GET.get('page'))
        return context


@register_model_view(Review, 'report_tab', path='report-tab')
class ReviewReportTabView(ReviewTabMixin, generic.ObjectView):
    """The Report tab: the auditor's view, with the downloads."""
    template_name = 'netbox_reviews/review_report_tab.html'
    tab = ViewTab(label=gettext_lazy('Report'), weight=520)

    def get_extra_context(self, request, instance):
        context = self.review_context(request, instance)
        context.update({
            'report_id': reports.report_id(instance),
            'summary': [(label, reports.as_text(value)) for label, value in reports.review_summary(instance)],
            'timeline': [(step, reports.as_text(when), by) for step, when, by in reports.review_timeline(instance)],
            'outcome': reports.review_outcome(instance),
            'proof': instance.proof.all(),
        })
        return context


@register_model_view(Review, 'delete')
class ReviewDeleteView(generic.ObjectDeleteView):
    """Reviews are audit evidence: only superusers may delete one."""
    queryset = Review.objects.all()

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class ReviewActionMixin(ConditionalLoginRequiredMixin):
    """Actions on one open review."""

    def get_review(self, request, pk, decide_needed=True):
        review = get_object_or_404(Review.objects.restrict(request.user, 'view'), pk=pk)
        if decide_needed and not (review.is_open and can_decide(request.user, review)):
            raise PermissionDenied
        return review

    def get_managed_review(self, request, pk):
        """The review, for a user who may edit, cancel and reopen it."""
        review = self.get_review(request, pk, decide_needed=False)
        if not can_manage(request.user, review):
            raise PermissionDenied
        return review


@register_model_view(Review, 'continue', path='continue')
class ContinueView(ReviewActionMixin, View):
    """Open the next object waiting for a decision, or the review when none is left."""

    def get(self, request, pk):
        review = self.get_review(request, pk, decide_needed=False)
        after = request.GET.get('after', '')
        pending = review.pending_items().order_by('object_repr', 'pk')
        # Move on from the object just saved, then wrap around to any skipped.
        item = pending.filter(object_repr__gt=after).first() if after else None
        item = item or pending.first()
        if item is None:
            if review.is_open:
                messages.success(request, _('All objects have a decision. Complete the review when you are '
                                            'done.'))
            return redirect(review.get_absolute_url())
        return redirect(item.get_absolute_url())


@register_model_view(Review, 'edit')
class ReviewEditView(ReviewActionMixin, View):
    """Change an open review's name, due date, reviewers or proof setting. Every change is in the audit trail."""
    template_name = 'netbox_reviews/review_edit.html'

    def _review(self, request, pk):
        review = self.get_managed_review(request, pk)
        if not review.is_open:
            raise PermissionDenied
        return review

    def get(self, request, pk):
        review = self._review(request, pk)
        form = forms.ReviewEditForm(review, initial={
            'name': review.name, 'due_date': review.due_date, 'reviewer': review.reviewer_id,
            'reviewer_group': review.reviewer_group_id, 'owner': review.owner_id,
            'require_proof': review.require_proof,
        })
        return render(request, self.template_name, {'object': review, 'form': form})

    def post(self, request, pk):
        review = self._review(request, pk)
        form = forms.ReviewEditForm(review, request.POST)
        if not form.is_valid():
            return render(request, self.template_name, {'object': review, 'form': form})
        changes = []
        review.snapshot()
        for name in ('name', 'due_date', 'reviewer', 'reviewer_group', 'owner', 'require_proof'):
            old, new = getattr(review, name), form.cleaned_data[name]
            if old != new:
                before, after = (
                    (_('Yes') if value else _('No')) if isinstance(value, bool) else value or '-'
                    for value in (old, new)
                )
                changes.append(f'{review._meta.get_field(name).verbose_name}: {before} → {after}')
                setattr(review, name, new)
        if changes:
            with transaction.atomic():
                review.save()
                check_saved(request.user, 'change', review)
                ReviewEvent.objects.create(
                    review=review, actor_name=request.user.get_username(), action='reviewers',
                    detail='; '.join(changes),
                )
            messages.success(request, _('The review was updated.'))
        return redirect(review.get_absolute_url())


@register_model_view(Review, 'add_objects', path='add-objects')
class AddObjectsView(ReviewActionMixin, View):
    """Add the objects that joined the bundle after the review opened."""

    def post(self, request, pk):
        review = self.get_review(request, pk)
        try:
            count = add_new_objects(review, request.user)
            messages.success(request, ngettext(
                'Added {count} object.', 'Added {count} objects.', count).format(count=count))
        except ValidationError as error:
            messages.error(request, error_text(error))
        return redirect(review.get_absolute_url())


class SelectedObjectsMixin(ReviewActionMixin):
    """Decisions on the objects selected under the Objects tab, when the policy allows several at once."""

    def get_selected(self, request, pk):
        """The review and its selected objects."""
        review = self.get_review(request, pk)
        if not review.policy.allow_bulk_approve:
            raise PermissionDenied
        pks = [value for value in request.POST.getlist('pk') if value.isdecimal()]
        items = review.items.filter(pk__in=pks).order_by('object_repr', 'pk')
        if not items:
            messages.warning(request, _('Select at least one object.'))
        return review, items

    @staticmethod
    def return_url(request, review):
        return safe_return_url(request, reverse('plugins:netbox_reviews:review_objects', args=[review.pk]))

    @staticmethod
    def save_decisions(request, rows, shared=None):
        """
        Save each (object, form) row like a decision on a single object. The
        decision and comment come from `shared` if given, otherwise from the row.
        """
        done, failed = 0, []
        for item, form in rows:
            data = shared or form.cleaned_data
            try:
                decide(item, request.user, data['decision'], data['comment'],
                       checks=form.check_answers, seen=form.cleaned_data['version'] or None)
                done += 1
            except (ValidationError, PermissionDenied) as error:
                failed.append(f'{item.object_repr} ({error_text(error)})')
        if done:
            messages.success(request, ngettext(
                'Saved {count} decision.', 'Saved {count} decisions.', done).format(count=done))
        if failed:
            messages.warning(request, _('These decisions were not saved: '
                                        '{names}').format(names=', '.join(failed)[:1000]))


@register_model_view(Review, 'bulk_approve', path='bulk-approve')
class BulkApproveView(SelectedObjectsMixin, View):
    """
    Decide the ticked objects together, when the policy allows it. Without a
    checklist they are approved at once. With one, a table opens first where
    every object gets its own answers: they are never filled in unseen.
    """
    template_name = 'netbox_reviews/review_selected.html'

    def post(self, request, pk):
        review, items = self.get_selected(request, pk)
        if review.checklist and items:
            return self.decide_rows(request, review, items)
        done, skipped = 0, []
        for item in items:
            if item.is_gone:
                skipped.append(item.object_repr)
                continue
            try:
                decide(item, request.user, DecisionChoices.APPROVE, item.comment if not item.is_pending else '')
                done += 1
            except (ValidationError, PermissionDenied) as error:
                skipped.append(f'{item.object_repr} ({error_text(error)})')
        if done:
            messages.success(request, ngettext(
                'Approved {count} object.', 'Approved {count} objects.', done).format(count=done))
        if skipped:
            messages.warning(request, _('These objects were not approved: '
                                        '{names}').format(names=', '.join(skipped)[:1000]))
        return redirect(self.return_url(request, review))

    def decide_rows(self, request, review, items):
        """Show the table of checklist answers, and save it when it comes back filled in."""
        items = [item for item in items if not item.is_gone]
        filled_in = '_decide' in request.POST
        rows = forms.decision_rows(
            review.checklist, items, 'item', data=request.POST if filled_in else None, initial=decision_initial,
        )
        # A list, not all() on a generator: every row is checked, so that all mistakes show at once.
        if not filled_in or not all([form.is_valid() for _item, form in rows]):
            return render(request, self.template_name, {
                'object': review, 'rows': rows, 'checklist': review.checklist,
                'instructions': review.instructions, 'return_url': self.return_url(request, review),
            })
        self.save_decisions(request, rows)
        return redirect(self.return_url(request, review))


@register_model_view(Review, 'bulk_decide', path='bulk-decide')
class BulkDecideView(SelectedObjectsMixin, View):
    """
    Corrected, Issue found or Remove for all selected objects, with one
    comment. A page asks for the comment and lists the objects first. If the
    review has a checklist, it is answered there for each object.
    """
    template_name = 'netbox_reviews/review_bulk_decide.html'

    def post(self, request, pk):
        review, items = self.get_selected(request, pk)
        items = [item for item in items if not item.is_gone]
        decision = request.POST.get('decision')
        if decision not in DecisionChoices.NEEDS_COMMENT:
            raise Http404
        if not items:
            return redirect(self.return_url(request, review))
        filled_in = '_decide' in request.POST
        data = request.POST if filled_in else None
        form = forms.BulkDecisionForm(data, initial={'decision': decision})
        rows = forms.decision_rows(
            review.checklist, items, 'item', data=data, initial=decision_initial, form_class=forms.ChecklistForm,
        )
        # A list, not all() on a generator: every form is checked, so that all mistakes show at once.
        if filled_in and all([form.is_valid(), *[row.is_valid() for _item, row in rows]]):
            self.save_decisions(request, rows, shared=form.cleaned_data)
            return redirect(self.return_url(request, review))
        return render(request, self.template_name, {
            'object': review, 'form': form, 'rows': rows, 'checklist': review.checklist,
            'answers': CheckResultChoices, 'instructions': review.instructions,
            'decision': dict(DecisionChoices)[decision], 'decision_color': DecisionChoices.colors[decision],
            'opens_follow_up': decision in DecisionChoices.FOLLOW_UP,
            'replaced': sum(not item.is_pending for item in items),
            'return_url': self.return_url(request, review),
        })


@register_model_view(Review, 'complete', path='complete')
class CompleteReviewView(ReviewActionMixin, View):
    """Submit a review once every object has a decision. Any of its reviewers may."""
    template_name = 'netbox_reviews/review_complete.html'

    def _context(self, review, form):
        return {'object': review, 'form': form, 'counts': review.counts(), 'proof': review.proof.all()}

    def get(self, request, pk):
        review = self.get_review(request, pk)
        return render(request, self.template_name, self._context(review, forms.CompleteReviewForm(review)))

    def post(self, request, pk):
        review = self.get_review(request, pk)
        form = forms.CompleteReviewForm(review, request.POST, request.FILES)
        if form.is_valid():
            try:
                complete_review(review, request.user, form.cleaned_data['comment'],
                                proof=form.cleaned_data.get('proof', ()))
                if review.status == RoundStatusChoices.COMPLETED:
                    messages.success(request, _('The review was completed.'))
                else:
                    messages.success(request, _('The decisions were submitted. The review is completed when all '
                                                'follow-ups are closed.'))
                return redirect(review.get_absolute_url())
            except (ValidationError, PermissionDenied) as error:
                messages.error(request, error_text(error))
        return render(request, self.template_name, self._context(review, form))


@register_model_view(Review, 'cancel', path='cancel')
class CancelReviewView(ReviewActionMixin, View):
    """Cancel an open review (e.g. opened by mistake). It is kept, marked Canceled."""
    template_name = 'netbox_reviews/review_cancel.html'

    def _review(self, request, pk):
        return self.get_managed_review(request, pk)

    def get(self, request, pk):
        return render(request, self.template_name, {
            'object': self._review(request, pk), 'form': forms.CancelReviewForm(),
        })

    def post(self, request, pk):
        review = self._review(request, pk)
        form = forms.CancelReviewForm(request.POST)
        if form.is_valid():
            try:
                cancel_review(review, request.user, form.cleaned_data['reason'])
                messages.success(request, _('The review was canceled.'))
                return redirect(review.get_absolute_url())
            except ValidationError as error:
                messages.error(request, error_text(error))
        return render(request, self.template_name, {'object': review, 'form': form})


@register_model_view(Review, 'reopen', path='reopen')
class ReopenReviewView(ReviewActionMixin, View):
    """Reopen a canceled review. The same users may do this as may cancel it."""
    template_name = 'netbox_reviews/review_reopen.html'

    def get(self, request, pk):
        review = self.get_managed_review(request, pk)
        # Say so now, not after the user has typed a reason.
        if problem := reopen_problem(review):
            messages.error(request, problem)
            return redirect(review.get_absolute_url())
        return render(request, self.template_name, {'object': review, 'form': forms.ReopenReviewForm()})

    def post(self, request, pk):
        review = self.get_managed_review(request, pk)
        form = forms.ReopenReviewForm(request.POST)
        if form.is_valid():
            try:
                reopen_review(review, request.user, form.cleaned_data['reason'])
                messages.success(request, _('The review was reopened.'))
                return redirect(review.get_absolute_url())
            except (ValidationError, PermissionDenied) as error:
                messages.error(request, error_text(error))
        return render(request, self.template_name, {'object': review, 'form': form})


@register_model_view(Review, 'report', path='report')
class ReviewReportView(ConditionalLoginRequiredMixin, View):
    """The review as a printable page, CSV or Excel (?format=print|csv|xlsx)."""

    def get(self, request, pk):
        review = get_object_or_404(Review.objects.restrict(request.user, 'view').select_related('policy'), pk=pk)
        export = request.GET.get('format', 'print')
        name = reports.filename(reports.report_id(review), review.name, extension='{ext}')
        if export == 'csv':
            return reports.file_response(name.format(ext='csv'), reports.review_csv(review),
                                         'text/csv; charset=utf-8')
        if export == 'xlsx' and reports.excel_available():
            return reports.file_response(name.format(ext='xlsx'), reports.review_xlsx(review), reports.XLSX_TYPE)
        if export != 'print':
            raise Http404
        return render(request, 'netbox_reviews/review_report.html',
                      reports.review_report_context(review, request.user))


#
# Review objects
#

@register_model_view(ReviewItem, 'list', path='', detail=False)
class ReviewItemListView(generic.ObjectListView):
    """Review Objects: every decision ever made."""
    queryset = ReviewItem.objects.select_related('review', 'policy', 'object_type', 'decided_by')
    filterset = filtersets.ReviewItemFilterSet
    filterset_form = forms.ReviewItemFilterForm
    table = tables.ReviewItemTable
    actions = (BulkExport,)


@register_model_view(ReviewItem)
class ReviewItemView(generic.ObjectView):
    """
    One object of a review: its data, changes since its last review, the
    checklist and the decision. While the review is open its reviewers
    decide here; "Submit and Next" saves and opens the next object.
    """
    queryset = ReviewItem.objects.select_related('review', 'review__policy', 'object_type', 'decided_by')
    template_name = 'netbox_reviews/reviewitem.html'
    actions = ()

    def get_extra_context(self, request, instance, form=None):
        review = instance.review
        decidable = review.is_open and not instance.is_gone and can_decide(
            request.user, review, instance,
        )
        if decidable and form is None:
            form = forms.DecisionForm(review.checklist, initial=decision_initial(instance))
        obj = instance.object
        previous = ReviewItem.objects.filter(
            policy=instance.policy, object_type=instance.object_type, object_id=instance.object_id,
            review__status__in=RoundStatusChoices.SUBMITTED,
        ).exclude(pk=instance.pk).exclude(decision=DecisionChoices.PENDING).select_related('review').order_by(
            '-review__submitted_at',
        ).first()
        pending = review.pending_items().order_by('object_repr', 'pk')
        position = review.items.filter(object_repr__lt=instance.object_repr).count() + 1
        return {
            'form': form if decidable else None,
            'review': review,
            'live_object': obj,
            'previous': previous,
            'changes': _changes_since(obj, previous.review.submitted_at if previous else None),
            'changes_in_review': _changes_since(obj, review.data_as_of),
            'stale_logon': _stale_logon_days(obj),
            'self_review': obj is not None and review.policy.block_self_review and is_self_review(request.user, obj),
            'pending_count': pending.count(),
            'position': position,
            'total': review.items.count(),
            'can_close_follow_up': (instance.follow_up == FollowUpChoices.OPEN
                                    and allowed(request.user, 'change', instance)),
            'show_data': bool(instance.object_data) and bool(items_with_visible_data(request.user, [instance])),
        }

    def post(self, request, pk):
        """Save the decision; "Submit and Next" (the default button) moves on to the next object."""
        item = get_object_or_404(self.queryset.restrict(request.user, 'view'), pk=pk)
        review = item.review
        form = forms.DecisionForm(review.checklist, request.POST)
        if form.is_valid():
            try:
                decide(item, request.user, form.cleaned_data['decision'], form.cleaned_data['comment'],
                       checks=form.check_answers, seen=form.cleaned_data['version'] or None)
            except PermissionDenied:
                raise
            except ValidationError as error:
                messages.error(request, error_text(error))
                return redirect(item.get_absolute_url())
            messages.success(request, _('The decision for {name} was saved: {decision}.').format(
                name=item.object_repr, decision=dict(DecisionChoices)[form.cleaned_data['decision']],
            ))
            if '_save' in request.POST:
                return redirect(item.get_absolute_url())
            url = reverse('plugins:netbox_reviews:review_continue', args=[review.pk])
            return redirect(f'{url}?after={item.object_repr}')
        return render(request, self.template_name, {
            'object': item, **self.get_extra_context(request, item, form=form),
        })


@register_model_view(ReviewItem, 'close_follow_up', path='close-follow-up')
class CloseFollowUpView(ConditionalLoginRequiredMixin, View):
    """Close a follow-up by hand, with a note of what was done."""
    template_name = 'netbox_reviews/close_follow_up.html'

    def _item(self, request, pk):
        require(request, 'netbox_reviews.change_reviewitem')
        return get_object_or_404(
            ReviewItem.objects.restrict(request.user, 'view').restrict(request.user, 'change'), pk=pk,
        )

    def get(self, request, pk):
        return render(request, self.template_name, {'object': self._item(request, pk), 'form': forms.FollowUpForm()})

    def post(self, request, pk):
        item = self._item(request, pk)
        form = forms.FollowUpForm(request.POST)
        if form.is_valid():
            try:
                waiting = item.review.status == RoundStatusChoices.FOLLOW_UP
                close_follow_up(item, form.cleaned_data['note'], user=request.user)
                if waiting and item.review.status == RoundStatusChoices.COMPLETED:
                    messages.success(request, _('The last follow-up was closed. The review is now completed.'))
                else:
                    messages.success(request, _('The follow-up was closed.'))
                return redirect(item.get_absolute_url())
            except ValidationError as error:
                messages.error(request, error_text(error))
        return render(request, self.template_name, {'object': item, 'form': form})


class MarkReviewedView(ConditionalLoginRequiredMixin, View):
    """
    "Mark Reviewed" under one-object-per-review policies: one object, or
    many at once. With a checklist, each object gets its own answers and
    decision; without one, all get the same decision and comment.
    Opened from an object's Reviews panel, or from an object list with the
    ticked rows: ?object_type=<id>&pk=<id>&pk=<id>[&policy=<id>].
    """
    template_name = 'netbox_reviews/record_review.html'

    def _model(self, request):
        source = request.POST if request.method == 'POST' else request.GET
        type_id = source.get('object_type', '')
        if not type_id.isdecimal() or not all(pk.isdecimal() for pk in source.getlist('pk')):
            raise Http404
        content_type = get_object_or_404(reviewable_types(), pk=type_id)
        model = content_type.model_class()
        if model is None:
            raise Http404
        return content_type, model

    def _context(self, request, content_type, model, form):
        pks = form['pk'].value() or []
        objects = reports.visible(request.user, model).filter(pk__in=pks)
        return {
            'form': form,
            'content_type': content_type,
            'objects': objects[:200],
            'object_count': objects.count(),
            'policy': form.policy,
            'rows': form.rows,
            'checklist': form.policy.checklist if form.policy else (),
            'return_url': safe_return_url(request, objects[0].get_absolute_url() if objects else '/'),
        }

    def get(self, request):
        require(request, 'netbox_reviews.change_reviewitem')
        content_type, model = self._model(request)
        if not request.GET.getlist('pk'):
            messages.warning(request, _('Select at least one object first.'))
            return redirect(safe_return_url(request, reverse('plugins:netbox_reviews:my_reviews')))
        initial = {'pk': request.GET.getlist('pk'), 'policy': request.GET.get('policy')}
        form = forms.MarkReviewedForm(model, request.user, initial=initial)
        return render(request, self.template_name, self._context(request, content_type, model, form))

    def post(self, request):
        require(request, 'netbox_reviews.change_reviewitem')
        content_type, model = self._model(request)
        form = forms.MarkReviewedForm(model, request.user, request.POST, request.FILES)
        if not form.is_valid():
            return render(request, self.template_name, self._context(request, content_type, model, form))

        policy = form.cleaned_data['policy']
        chosen = [obj.pk for obj in form.cleaned_data['pk']]
        objects = reports.visible(request.user, model).filter(pk__in=chosen)
        covered = covered_objects(policy)
        covered_pks = set(covered.filter(pk__in=chosen).values_list('pk', flat=True)) if covered is not None else set()
        row_forms = {obj.pk: row for obj, row in form.rows}
        proof = form.cleaned_data.get('proof', ())
        done, skipped = 0, 0
        for obj in objects:
            answers = row_forms.get(obj.pk, form)
            if obj.pk not in covered_pks or not can_review(request.user, policy, obj):
                skipped += 1
                continue
            try:
                item = record_review(
                    policy, obj, request.user, answers.cleaned_data['decision'], answers.cleaned_data['comment'],
                    checks=answers.check_answers, proof=proof,
                )
            except PermissionDenied:
                # The user's permission covers only some reviews, not this one.
                skipped += 1
                continue
            # The other objects share the files saved for the first one.
            proof = list(item.review.proof.all())
            done += 1
        skipped += len(chosen) - objects.count()

        if done:
            messages.success(request, ngettext(
                'Recorded {count} review.', 'Recorded {count} reviews.', done).format(count=done))
        if skipped:
            messages.warning(request, ngettext(
                'Skipped {count} object. The policy does not apply to it, or you do not have permission to '
                'review it.',
                'Skipped {count} objects. The policy does not apply to them, or you do not have permission '
                'to review them.',
                skipped,
            ).format(count=skipped))
        return redirect(safe_return_url(request, policy.get_absolute_url()))
