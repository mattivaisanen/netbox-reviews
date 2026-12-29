"""
A policy's filter as rows a person can read and edit: "Include, Role, Router".

The policy still stores a NetBox list filter ("role_id=3&status__n=offline",
see filters.py). This module turns that text into rows and back. The fields
offered are those of the object type's own Filters tab in NetBox, so plugins'
types and custom fields work too. What the rows cannot show stays text, so no
part of a filter is ever lost.
"""
from collections import OrderedDict
from dataclasses import dataclass, field

import django_filters
from django import forms
from django.http import QueryDict
from django.urls import NoReverseMatch
from django.utils.text import capfirst
from django.utils.translation import gettext as _

from extras.models import Tag
from netbox.registry import registry
from utilities.forms.fields import DynamicModelMultipleChoiceField, TagFilterField
from utilities.views import get_action_url

from .filters import filterset_for, parse

INCLUDE, EXCLUDE = 'include', 'exclude'

#: What a row's value is: objects, fixed choices, yes or no, or a text.
OBJECTS, CHOICES, BOOLEAN, TEXT = 'objects', 'choices', 'boolean', 'text'

#: Fields of a Filters tab that do not describe the object.
NOT_CONDITIONS = ('q', 'filter_id')


@dataclass
class Condition:
    """One entry of the rows' field menu."""
    name: str
    label: str
    group: str
    kind: str
    include: str  # the filter parameter of an Include row
    exclude: str = ''  # the same for Exclude; blank if the field cannot be excluded
    multiple: bool = True
    model: type = None
    to_field: str = 'pk'
    choices: list = field(default_factory=list)

    def param(self, mode):
        return self.exclude if mode == EXCLUDE else self.include

    def objects(self, user):
        """The objects this condition can name (for kind OBJECTS)."""
        queryset = self.model.objects.all()
        return queryset.restrict(user, 'view') if user and hasattr(queryset, 'restrict') else queryset

    def form_field(self, user):
        """The form field for the row's value."""
        if self.kind == OBJECTS:
            return DynamicModelMultipleChoiceField(
                queryset=self.objects(user), required=False, label=self.label,
                to_field_name=None if self.to_field == 'pk' else self.to_field,
                context=None if self.to_field == 'pk' else {'value': self.to_field},
            )
        if self.kind == TEXT:
            return forms.CharField(required=False, label=self.label)
        if self.multiple:
            return forms.MultipleChoiceField(choices=self.choices, required=False, label=self.label)
        return forms.ChoiceField(choices=[('', '---------'), *self.choices], required=False, label=self.label)

    def names(self, values, user):
        """{value: display text} of the values that exist and that `user` may view."""
        if self.kind == TEXT:
            return {value: value for value in values}
        if self.kind == OBJECTS:
            if self.to_field == 'pk':
                values = [value for value in values if value.isdecimal()]
            found = self.objects(user).filter(**{f'{self.to_field}__in': values})
            return {str(getattr(obj, self.to_field)): str(obj) for obj in found}
        labels = {str(value): str(label) for value, label in _flat(self.choices)}
        return {value: labels[value] for value in values if value in labels}


@dataclass
class Row:
    """One row: a mode, a condition and its values. A row being filled in has no condition or no values yet."""
    mode: str = INCLUDE
    condition: Condition = None
    values: list = field(default_factory=list)
    names: list = field(default_factory=list)


def _flat(choices):
    """Choices without their groups."""
    for value, label in choices:
        if isinstance(label, (list, tuple)):
            yield from label
        else:
            yield value, label


def _field_groups(form):
    """{field name: heading} from the fieldsets of a filter form."""
    groups = {}
    for fieldset in getattr(form, 'fieldsets', ()):
        for item in fieldset.items:
            # A plain name, or NetBox's InlineFields and TabbedGroups.
            names = [item] if isinstance(item, str) else [
                *getattr(item, 'fields', ()),
                *(name for tab in getattr(item, 'groups', ()) for name in getattr(tab, 'items', ())),
            ]
            groups.update({name: str(fieldset.name or _('General')) for name in names if isinstance(name, str)})
    return groups


def _filter_form(model):
    """The form of the Filters tab of the model's list page, or None."""
    views = registry['views'].get(model._meta.app_label, {}).get(model._meta.model_name, ())
    for view in views:
        if view['name'] == 'list' and (form := getattr(view['view'], 'filterset_form', None)):
            return form()
    return None


def _has_api(model):
    """Object fields search through the REST API, so the model must have one."""
    try:
        return bool(get_action_url(model, action='list', rest_api=True))
    except NoReverseMatch:
        return False


def conditions_for(model):
    """{name: Condition} of everything a row can say about objects of `model`, in menu order."""
    filterset_class = filterset_for(model)
    if filterset_class is None:
        return OrderedDict()
    filters = filterset_class({}, model.objects.none()).filters
    form = _filter_form(model)
    groups = _field_groups(form)
    found = []

    # In the order of the Filters tab; custom fields are in no fieldset and come last.
    order = list(groups)
    names = sorted(form.fields if form else (), key=lambda n: order.index(n) if n in groups else len(order))
    for name in names:
        form_field = form.fields[name]
        if name in NOT_CONDITIONS or name not in filters:
            continue
        exclude = f'{name}__n' if f'{name}__n' in filters else ''
        entry = {
            'name': name, 'label': str(form_field.label or name), 'group': groups.get(name, _('Custom Fields')),
            'include': name, 'exclude': exclude,
        }
        if isinstance(form_field, TagFilterField):
            # "tag" means every tag named. Rows mean any of them, as for the other fields.
            if 'tag_id__any' in filters and 'tag_id__n' in filters:
                found.append(Condition(**{
                    **entry, 'name': 'tag_id', 'include': 'tag_id__any', 'exclude': 'tag_id__n',
                }, kind=OBJECTS, model=Tag))
        elif isinstance(form_field, DynamicModelMultipleChoiceField):
            if _has_api(form_field.model):
                found.append(Condition(
                    **entry, kind=OBJECTS, model=form_field.model, to_field=form_field.to_field_name or 'pk',
                ))
        elif isinstance(form_field, forms.NullBooleanField):
            if isinstance(filters[name], django_filters.BooleanFilter):
                found.append(Condition(**{**entry, 'exclude': ''}, kind=BOOLEAN, multiple=False,
                                       choices=[('true', _('Yes')), ('false', _('No'))]))
        elif isinstance(form_field, forms.ChoiceField):
            found.append(Condition(
                **entry, kind=CHOICES, choices=[choice for choice in form_field.choices if choice[0]],
                # Some filters read only one value, even where NetBox's form accepts several.
                multiple=isinstance(filters[name], django_filters.MultipleChoiceFilter),
            ))

    if 'name__ic' in filters and 'name__nic' in filters:
        found.insert(0, Condition(
            name='name', label=_('Name contains'), group=_('General'), kind=TEXT, include='name__ic',
            exclude='name__nic',
        ))
    if 'id' in filters and 'id__n' in filters and _has_api(model):
        found.append(Condition(
            name='id', label=capfirst(model._meta.verbose_name_plural), group=_('Specific objects'), kind=OBJECTS,
            include='id', exclude='id__n', model=model,
        ))
    return OrderedDict((condition.name, condition) for condition in found)


def menu(conditions, mode):
    """The field menu of a row, as [(heading, [Condition])]."""
    groups = OrderedDict()
    for condition in conditions.values():
        if condition.param(mode):
            groups.setdefault(condition.group, []).append(condition)
    return list(groups.items())


def _slug_condition(model, conditions, key):
    """
    (condition, mode, slug field) for a filter by slug or name that a row can
    show by ID, such as "role=router" for the condition "role_id".
    """
    name, _sep, negated = key.partition('__')
    condition = conditions.get(f'{name}_id')
    if condition is None or condition.kind != OBJECTS or negated not in ('', 'n'):
        return None
    filters = filterset_for(model)({}, model.objects.none()).filters
    by_slug, by_id = filters.get(name), filters.get(f'{name}_id')
    to_field = by_slug.extra.get('to_field_name') if by_slug else None
    if not to_field or type(by_slug) is not type(by_id) and condition.model is not Tag:
        return None
    if getattr(by_slug.extra.get('queryset'), 'model', None) is not condition.model:
        return None
    mode = EXCLUDE if negated else INCLUDE
    return (condition, mode, to_field) if condition.param(mode) else None


def _read(model, conditions, key, values, user):
    """The rows that say the same as `key` with `values`, or None if no row can."""
    for condition in conditions.values():
        mode = {condition.include: INCLUDE, condition.exclude: EXCLUDE}.get(key)
        if mode:
            break
    else:
        # "tag=a&tag=b" means both tags, which one row cannot say; one tag it can.
        by_tag = key in ('tag', 'tag_id')
        if by_tag and len(values) > 1:
            return None
        if key == 'tag_id' and 'tag_id' in conditions:
            condition, mode = conditions['tag_id'], INCLUDE
        elif slug := _slug_condition(model, conditions, key):
            condition, mode, to_field = slug
            objects = condition.objects(user).filter(**{f'{to_field}__in': values})
            if len(objects) != len(set(values)):
                return None
            values = [str(obj.pk) for obj in objects]
        else:
            return None
    if condition.kind == BOOLEAN:
        values = [value.lower() for value in values]
    if not values or (not condition.multiple and len(values) > 1):
        return None
    names = condition.names(values, user)
    if any(not value or value not in names for value in values):
        # Deleted, not viewable or misspelled: leave it as text, so that saving does not drop it.
        return None
    values = list(dict.fromkeys(values))
    if condition.kind == TEXT:
        return [Row(mode, condition, [value], [value]) for value in values]
    return [Row(mode, condition, values, [names[value] for value in values])]


def split(model, text, user=None):
    """(rows, the rest of the filter as text) of a filter. The rest is what rows cannot show."""
    query = parse(text)
    conditions = conditions_for(model)
    rows, rest, used = [], QueryDict(mutable=True), set()
    for key, values in query.lists():
        found = _read(model, conditions, key, values, user)
        # The same condition by slug and by ID at once means both, which one merged row would change.
        params = {row.condition.param(row.mode) for row in found or ()}
        if found and not params & (used | set(query) - {key}):
            rows += found
            used |= params
        else:
            rest.setlist(key, values)
    # Unchanged when there are no rows, however it was typed.
    return rows, rest.urlencode() if rows else (text or '').strip()


def join(rows, rest=''):
    """The filter text of rows and the rest. Rows of the same field and mode are read as one."""
    if not any(row.values for row in rows):
        return (rest or '').strip()
    query = QueryDict(mutable=True)
    for row in rows:
        for value in row.values:
            if value not in query.getlist(row.condition.param(row.mode)):
                query.appendlist(row.condition.param(row.mode), value)
    for key, values in parse(rest).lists():
        for value in values:
            query.appendlist(key, value)
    return query.urlencode()


def describe(model, text, user=None):
    """(rows, the rest as text) to show a filter in words. Every row has its names."""
    rows, rest = split(model, text, user)
    # Several texts of one field are one line: "Name contains: core or edge".
    lines = OrderedDict()
    for row in rows:
        line = lines.setdefault((row.mode, row.condition.name), Row(row.mode, row.condition))
        line.values += row.values
        line.names += row.names
    return sorted(lines.values(), key=lambda line: line.mode == EXCLUDE), rest


def same_filter(model, one, other, user=None):
    """Whether two filters say the same, for example one by slug and one by ID."""
    def normal(text):
        return {key: set(values) for key, values in parse(join(*split(model, text, user))).lists()}
    return normal(one) == normal(other)


#
# Rows sent with the form
#

def value_name(mode, name):
    """The input name of a row's value: "filter__include__role_id"."""
    return f'filter__{mode}__{name}'


def sent_type(data):
    """The object type that the rows were made for, or None if the form was sent without rows (by a script)."""
    return next(iter(_getlist(data, 'filter_type')), None)


def _getlist(data, key):
    """The values of a key in a QueryDict or in the plain dict a form gets as `initial`."""
    if hasattr(data, 'getlist'):
        return data.getlist(key)
    value = data.get(key, [])
    return value if isinstance(value, list) else [value]


def last_value(data, key):
    """The single value of a key, or a blank text."""
    return next(reversed(_getlist(data, key)), '')


def sent_rows(model, data):
    """The rows sent with the form, also those without a value."""
    conditions = conditions_for(model)
    rows, seen = [], set()
    for mode, name in zip(_getlist(data, 'filter_mode'), _getlist(data, 'filter_field')):
        condition = conditions.get(name)
        if condition is None or not condition.param(mode) or (mode, name) in seen:
            continue
        seen.add((mode, name))
        values = [value.strip() for value in _getlist(data, value_name(mode, name)) if value.strip()]
        if condition.kind == TEXT and values:
            rows += [Row(mode, condition, [value]) for value in values]
        else:
            rows.append(Row(mode, condition, values))
    return rows
