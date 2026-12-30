"""The proof of a review: adding, opening and removing its files."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.utils.translation import ngettext
from django.views.generic import View

from utilities.views import TokenConditionalLoginRequiredMixin, register_model_view

from .. import forms
from ..models import Review
from ..proof import CONTENT_TYPES, SHOWN, extension
from ..recording import add_proof, remove_proof
from .reviews import ReviewActionMixin
from .utils import error_text


@register_model_view(Review, 'add_proof', path='add-proof')
class AddProofView(ReviewActionMixin, View):
    """Add files to an open review, without completing it."""
    template_name = 'netbox_reviews/proof_add.html'

    def get(self, request, pk):
        return render(request, self.template_name, {
            'object': self.get_review(request, pk), 'form': forms.AddProofForm(),
        })

    def post(self, request, pk):
        review = self.get_review(request, pk)
        form = forms.AddProofForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                count = len(add_proof(review, request.user, form.cleaned_data['proof']))
                messages.success(request, ngettext(
                    'Added {count} file.', 'Added {count} files.', count).format(count=count))
                return redirect(review.get_absolute_url())
            except (ValidationError, PermissionDenied) as error:
                messages.error(request, error_text(error))
        return render(request, self.template_name, {'object': review, 'form': form})


class RemoveProofView(ReviewActionMixin, View):
    """Remove a file from an open review, after a confirmation."""
    template_name = 'netbox_reviews/proof_remove.html'

    def _proof(self, request, pk, proof_pk):
        return get_object_or_404(self.get_review(request, pk).proof, pk=proof_pk)

    def get(self, request, pk, proof_pk):
        proof = self._proof(request, pk, proof_pk)
        return render(request, self.template_name, {'object': proof.review, 'proof': proof})

    def post(self, request, pk, proof_pk):
        proof = self._proof(request, pk, proof_pk)
        try:
            remove_proof(proof, request.user)
            messages.success(request, _('{name} was removed.').format(name=proof.name))
        except (ValidationError, PermissionDenied) as error:
            messages.error(request, error_text(error))
        return redirect(proof.review.get_absolute_url())


class ProofFileView(TokenConditionalLoginRequiredMixin, View):
    """Open or download a file, for users who may view its review. Also works with an API token."""

    def get(self, request, pk, proof_pk):
        review = get_object_or_404(Review.objects.restrict(request.user, 'view'), pk=pk)
        proof = get_object_or_404(review.proof, pk=proof_pk)
        kind = extension(proof.file.name)
        try:
            content = proof.file.open('rb')
        except FileNotFoundError:
            raise Http404(_('The file is missing from the media storage.'))
        response = FileResponse(
            content, as_attachment=kind not in SHOWN, filename=proof.name,
            content_type=CONTENT_TYPES.get(kind, 'application/octet-stream'),
        )
        # The browser must not guess another type from the content.
        response['X-Content-Type-Options'] = 'nosniff'
        return response
