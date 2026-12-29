"""
Sources and the data read from them. Groups, accounts and memberships are
mirrors of the source: only a group's review settings are edited here.
"""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.generic import View

from netbox.object_actions import AddObject, BulkDelete, BulkEdit, BulkExport, DeleteObject, EditObject
from netbox.views import generic
from utilities.views import ConditionalLoginRequiredMixin, register_model_view

from .. import filtersets, forms, reports, tables
from ..access import allowed
from ..bundles import open_first_reviews, open_review
from ..choices import RoundStatusChoices
from ..models import DirectoryAccount, DirectoryGroup, DirectoryMembership, ReviewItem, Source
from ..notices import review_opened
from ..sources import connector_for
from ..sources.config import missing_settings, settings_problems
from ..sources.jobs import SourceSync
from ..sources.sync import add_groups, sync_source
from .reviews import with_progress
from .utils import error_text, require

MEMBERS_HEADER = (
    'Account', 'Display name', 'Type', 'Enabled', 'Created in source', 'Last logon', 'Password last set',
    'Member since', 'Member since source', 'Email', 'Distinguished name',
)


#
# Sources
#

@register_model_view(Source, 'list', path='', detail=False)
class SourceListView(generic.ObjectListView):
    queryset = Source.objects.annotate(group_count=Count('groups'))
    filterset = filtersets.SourceFilterSet
    filterset_form = forms.SourceFilterForm
    table = tables.SourceTable
    template_name = 'netbox_reviews/source_list.html'
    actions = (AddObject, BulkExport, BulkDelete)

    def get_extra_context(self, request):
        return {
            'settings_problems': settings_problems(),
            # Only the sources this user may see.
            'without_settings': [
                source for source in Source.objects.restrict(request.user, 'view') if missing_settings(source)
            ],
        }


@register_model_view(Source)
class SourceView(generic.ObjectView):
    queryset = Source.objects.all()
    actions = (EditObject, DeleteObject)

    def get_extra_context(self, request, instance):
        connector = connector_for(instance)
        return {
            'problems': connector.problems(),
            'warnings': connector.warnings(),
            'group_count': instance.groups.count(),
            'reviewed_count': instance.groups.filter(policy__isnull=False).count(),
            'account_count': instance.accounts.count(),
            'membership_count': DirectoryMembership.objects.filter(
                group__source=instance, removed_at__isnull=True,
            ).count(),
        }


@register_model_view(Source, 'add', detail=False)
@register_model_view(Source, 'edit')
class SourceEditView(generic.ObjectEditView):
    queryset = Source.objects.all()
    form = forms.SourceForm


@register_model_view(Source, 'delete')
class SourceDeleteView(generic.ObjectDeleteView):
    queryset = Source.objects.all()


@register_model_view(Source, 'bulk_delete', path='delete', detail=False)
class SourceBulkDeleteView(generic.BulkDeleteView):
    queryset = Source.objects.all()
    filterset = filtersets.SourceFilterSet
    table = tables.SourceTable


@register_model_view(Source, 'sync', path='sync')
class SyncNowView(ConditionalLoginRequiredMixin, View):
    """Sync a source now, in the background worker. Needs the "sync" action on sources."""

    def post(self, request, pk):
        require(request, 'netbox_reviews.sync_source')
        source = get_object_or_404(Source.objects.restrict(request.user, 'view').restrict(request.user, 'sync'), pk=pk)
        if problems := connector_for(source).problems():
            messages.error(request, _('The source is not set up correctly: '
                                      '{problems}').format(problems=' '.join(problems)))
            return redirect(source.get_absolute_url())
        job = SourceSync.enqueue(instance=source, user=request.user)
        messages.info(request, _('The sync was started. The job page shows its progress.'))
        return redirect(job.get_absolute_url())


@register_model_view(Source, 'add_groups', path='add-groups')
class AddGroupsView(ConditionalLoginRequiredMixin, View):
    """
    Find groups in the source by name and add the ticked ones. Only added
    groups are kept in NetBox and synced, however many the source holds.
    """
    template_name = 'netbox_reviews/add_groups.html'

    def _source(self, request, pk):
        require(request, 'netbox_reviews.add_directorygroup')
        return get_object_or_404(Source.objects.restrict(request.user, 'view'), pk=pk)

    def get(self, request, pk):
        return self._page(request, self._source(request, pk), forms.AddGroupsForm())

    def _page(self, request, source, add_form, picked=()):
        """The search and its results. `picked` are the external IDs to show ticked."""
        connector = connector_for(source)
        if problems := connector.problems():
            messages.error(request, _('The source is not set up correctly: '
                                      '{problems}').format(problems=' '.join(problems)))
            return redirect(source.get_absolute_url())
        search_form = forms.FindGroupsForm(request.GET or None)
        results, more = [], False
        if search_form.is_valid():
            try:
                with connector:
                    results, more = connector.find_groups(search_form.cleaned_data['q'])
            except Exception as error:
                messages.error(request, error_text(error))
            added = set(DirectoryGroup.objects.filter(
                source=source, external_id__in=[str(entry.object_guid) for entry in results],
            ).values_list('external_id', flat=True))
            for entry in results:
                entry.added = str(entry.object_guid) in added
                entry.picked = str(entry.object_guid) in picked
        return render(request, self.template_name, {
            'object': source,
            'search_form': search_form,
            'add_form': add_form,
            'results': results,
            'more': more,
        })

    def post(self, request, pk):
        source = self._source(request, pk)
        form = forms.AddGroupsForm(request.POST)
        if not form.is_valid():
            messages.error(request, _('Correct the review settings.'))
            return self._page(request, source, form, picked=request.POST.getlist('guid'))
        connector = connector_for(source)
        try:
            # Read each group again: only what the source says is stored.
            with connector:
                entries = [entry for entry in map(connector.fetch_group, request.POST.getlist('guid')) if entry]
            groups, result = add_groups(source, entries, **form.group_settings())
        except Exception as error:
            messages.error(request, error_text(error))
            return redirect(request.get_full_path())
        for error in result.errors:
            messages.error(request, error)
        messages.success(request, ngettext(
            'Added {count} group.', 'Added {count} groups.', len(groups),
        ).format(count=len(groups)))
        self._first_reviews(request, form, groups)
        if len(groups) == 1:
            return redirect(groups[0].get_absolute_url())
        return redirect(f"{source.get_absolute_url()}")

    def _first_reviews(self, request, form, groups):
        """Open the first reviews chosen to start now, and say when the others start."""
        data = form.cleaned_data
        if not groups or data['policy'] is None:
            return
        if data['first_review_at'] is None:
            messages.info(request, _('This policy does not review each group separately, so its schedule '
                                     'does not change.'))
        elif not data['policy'].enabled:
            messages.info(request, _('This policy is disabled. No reviews open until you enable it.'))
        elif data['first_review'] == forms.FIRST_NOW:
            # Without the permission to open reviews, the background job opens them as the system.
            opened = []
            if request.user.has_perm('netbox_reviews.add_review'):
                try:
                    opened = open_first_reviews(groups, user=request.user)
                except PermissionDenied:
                    pass
            for review in opened:
                review_opened(review)
            if opened:
                messages.success(request, ngettext(
                    'Opened {count} review.', 'Opened {count} reviews.', len(opened),
                ).format(count=len(opened)))
            if len(opened) < len(groups):
                messages.info(request, _('The other first reviews open in the background after the members '
                                         'are read.')
                              if opened else _('The first review opens in the background after the members '
                                               'are read.'))


#
# Groups
#

@register_model_view(DirectoryGroup, 'list', path='', detail=False)
class DirectoryGroupListView(generic.ObjectListView):
    queryset = DirectoryGroup.objects.select_related('source', 'policy', 'reviewer', 'reviewer_group').annotate(
        members=Count('memberships', filter=Q(memberships__removed_at__isnull=True)),
    )
    filterset = filtersets.DirectoryGroupFilterSet
    filterset_form = forms.DirectoryGroupFilterForm
    table = tables.DirectoryGroupTable
    # Groups come from a source (Add Groups on the source's page), so there is no Add or Import.
    actions = (BulkExport, BulkEdit, BulkDelete)


@register_model_view(DirectoryGroup)
class DirectoryGroupView(generic.ObjectView):
    queryset = DirectoryGroup.objects.select_related('source', 'policy', 'reviewer', 'reviewer_group')
    actions = (EditObject, DeleteObject)

    def get_extra_context(self, request, instance):
        memberships = instance.memberships.filter(removed_at__isnull=True).select_related('account')
        member_table = tables.DirectoryMembershipTable(memberships, exclude=('group',))
        member_table.configure(request)
        reviews = with_progress(
            instance.policy.reviews.restrict(request.user, 'view').filter(bundle_key=f'group:{instance.pk}'),
        ) if instance.policy else None
        review_table = None
        if reviews is not None:
            review_table = tables.ReviewTable(reviews.select_related('policy'), exclude=('policy', 'bundle_repr'))
            review_table.configure(request)
        return {
            'member_count': memberships.count(),
            'member_table': member_table,
            'review_table': review_table,
            'open_review': reviews.filter(status=RoundStatusChoices.OPEN).first() if reviews is not None else None,
            'excel': reports.excel_available(),
        }


@register_model_view(DirectoryGroup, 'edit')
class DirectoryGroupEditView(generic.ObjectEditView):
    queryset = DirectoryGroup.objects.all()
    form = forms.DirectoryGroupForm


@register_model_view(DirectoryGroup, 'delete')
class DirectoryGroupDeleteView(generic.ObjectDeleteView):
    queryset = DirectoryGroup.objects.all()


@register_model_view(DirectoryGroup, 'bulk_edit', path='edit', detail=False)
class DirectoryGroupBulkEditView(generic.BulkEditView):
    queryset = DirectoryGroup.objects.all()
    filterset = filtersets.DirectoryGroupFilterSet
    table = tables.DirectoryGroupTable
    form = forms.DirectoryGroupBulkEditForm


@register_model_view(DirectoryGroup, 'bulk_delete', path='delete', detail=False)
class DirectoryGroupBulkDeleteView(generic.BulkDeleteView):
    queryset = DirectoryGroup.objects.all()
    filterset = filtersets.DirectoryGroupFilterSet
    table = tables.DirectoryGroupTable


@register_model_view(DirectoryGroup, 'members_report', path='members')
class MembersReportView(ConditionalLoginRequiredMixin, View):
    """Current members of a group as CSV or Excel (?format=csv|xlsx)."""

    def get(self, request, pk):
        require(request, 'netbox_reviews.view_directorygroup', 'netbox_reviews.view_directorymembership')
        group = get_object_or_404(DirectoryGroup.objects.restrict(request.user, 'view'), pk=pk)
        rows = []
        for membership in group.memberships.filter(removed_at__isnull=True).select_related('account').order_by(
            'account__sam_account_name',
        ):
            account = membership.account
            rows.append((
                account.sam_account_name, account.display_name, account.get_account_type_display(),
                '' if account.enabled is None else ('Yes' if account.enabled else 'No'),
                reports.as_text(account.when_created), reports.as_text(account.last_logon),
                reports.as_text(account.password_last_set), reports.as_text(membership.member_since),
                membership.get_member_since_source_display(), account.email, account.distinguished_name,
            ))
        if request.GET.get('format') == 'xlsx' and reports.excel_available():
            return reports.file_response(
                reports.filename(group.name, 'members', extension='xlsx'),
                reports.workbook_bytes([(_('Group'), group.name), (_('Source'), str(group.source))],
                                       [(_('Members'), MEMBERS_HEADER, rows)]),
                reports.XLSX_TYPE,
            )
        return reports.csv_response(reports.filename(group.name, 'members', extension='csv'), MEMBERS_HEADER, rows)


@register_model_view(DirectoryGroup, 'start_review', path='start-review')
class StartGroupReviewView(ConditionalLoginRequiredMixin, View):
    """Read the group's members fresh from the source and open a review of them now."""

    def post(self, request, pk):
        require(request, 'netbox_reviews.add_review')
        group = get_object_or_404(DirectoryGroup.objects.restrict(request.user, 'view'), pk=pk)
        if group.policy is None or not allowed(request.user, 'view', group.policy):
            messages.error(request, _('Select a review policy for the group first.'))
            return redirect(group.get_absolute_url())
        result = sync_source(group.source, groups=[group])
        if result.errors:
            messages.warning(request, _('The source could not be read, so the members from the last sync are '
                                        'used. ({error})')
                             .format(error='; '.join(result.errors)))
        try:
            review = open_review(group.policy, f'group:{group.pk}', user=request.user)
        except ValidationError as error:
            messages.error(request, error_text(error))
            return redirect(group.get_absolute_url())
        review_opened(review)
        messages.success(request, _('The review was opened.'))
        return redirect(review.get_absolute_url())


#
# Accounts and memberships (mirrors of the source, read-only here)
#

@register_model_view(DirectoryAccount, 'list', path='', detail=False)
class DirectoryAccountListView(generic.ObjectListView):
    queryset = DirectoryAccount.objects.select_related('source')
    filterset = filtersets.DirectoryAccountFilterSet
    filterset_form = forms.DirectoryAccountFilterForm
    table = tables.DirectoryAccountTable
    actions = (BulkExport,)


@register_model_view(DirectoryAccount)
class DirectoryAccountView(generic.ObjectView):
    queryset = DirectoryAccount.objects.select_related('source')
    actions = ()

    def get_extra_context(self, request, instance):
        table = tables.DirectoryMembershipTable(
            instance.memberships.select_related('group'), exclude=('account', 'display_name'),
        )
        table.configure(request)
        decisions = ReviewItem.objects.restrict(request.user, 'view').filter(
            object_type__app_label='netbox_reviews', object_type__model='directorymembership',
            object_id__in=instance.memberships.values('pk'),
        ).select_related('review').order_by('-review__created')
        return {'membership_table': table, 'decisions': decisions}


@register_model_view(DirectoryMembership, 'list', path='', detail=False)
class DirectoryMembershipListView(generic.ObjectListView):
    queryset = DirectoryMembership.objects.select_related('group', 'account')
    filterset = filtersets.DirectoryMembershipFilterSet
    filterset_form = forms.DirectoryMembershipFilterForm
    table = tables.DirectoryMembershipTable
    actions = (BulkExport,)


@register_model_view(DirectoryMembership)
class DirectoryMembershipView(generic.ObjectView):
    queryset = DirectoryMembership.objects.select_related('group', 'account', 'group__source')
    actions = ()
