"""Reads PLUGINS_CONFIG['netbox_reviews'] and warns about wrong values. See docs/configuration.md."""
from django.core.checks import Warning, register

from netbox.plugins.utils import get_plugin_config

PLUGIN = 'netbox_reviews'

# What each setting must be: (test, how to say it).
RULES = {
    'notifications': (lambda value: isinstance(value, bool), 'True or False'),
    'journal': (lambda value: isinstance(value, bool), 'True or False'),
    'sources': (
        lambda value: isinstance(value, dict) and all(isinstance(item, dict) for item in value.values()),
        'a dictionary with one dictionary of settings per source',
    ),
    'stale_logon_days': (lambda value: type(value) is int and value > 0, 'a whole number above 0'),
    'sync_timeout': (lambda value: type(value) is int and value > 0, 'a whole number of seconds above 0'),
    'signature_lines': (
        lambda value: isinstance(value, (list, tuple)) and all(isinstance(line, str) for line in value),
        'a list of texts',
    ),
    'max_proof_mb': (lambda value: type(value) is int and value > 0, 'a whole number of megabytes above 0'),
}


def is_valid(name):
    """True if the configured value can be used."""
    return RULES[name][0](get_plugin_config(PLUGIN, name))


def get_setting(name):
    """The configured value, or the default if the configured one cannot be used."""
    from . import config

    return get_plugin_config(PLUGIN, name) if is_valid(name) else config.default_settings[name]


@register()
def check_settings(app_configs, **kwargs):
    """Runs with manage.py commands such as migrate. No database queries."""
    return [
        Warning(f'{PLUGIN}: {name} must be {expected}. The default is used.', id=f'{PLUGIN}.W{number:03}')
        for number, (name, (_, expected)) in enumerate(RULES.items(), start=1)
        if not is_valid(name)
    ]
