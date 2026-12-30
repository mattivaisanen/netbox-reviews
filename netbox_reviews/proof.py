"""
Proof of a review: the documents and screenshots that its reviewers upload.

The files are in NetBox's media storage. NetBox lets every signed-in user
open a media file whose address they know, so the stored names are random and
the pages link to a view that checks permissions first (views/proof.py).
"""
import hashlib
from contextlib import contextmanager
from pathlib import PurePath

from django.core.exceptions import ValidationError
from django.core.files import File
from django.template.defaultfilters import filesizeformat
from django.utils.translation import gettext as _

from .models import ReviewProof
from .settings import get_setting

#: Accepted files, with the content type they are sent back with. Types that
#: can run scripts in the browser, such as HTML and SVG, are left out.
CONTENT_TYPES = {
    '.pdf': 'application/pdf',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.jpeg': 'image/jpeg',
    '.gif': 'image/gif',
    '.webp': 'image/webp',
    '.doc': 'application/msword',
    '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    '.xls': 'application/vnd.ms-excel',
    '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    '.ppt': 'application/vnd.ms-powerpoint',
    '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    '.odt': 'application/vnd.oasis.opendocument.text',
    '.ods': 'application/vnd.oasis.opendocument.spreadsheet',
    '.txt': 'text/plain; charset=utf-8',
    '.csv': 'text/csv; charset=utf-8',
    '.eml': 'message/rfc822',
    '.msg': 'application/vnd.ms-outlook',
}

#: Shown in the browser. The rest is downloaded.
SHOWN = ('.pdf', '.png', '.jpg', '.jpeg', '.gif', '.webp')


def extension(name):
    return PurePath(name).suffix.lower()


def max_size():
    """The largest accepted file, in bytes."""
    return get_setting('max_proof_mb') * 1024 * 1024


def check_file(upload):
    """Raise a ValidationError if the uploaded file cannot be used as proof."""
    if extension(upload.name) not in CONTENT_TYPES:
        raise ValidationError(_('{name} cannot be used as proof. Select a PDF, an image, or an office, text or '
                                'email file.').format(name=upload.name))
    if not upload.size:
        raise ValidationError(_('{name} is empty.').format(name=upload.name))
    if upload.size > max_size():
        raise ValidationError(_('{name} is too large. The maximum size is {size}.').format(
            name=upload.name, size=filesizeformat(max_size()),
        ))


def _short_name(name):
    """The file name, shortened to what the database holds. The extension stays."""
    limit = ReviewProof._meta.get_field('name').max_length
    suffix = PurePath(name).suffix
    return name if len(name) <= limit else name[:limit - len(suffix)] + suffix


@contextmanager
def saved_files():
    """
    A list for the files saved in the block. If the block fails, they are
    deleted: the database undoes its rows, but not the files.
    """
    files = []
    try:
        yield files
    except BaseException:
        for file in files:
            file.storage.delete(file.name)
        raise


def store(review, upload, username, files):
    """
    Save one proof of `review`. `upload` is an uploaded file, or the proof of
    another review marked reviewed at the same time: both then use one file.
    """
    if isinstance(upload, ReviewProof):
        return review.proof.create(
            file=upload.file.name, name=upload.name, size=upload.size, sha256=upload.sha256,
            added_by=username,
        )
    check_file(upload)
    digest = hashlib.sha256()
    for chunk in upload.chunks():
        digest.update(chunk)
    proof = ReviewProof(
        name=_short_name(upload.name), size=upload.size, sha256=digest.hexdigest(), added_by=username,
    )
    proof.file.save(upload.name, File(upload.file), save=False)
    files.append(proof.file)
    # Through the review, so that proof it has already loaded is read again.
    review.proof.add(proof, bulk=False)
    return proof
