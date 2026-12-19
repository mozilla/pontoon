import logging

from moz.l10n.formats.fluent import fluent_parse_entry
from moz.l10n.message import message_to_json

from django.db import migrations


log = logging.getLogger(__name__)

BATCH_SIZE = 1000


def reparse(model, rows):
    batch = []
    for row in rows:
        try:
            entry = fluent_parse_entry(row.string)
        except Exception as error:
            # A value can only be rebuilt from a string that the parser accepts.
            # Skipping is better than failing the migration, as the rows left
            # behind are no worse off than before.
            log.warning(f"Skipping {model.__name__} {row.id}: {error}")
            continue
        value = message_to_json(entry.value)
        properties = {
            name: message_to_json(prop) for name, prop in entry.properties.items()
        } or None
        if value != row.value or properties != row.properties:
            row.value = value
            row.properties = properties
            batch.append(row)
            if len(batch) == BATCH_SIZE:
                model.objects.bulk_update(batch, ["value", "properties"])
                batch = []
    if batch:
        model.objects.bulk_update(batch, ["value", "properties"])


def reparse_stale_fluent_values(apps, schema_editor):
    """
    Re-parse Fluent entities and translations whose stored value is stale.

    `0122_reparse_multi_pattern_fluent` and `0135_fix_fluent_function_names`
    each rebuilt the stored values affected by a moz.l10n parser change, but
    moz.l10n 0.15.0 changed the parse output again (the names of selector
    variables, and the `fluent-fn` attribute on plain placeholders) without a
    migration. A stored value then differs from a fresh parse of its own
    `string`, and on the next sync `translations_equal` sees a changed
    translation, creates a duplicate and rejects the editor's one.

    Only a message with an expression can be affected, and every Fluent
    expression is written inside braces, so rows with no `{` in their string
    are skipped. Rows that already match a fresh parse are left untouched.
    """
    Entity = apps.get_model("base", "Entity")
    Translation = apps.get_model("base", "Translation")

    reparse(
        Entity,
        Entity.objects.filter(resource__format="fluent", string__contains="{").iterator(
            chunk_size=BATCH_SIZE
        ),
    )
    reparse(
        Translation,
        Translation.objects.filter(
            entity__resource__format="fluent", string__contains="{"
        ).iterator(chunk_size=BATCH_SIZE),
    )


class Migration(migrations.Migration):
    dependencies = [("base", "0139_userprofile_machinery_autocomplete")]

    operations = [
        migrations.RunPython(
            reparse_stale_fluent_values, reverse_code=migrations.RunPython.noop
        ),
    ]
