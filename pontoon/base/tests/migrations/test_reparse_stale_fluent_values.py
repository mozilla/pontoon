from importlib import import_module

import pytest

from django.apps import apps

from pontoon.base.models import Entity, Resource, Translation
from pontoon.test import factories


migration = import_module("pontoon.base.migrations.0140_reparse_stale_fluent_values")

PLURAL = """hours-plural =
    { $hours ->
        [one] { $hours } hour
       *[other] { $hours } hours
    }
"""


def make_stale(value):
    """Reshape a value as moz.l10n before 0.15.0 stored it."""
    stale = {**value}
    stale["sel"] = ["hours_1"]
    stale["decl"] = {
        "hours_1": {
            **value["decl"]["hours"],
            "attr": {"fluent-fn": "NUMBER"},
        }
    }
    return stale


@pytest.mark.django_db
def test_stale_fluent_values_are_reparsed():
    resource = factories.ResourceFactory(format=Resource.Format.FLUENT)
    entity = factories.EntityFactory(resource=resource, string=PLURAL)
    translation = factories.TranslationFactory(
        entity=entity, string=PLURAL, value=entity.value
    )
    fresh = entity.value
    assert fresh["sel"] == ["hours"]

    Entity.objects.filter(pk=entity.pk).update(value=make_stale(fresh))
    Translation.objects.filter(pk=translation.pk).update(value=make_stale(fresh))

    migration.reparse_stale_fluent_values(apps, None)

    entity.refresh_from_db()
    translation.refresh_from_db()
    assert entity.value == fresh
    assert translation.value == fresh


@pytest.mark.django_db
def test_up_to_date_and_non_fluent_rows_are_not_touched():
    resource = factories.ResourceFactory(format=Resource.Format.FLUENT)
    current = factories.EntityFactory(resource=resource, string=PLURAL)
    plain = factories.EntityFactory(resource=resource, string="plain = Plain text\n")
    gettext = factories.EntityFactory(string="hours = { $hours }\n")
    gettext.value = ["stored as is"]
    gettext.save()

    migration.reparse_stale_fluent_values(apps, None)

    for entity, value in (
        (current, current.value),
        (plain, plain.value),
        (gettext, ["stored as is"]),
    ):
        entity.refresh_from_db()
        assert entity.value == value
