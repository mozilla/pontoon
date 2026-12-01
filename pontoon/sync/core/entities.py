import logging

from collections import defaultdict
from datetime import datetime
from os.path import exists, isfile, join, relpath
from typing import Any

from moz.l10n.formats import Format as L10nFormat
from moz.l10n.formats.xliff import xliff_is_xcode
from moz.l10n.model import Entry, Id as L10nId, Message, Resource as L10nResource
from moz.l10n.paths import L10nConfigPaths, L10nDiscoverPaths
from moz.l10n.resource import parse_resource

from django.db import transaction
from django.db.models import Q

from pontoon.base.models import (
    Entity,
    Locale,
    Project,
    Resource,
    Section,
    TranslatedResource,
)
from pontoon.sync.core.checkout import Checkout, Checkouts
from pontoon.sync.core.paths import add_newly_configured_files
from pontoon.sync.formats import as_entity


log = logging.getLogger(__name__)

MASS_REMOVAL_THRESHOLD = 0.9


def sync_resources_from_repo(
    project: Project,
    locale_map: dict[str, Locale],
    checkouts: Checkouts,
    paths: L10nConfigPaths | L10nDiscoverPaths,
    now: datetime,
) -> tuple[int, set[str], set[str], bool]:
    """
    `(added_entities_count, changed_source_paths, removed_source_paths, translated_resources_changed)`
    """
    checkout = checkouts.source
    if not checkout.changed and not checkout.removed and not checkout.renamed:
        return 0, set(), set(), False
    log.info(f"[{project.slug}] Syncing entities from repo...")
    renamed_db_paths = {
        get_db_path(paths, join(checkout.path, old_path)): get_db_path(
            paths, join(checkout.path, new_path)
        )
        for old_path, new_path in checkout.renamed
    }
    config_db_paths_with_renames: set[str] = set()
    if isinstance(paths, L10nConfigPaths):
        config_db_paths_with_renames = {
            renamed_db_paths.get(path, path)
            for path in project.resources.current().values_list("path", flat=True)
        }
        add_newly_configured_files(
            project, checkouts, paths, config_db_paths_with_renames
        )
    # db_path -> parsed_resource
    updates: dict[str, L10nResource[Message]] = {}
    source_paths = set(paths.ref_paths)
    source_plurals = ["one", "other"]
    for co_path in checkout.changed:
        path = join(checkout.path, co_path)
        if path in source_paths and exists(path):
            db_path = get_db_path(paths, path)
            try:
                res = parse_resource(
                    path,
                    gettext_plurals=source_plurals,
                    gettext_skip_obsolete=True,
                    xliff_source_entries=True,
                )
                assert res.format
                # XLIFF templates _should_ not contain <target> elements,
                # but if they do, we strip them out.
                if res.format == L10nFormat.xliff:
                    for entry in res.all_entries():
                        entry.del_meta("target")
                try:
                    Resource.Format(res.format.name)
                    updates[db_path] = res
                except ValueError:
                    log.error(
                        f"[{project.slug}:{db_path}] Skipping resource with unsupported format: {res.format.name}"
                    )
            except Exception as error:
                log.error(
                    f"[{project.slug}:{db_path}] Skipping resource with parse error: {error}"
                )

    with transaction.atomic():
        renamed_paths = rename_resources(project, renamed_db_paths)
        removed_paths = remove_resources(
            project, paths, checkout, config_db_paths_with_renames, now
        )
        old_res_added_ent_count, changed_paths = update_resources(project, updates, now)
        new_res_added_ent_count, added_paths = add_resources(
            project, updates, changed_paths, now
        )
        tr_changed = update_translated_resources(project, locale_map, paths)

    return (
        old_res_added_ent_count + new_res_added_ent_count,
        renamed_paths | changed_paths | added_paths,
        removed_paths,
        tr_changed,
    )


def rename_resources(project: Project, renamed_db_paths: dict[str, str]) -> set[str]:
    if not renamed_db_paths:
        return set()
    renamed_resources = project.resources.filter(path__in=renamed_db_paths.keys())
    for res in renamed_resources:
        new_db_path = renamed_db_paths[res.path]
        log.info(f"[{project.slug}:{res.path}] Rename as {new_db_path}")
        res.path = new_db_path
    Resource.objects.bulk_update(renamed_resources, ["path"])
    return set(renamed_db_paths.values())


def add_unreferenced_paths(
    project: Project,
    paths: L10nConfigPaths,
    config_db_paths_with_renames: set[str],
    removed_paths: set[str],
) -> None:
    ref_db_paths = {get_db_path(paths, ref_path) for ref_path in paths.ref_paths}
    unreferenced_paths = config_db_paths_with_renames - ref_db_paths
    if len(unreferenced_paths) > MASS_REMOVAL_THRESHOLD * len(
        config_db_paths_with_renames
    ):
        log.warning(
            f"[{project.slug}] Not removing {len(unreferenced_paths)} of {len(config_db_paths_with_renames)} source files missing from the project configuration, check its reference paths"
        )
    else:
        removed_paths.update(unreferenced_paths)


def remove_resources(
    project: Project,
    paths: L10nConfigPaths | L10nDiscoverPaths,
    checkout: Checkout,
    config_db_paths_with_renames: set[str],
    now: datetime,
) -> set[str]:
    removed_paths = {
        get_db_path(paths, join(checkout.path, co_path)) for co_path in checkout.removed
    }
    if isinstance(paths, L10nConfigPaths):
        add_unreferenced_paths(
            project, paths, config_db_paths_with_renames, removed_paths
        )
    if not removed_paths:
        return set()
    removed_resources = project.resources.filter(path__in=removed_paths)
    removed_db_paths = {res.path for res in removed_resources}
    if removed_db_paths:
        removed_resources.mark_as_obsolete(now)
        rm_count = len(removed_db_paths)
        str_source_files = "source file" if rm_count == 1 else "source files"
        log.info(
            f"[{project.slug}] Removed {rm_count} {str_source_files}: {', '.join(removed_db_paths)}"
        )
    return removed_db_paths


def update_resources(
    project: Project,
    updates: dict[str, L10nResource[Message]],
    now: datetime,
) -> tuple[int, set[str]]:
    changed_resources: dict[int, Resource] | None = (
        {res.pk: res for res in project.resources.filter(path__in=updates.keys())}
        if updates
        else None
    )
    if not changed_resources:
        return 0, set()

    # De-obsolete any resources that were previously marked obsolete
    deobsoletion_paths = [
        res.path for res in changed_resources.values() if res.obsolete
    ]
    if deobsoletion_paths:
        Resource.objects.filter(project=project, path__in=deobsoletion_paths).update(
            obsolete=False
        )
        log.info(
            f"[{project.slug}] De-obsoleted source files: {', '.join(deobsoletion_paths)}"
        )

    changed_res_paths: set[str] = {res.path for res in changed_resources.values()}
    log.info(f"[{project.slug}] Changed source files: {', '.join(changed_res_paths)}")

    # Most Entity.section fields are deferred; use prev_sections instead when required.
    prev_entities: dict[tuple[str, L10nId], Entity] = {
        (changed_resources[e.resource_id].path, tuple(e.key)): e
        for e in Entity.objects.filter(resource__in=changed_resources, obsolete=False)
        .select_related("section")
        .defer(
            "section__key", "section__comment", "section__meta", "section__resource_id"
        )
        .iterator()
    }
    prev_sections: dict[tuple[str, L10nId, str], Section] = {
        (changed_resources[s.resource_id].path, tuple(s.key), s.comment): s
        for s in Section.objects.filter(resource__in=changed_resources).iterator()
    }

    mod_resources: list[Resource] = []
    new_sections: list[Section] = []
    mod_sections: list[Section] = []
    keep_sections: list[Section] = []
    next_entities: dict[tuple[str, L10nId], Entity] = {}
    for db_res in changed_resources.values():
        l10n_res = updates[db_res.path]
        if (
            # In practice, the resource format can only change when an XCode XLIFF file
            # has been migrated (base/0096) as `XLIFF`, but is later re-parsed as `XCODE`.
            model_update(db_res, "format", get_res_format(l10n_res))
            + model_update(db_res, "comment", l10n_res.comment)
            + model_update(db_res, "meta", [[m.key, m.value] for m in l10n_res.meta])
        ):
            mod_resources.append(db_res)

        idx = 0
        for l10n_section in l10n_res.sections:
            section_key = (db_res.path, l10n_section.id, l10n_section.comment)
            section_meta = [[m.key, m.value] for m in l10n_section.meta]
            db_section = prev_sections.get(section_key, None)
            if db_section is None:
                db_section = Section(
                    resource=db_res,
                    key=l10n_section.id,
                    meta=section_meta,
                    comment=l10n_section.comment,
                )
                new_sections.append(db_section)
            elif db_section.meta != section_meta:
                db_section.meta = section_meta
                mod_sections.append(db_section)
            has_entries = False
            for entry in l10n_section.entries:
                if isinstance(entry, Entry):
                    next_entities[db_res.path, l10n_section.id + entry.id] = as_entity(
                        l10n_res.format,
                        l10n_section.id,
                        entry,
                        date_created=now,
                        order=idx,
                        resource=db_res,
                        section=db_section,
                    )
                    idx += 1
                    has_entries = True
            if has_entries:
                if db_section.pk:
                    keep_sections.append(db_section)
            elif not db_section.pk:
                new_sections.pop()

    restored_entities = restore_obsolete_entities(
        changed_resources, prev_entities, next_entities
    )
    prev_entities.update(restored_entities)

    obsolete_entities: list[Entity] = []
    log_rm: dict[str, list[str]] = defaultdict(list)
    for key, prev_ent in prev_entities.items():
        if key not in next_entities:
            prev_ent.obsolete = True
            prev_ent.date_obsoleted = now
            # Avoids a separate later update if/once the section is removed
            prev_ent.section = None
            obsolete_entities.append(prev_ent)
            key_path, key_entity = key
            log_rm[key_path].append("/".join(key_entity))
    Entity.objects.bulk_update(
        obsolete_entities, ["obsolete", "date_obsoleted", "section"]
    )

    Resource.objects.bulk_update(mod_resources, ["format", "meta", "comment"])

    # Order matters here: Sections can be simultaneously modified and deleted.
    Section.objects.bulk_update(mod_sections, ["meta"])
    del_section_ids = {
        section.pk for section in prev_sections.values() if section not in keep_sections
    }
    if del_section_ids:
        Section.objects.filter(pk__in=del_section_ids).delete()
        for prev_ent in prev_entities.values():
            if prev_ent.section_id in del_section_ids:
                prev_ent.section = None

    # The Section.pk values need to be set before we modify or create Entities.
    Section.objects.bulk_create(new_sections)

    mod_entities: list[Entity] = []
    added_entities: list[Entity] = []
    log_mod: dict[str, list[str]] = defaultdict(list)
    log_add: dict[str, list[str]] = defaultdict(list)
    for key, next_ent in next_entities.items():
        key_path, key_entity = key
        prev_ent = prev_entities.get(key, None)
        if prev_ent is None:
            added_entities.append(next_ent)
            log_add[key_path].append("/".join(key_entity))
        elif (
            model_update(prev_ent, "value", next_ent.value)
            + model_update(prev_ent, "properties", next_ent.properties)
            + model_update(prev_ent, "string", next_ent.string)
            + model_update(prev_ent, "comment", next_ent.comment)
            + model_update(prev_ent, "meta", next_ent.meta)
            + model_update(prev_ent, "section", next_ent.section)
        ):
            mod_entities.append(prev_ent)
            if key not in restored_entities:
                log_mod[key_path].append("/".join(key_entity))
    Entity.objects.bulk_update(
        mod_entities, ["value", "properties", "string", "comment", "meta", "section"]
    )

    reorder_entities: list[Entity] = []
    for key, next_ent in next_entities.items():
        prev_ent = prev_entities.get(key, None)
        if prev_ent is not None and prev_ent.order != next_ent.order:
            prev_ent.order = next_ent.order
            reorder_entities.append(prev_ent)
    if reorder_entities:
        Entity.objects.bulk_update(reorder_entities, ["order"])

    added_entities = Entity.objects.bulk_create(added_entities)
    add_count = len(added_entities)

    log_restore: dict[str, list[str]] = defaultdict(list)
    for key_path, key_entity in restored_entities:
        log_restore[key_path].append("/".join(key_entity))
    if log_rm or log_add or log_mod or log_restore:
        for path in sorted(
            list(log_rm.keys() | log_add.keys() | log_mod.keys() | log_restore.keys())
        ):
            for desc, log_data in (
                ("Obsolete", log_rm),
                ("Restored", log_restore),
                ("Changed", log_mod),
                ("New", log_add),
            ):
                ls = log_data.get(path, None)
                if ls:
                    scope = f"[{project.slug}:{path}]"
                    names = ", ".join(ls).replace("\n", "¶")
                    log.info(f"{scope} {desc} entities ({len(ls)}): {names}")
    return add_count, changed_res_paths


def restore_obsolete_entities(
    changed_resources: dict[int, Resource],
    prev_entities: dict[tuple[str, L10nId], Entity],
    next_entities: dict[tuple[str, L10nId], Entity],
) -> dict[tuple[str, L10nId], Entity]:
    new_keys = next_entities.keys() - prev_entities.keys()
    if not new_keys:
        return {}
    keys_by_resource: dict[int, list[list[str]]] = defaultdict(list)
    for key in new_keys:
        keys_by_resource[next_entities[key].resource_id].append(list(key[1]))
    new_keys_q = Q()
    for resource_id, entity_keys in keys_by_resource.items():
        new_keys_q |= Q(resource_id=resource_id, key__in=entity_keys)
    restored: dict[tuple[str, L10nId], Entity] = {}
    for ent in (
        Entity.objects.filter(new_keys_q, obsolete=True).order_by("-pk").iterator()
    ):
        key = (changed_resources[ent.resource_id].path, tuple(ent.key))
        next_ent = next_entities[key]
        if (
            key not in restored
            and ent.value == next_ent.value
            and ent.properties == next_ent.properties
        ):
            ent.obsolete = False
            ent.date_obsoleted = None
            restored[key] = ent
    Entity.objects.bulk_update(restored.values(), ["obsolete", "date_obsoleted"])
    return restored


def add_resources(
    project: Project,
    updates: dict[str, L10nResource[Message]],
    changed_paths: set[str],
    now: datetime,
) -> tuple[int, set[str]]:

    new_resources = [
        Resource(
            project=project,
            path=db_path,
            format=get_res_format(res),
            comment=res.comment,
            meta=[[m.key, m.value] for m in res.meta],
        )
        for db_path, res in updates.items()
        if next(res.all_entries(), None) and db_path not in changed_paths
    ]

    if not new_resources:
        return 0, set()

    Resource.objects.bulk_create(new_resources)
    ordered_resources = project.resources.order_by("path")
    for idx, r in enumerate(ordered_resources):
        r.order = idx
    Resource.objects.bulk_update(ordered_resources, ["order"])

    new_sections: list[Section] = []
    new_entities: list[Entity] = []
    for db_res in new_resources:
        l10n_res = updates[db_res.path]
        idx = 0
        for l10n_section in l10n_res.sections:
            db_section = Section(
                resource=db_res,
                key=l10n_section.id,
                meta=[[m.key, m.value] for m in l10n_section.meta],
                comment=l10n_section.comment,
            )
            has_entries = False
            for entry in l10n_section.entries:
                if isinstance(entry, Entry):
                    entity = as_entity(
                        l10n_res.format,
                        l10n_section.id,
                        entry,
                        date_created=now,
                        order=idx,
                        resource=db_res,
                        section=db_section,
                    )
                    new_entities.append(entity)
                    idx += 1
                    has_entries = True
            if has_entries:
                new_sections.append(db_section)
    Section.objects.bulk_create(new_sections)
    Entity.objects.bulk_create(new_entities)

    ent_count = len(new_entities)
    added_paths = {ar.path for ar in new_resources}
    log.info(
        f"[{project.slug}] New source files with {ent_count} entities: {', '.join(added_paths)}"
    )
    return ent_count, added_paths


def update_translated_resources(
    project: Project,
    locale_map: dict[str, Locale],
    paths: L10nConfigPaths | L10nDiscoverPaths,
) -> bool:
    """Returns `True` if any translated resources were added or removed."""
    prev_tr_keys: set[tuple[int, int]] = {
        (tr["resource_id"], tr["locale_id"])
        for tr in TranslatedResource.objects.filter(resource__project=project)
        .values("resource_id", "locale_id")
        .iterator()
    }
    add_tr: list[TranslatedResource] = []
    for resource in Resource.objects.current().filter(project=project).iterator():
        _, locales = paths.target(resource.path)
        for lc in locales:
            locale = locale_map.get(lc, None)
            if is_translated_resource(project, paths, resource, locale):
                assert locale is not None
                key = (resource.pk, locale.pk)
                if key in prev_tr_keys:
                    prev_tr_keys.remove(key)
                else:
                    add_tr.append(TranslatedResource(resource=resource, locale=locale))
    if add_tr:
        add_tr = TranslatedResource.objects.bulk_create(add_tr)
        add_by_res: dict[str, list[str]] = defaultdict(list)
        for tr in add_tr:
            add_by_res[tr.resource.path].append(tr.locale.code)
        for res_path, locale_codes in add_by_res.items():
            locale_codes.sort()
            log.info(
                f"[{project.slug}:{res_path}] Added for translation in: {', '.join(locale_codes)}"
            )
    if prev_tr_keys:
        del_tr_q = Q()
        for resource_id, locale_id in prev_tr_keys:
            del_tr_q |= Q(resource_id=resource_id, locale_id=locale_id)
        _, del_dict = TranslatedResource.objects.filter(del_tr_q).delete()
        del_count = del_dict.get("base.translatedresource", 0)
        str_tr = "translated resource" if del_count == 1 else "translated resources"
        log.info(f"[{project.slug}] Removed {del_count} {str_tr}")
    return bool(add_tr or prev_tr_keys)


def is_translated_resource(
    project: Project,
    paths: L10nConfigPaths | L10nDiscoverPaths,
    resource: Resource,
    locale: Locale | None,
) -> bool:
    if locale is None:
        return False

    if (
        isinstance(paths, L10nDiscoverPaths)
        and project.set_locales_from_repo
        and project.set_translated_resources_from_repo
    ):
        # With `set_translated_resources_from_repo`,
        # only create TranslatedResource if the resource exists for the locale.
        target, _ = paths.target(resource.path)
        if target is None:
            return False
        target_path = paths.format_target_path(target, locale.code)
        return isfile(target_path)
    return True


def model_update(model: Resource | Entity, field: str, value: Any) -> bool:
    prev = getattr(model, field)
    if value != prev:
        setattr(model, field, value)
        return True
    return False


def get_db_path(paths: L10nConfigPaths | L10nDiscoverPaths, file_path: str) -> str:
    rel_path = relpath(file_path, paths.ref_root)
    return (
        rel_path[:-1]
        if isinstance(paths, L10nDiscoverPaths) and rel_path.endswith(".pot")
        else rel_path
    )


def get_res_format(res: L10nResource[Message]) -> Resource.Format:
    if res.format == L10nFormat.xliff and xliff_is_xcode(res):
        return Resource.Format.XCODE
    else:
        assert res.format
        return Resource.Format(res.format.name)
