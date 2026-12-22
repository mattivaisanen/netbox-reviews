"""
Which values never belong in a review. Reviews keep a copy of the object's
data, and are read by more people than the object itself, so passwords,
keys and the like are left out of the copy.
"""
import re

# Matched anywhere in a field name, so custom fields such as "admin_password"
# and nested keys such as "aws_secret_access_key" are covered too.
SECRET_NAME = re.compile(
    r'psk|passw|passphrase|secret|credential|token|additional_headers|(auth|private|pre_?shared|api|access)_?key',
    re.IGNORECASE,
)


def is_secret(name):
    """True if a field of this name may hold a secret."""
    return bool(SECRET_NAME.search(str(name)))


def without_secrets(data):
    """A copy of serialized object data with secret fields left out, at any depth."""
    if isinstance(data, dict):
        return {key: without_secrets(value) for key, value in data.items() if not is_secret(key)}
    if isinstance(data, list):
        return [without_secrets(value) for value in data]
    return data
