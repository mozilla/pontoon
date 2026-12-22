from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from itertools import groupby
from os.path import basename, join
from tempfile import TemporaryDirectory
from typing import Literal, NamedTuple

from moz.l10n.model import Id as L10nId, Message
from moz.l10n.resource import parse_resource

from django.core.files import File
from django.db.models import Q, prefetch_related_objects
from django.utils import timezone

from pontoon.actionlog.models import ActionLog
from pontoon.base.models import (
    ChangedEntityLocale,
    Entity,
    Locale,
    Project,
    Resource as DbResource,
    TranslatedResource,
    Translation,
    User,
)
from pontoon.checks.libraries import run_checks
from pontoon.checks.utils import are_blocking_checks, get_failed_checks_db_objects
from pontoon.sync.core.translations_from_repo import (
    Updates,
    build_translation,
    translations_equal,
    write_db_updates,
)
from pontoon.sync.formats import RepoTranslation, as_repo_translations


class UploadError(Exception):
    """The uploaded file could not be imported; nothing was written to the database."""


class UploadConflictError(Exception):
    """A concurrent change modified translations targeted by the upload."""


@dataclass
class UploadResult:
    """
    Summary of an uploaded file import:
    - `updated`: translations added or replaced
    - `unchanged`: translations identical to the current approved, pretranslated or
      fuzzy one
    - `undefined_keys`: keys of translations with no matching entity in Pontoon
    - `translation_ids`: ids of the translations written by the import, keyed by
      entity key
    """

    updated: int = 0
    unchanged: int = 0
    undefined_keys: list[L10nId] = field(default_factory=list)
    translation_ids: dict[L10nId, int] = field(default_factory=dict)


def parse_uploaded_file(
    locale: Locale, db_res: DbResource, upload: File
) -> dict[L10nId, RepoTranslation]:
    """Translations in an uploaded file, keyed by entity key."""
    with TemporaryDirectory() as root:
        file_path = join(root, basename(db_res.path))
        with open(file_path, "wb") as file:
            for chunk in upload.chunks():
                file.write(chunk)
        try:
            l10n_res = parse_resource(
                file_path,
                gettext_plurals=locale.cldr_plurals_list(),
                gettext_skip_obsolete=True,
            )
        except Exception as error:
            raise UploadError(f"Could not parse uploaded file: {error}") from error
    upload_translations = {rt.key: rt for rt in as_repo_translations(l10n_res)}
    if not upload_translations:
        raise UploadError("No translations found in uploaded file.")
    return upload_translations


def entity_ids(db_res: DbResource) -> dict[L10nId, int]:
    """Ids of the resource's current entities, keyed by entity key."""
    return {
        tuple(key): id
        for id, key in Entity.objects.filter(resource=db_res, obsolete=False)
        .values_list("id", "key")
        .iterator()
    }


def parse_upload_for_entities(
    locale: Locale, db_res: DbResource, upload: File
) -> tuple[dict[L10nId, RepoTranslation], dict[L10nId, int], list[L10nId]]:
    """Uploaded translations with a matching entity, the entity ids, and the other keys."""
    upload_translations = parse_uploaded_file(locale, db_res, upload)
    entities = entity_ids(db_res)
    undefined_keys = [key for key in upload_translations if key not in entities]
    for key in undefined_keys:
        del upload_translations[key]
    return upload_translations, entities, undefined_keys


def import_uploaded_file(
    project: Project,
    locale: Locale,
    db_res: DbResource,
    upload: File,
    user: User,
) -> UploadResult:
    """
    Update translations in the database from an uploaded file.

    Must run inside a transaction; `lock_import_target()` holds its lock until it ends.
    """
    result = UploadResult()
    upload_translations, entities, result.undefined_keys = parse_upload_for_entities(
        locale, db_res, upload
    )
    lock_import_target(entities[key] for key in upload_translations)

    current_translations = (
        Translation.objects.filter(
            entity__resource=db_res, entity__obsolete=False, locale=locale
        )
        .filter(Q(approved=True) | Q(pretranslated=True) | Q(fuzzy=True))
        .values_list("entity__key", "value", "properties", "fuzzy")
        .iterator()
    )
    for key, value, properties, fuzzy in current_translations:
        rt = upload_translations.get(tuple(key), None)
        if (
            rt is not None
            and (rt.fuzzy or not fuzzy)
            and translations_equal(rt.value, rt.properties, value, properties)
        ):
            del upload_translations[rt.key]
            result.unchanged += 1

    updates: Updates = {
        (entities[key], locale.pk): rt for key, rt in upload_translations.items()
    }
    result.updated = len(updates)
    if updates:
        now = timezone.now()
        # write_db_updates() removes entries from `updates` as it processes them
        update_keys = list(updates)
        keys = {entities[key]: key for key in upload_translations}
        written = write_db_updates(project, updates, user, now)
        result.translation_ids = {keys[tx.entity_id]: tx.pk for tx in written}
        update_target_stats(db_res, locale)
        ChangedEntityLocale.objects.bulk_create(
            (
                ChangedEntityLocale(entity_id=entity_id, locale_id=locale_id, when=now)
                for entity_id, locale_id in update_keys
            ),
            ignore_conflicts=True,
        )
    return result


@dataclass
class FailedCheck:
    """An uploaded translation left out because it fails checks."""

    key: L10nId
    errors: list[str]
    warnings: list[str]

    @classmethod
    def from_check_results(
        cls, key: L10nId, results: dict[str, list[str]]
    ) -> "FailedCheck":
        """The key and the messages of a `run_checks()` result, split by severity."""
        return cls(
            key=key,
            errors=[m for g, ms in results.items() if g.endswith("Errors") for m in ms],
            warnings=[
                m for g, ms in results.items() if g.endswith("Warnings") for m in ms
            ],
        )


def lock_import_target(entity_ids: Iterable[int]) -> None:
    """
    Ensure imports targeting any of the same entities run one at a time.

    Without this lock, two imports could read the same entity before either writes to
    it, find no matching translation, and both insert one. This race cannot be caught
    by `lock_read_translations()`, which only checks translations that already existed
    when they were read.

    Entities are locked in ID order, so imports with partially overlapping targets
    wait for each other instead of deadlocking.

    Locking the target's `TranslatedResource` row would also make overlapping imports
    run one at a time, separately for each locale. However, it would acquire that lock
    before the `Translation` locks taken later by `lock_read_translations()`. Other
    write paths use the opposite order: `Translation.save()` writes the translation
    first and then updates its `TranslatedResource` through `adjust_stats()`. A review
    and an import could therefore each hold the lock the other needs next.

    Entity locks avoid this inversion. The no-key mode still conflicts with other
    no-key locks, so overlapping imports still run one at a time, but it does not
    conflict with the key-share lock PostgreSQL takes when inserting a translation
    that references the entity. A full `FOR UPDATE` lock would unnecessarily block
    those inserts for the duration of the import.

    Because entities are shared across locales, imports of the same strings in
    different locales also wait for each other. Uploads are rare and rate-limited, so
    this is preferable to using locale-specific advisory locks outside the normal row
    lock order.

    Must run inside a transaction; the lock is held until it ends.
    """
    list(
        Entity.objects.select_for_update(no_key=True)
        .filter(pk__in=entity_ids)
        .order_by("pk")
        .values_list("pk", flat=True)
    )


def update_target_stats(db_res: DbResource, locale: Locale) -> None:
    """
    Recalculate the stats of the translated resource targeted by an import.

    Recalculating the whole project would also lock the rows of other locales, and
    deadlock with their imports: each holds its own row while waiting for the `Project`
    row in `update_latest_translation()`.

    The row is locked before calculating, so that the stats of a concurrent review are
    not overwritten. Must run after the translations are written, to lock rows in the
    same order as `Translation.save()`.

    `total_strings` is copied from the resource rather than recounted, as imports do not
    change source entities.

    Raises `UploadConflictError` if the translated resource no longer exists.
    """
    try:
        translated_resource = TranslatedResource.objects.select_for_update(
            no_key=True
        ).get(resource=db_res, locale=locale)
    except TranslatedResource.DoesNotExist:
        raise UploadConflictError()
    translated_resource.calculate_stats()


def translations_by_entity(
    locale: Locale, entity_ids: Iterable[int], *, include_rejected: bool
) -> dict[int, list[Translation]]:
    """The locale's translations of the given entities, keyed by entity id."""
    translations = Translation.objects.filter(entity_id__in=entity_ids, locale=locale)
    if not include_rejected:
        translations = translations.filter(rejected=False)
    return {
        entity_id: list(txs)
        for entity_id, txs in groupby(
            translations.order_by("entity_id").iterator(),
            key=lambda tx: tx.entity_id,
        )
    }


class ReviewState(NamedTuple):
    """
    The translation fields used to make a decision on how to treat imported
    translations and to detect concurrent changes.
    """

    approved: bool
    pretranslated: bool
    fuzzy: bool
    rejected: bool
    active: bool

    @classmethod
    def of(cls, tx: Translation) -> "ReviewState":
        """The review state of `tx`."""
        return cls._make(getattr(tx, f) for f in cls._fields)


def read_state(translations: list[Translation]) -> dict[int, ReviewState]:
    """The review state of each translation, keyed by translation id."""
    return {tx.pk: ReviewState.of(tx) for tx in translations}


@dataclass
class PendingChange:
    """
    Changes staged for one entity, applied only once its checks are known:
    - `new`: a translation to create, if the upload matches none Pontoon has
    - `match`: the translation the upload matches, if Pontoon already has it
    - `match_action`: the action to log for `match`, if any
    - `reject_ids`: ids of the translations to reject
    - `deactivate_ids`: ids of the translations to leave in place, but deactivate
    - `read_state`: the review state of the entity's translations as read when the
      change was decided, keyed by translation id
    - `check_results`: the `run_checks()` result of the uploaded translation
    """

    key: L10nId
    read_state: dict[int, ReviewState]
    new: Translation | None = None
    match: Translation | None = None
    match_action: str | None = None
    reject_ids: list[int] = field(default_factory=list)
    deactivate_ids: list[int] = field(default_factory=list)
    check_results: dict[str, list[str]] = field(default_factory=dict)

    @property
    def translation(self) -> Translation:
        """The row holding the uploaded translation, whether created or matched."""
        return self.new or self.match


def lock_read_translations(applied: list[PendingChange]) -> None:
    """
    Lock the translations the staged changes were decided on, and check that none
    has changed since it was read.

    Acquiring the lock waits for any concurrent transaction on these rows to commit,
    so the state re-read here is the one the changes are written over. Comparing it
    with the state read earlier catches a review or deletion that happened in between.

    Translations another import inserted in the meantime are not among these rows;
    `lock_import_target()` keeps such imports from overlapping in the first place.

    Raises `UploadConflictError` if the review state of any translation differs from
    the one read, or if one was deleted.
    """
    expected = {
        pk: state for change in applied for pk, state in change.read_state.items()
    }
    if not expected:
        return
    locked = (
        Translation.objects.select_for_update()
        .filter(pk__in=expected)
        .values_list("pk", *ReviewState._fields)
    )
    current = {pk: ReviewState(*state) for pk, *state in locked}
    if len(current) != len(expected) or any(
        current[pk] != state for pk, state in expected.items()
    ):
        raise UploadConflictError()


def run_staged_checks(
    pending: list[PendingChange], db_res: DbResource, locale: Locale
) -> None:
    """
    Run the quality checks on each staged translation, recording the results on its
    `PendingChange` as `check_results`.

    Checks run before anything is written, so that a translation failing them
    can be left out, keeping in place the translation it would have replaced.

    The results are kept in memory rather than read back from the database
    after the write, as `run_checks()` also reports checks from libraries that
    `bulk_run_checks()` does not store.
    """
    if not pending:
        return

    entities = {
        entity.pk: entity
        for entity in Entity.objects.filter(
            pk__in={change.translation.entity_id for change in pending}
        )
    }
    if db_res.format == DbResource.Format.DTD:
        # compare-locales needs the other entities of the resource as a reference,
        # and reloads them for each check unless they are cached on `db_res`.
        prefetch_related_objects([db_res], "entities")

    for change in pending:
        entity = entities[change.translation.entity_id]
        entity.resource = db_res
        change.check_results = run_checks(
            entity, locale.code, change.translation.string, False
        )


def reject_translations(ids: list[int], now: datetime, user: User) -> list[ActionLog]:
    """
    Reject the given translations as `user`. Return the action log entries for the
    rejections, which the caller saves.
    """
    actions: list[ActionLog] = []
    if ids:
        rejected = Translation.objects.filter(pk__in=ids)
        actions.extend(
            ActionLog(
                action_type=ActionLog.ActionType.TRANSLATION_REJECTED,
                created_at=now,
                performed_by=user,
                translation=tx,
                is_implicit_action=True,
            )
            for tx in rejected
        )
        # Only approved translations have TM entries, so there are none to remove here.
        rejected.update(
            active=False,
            rejected=True,
            rejected_user=user,
            rejected_date=now,
            pretranslated=False,
            fuzzy=False,
        )
    return actions


def write_changes(
    db_res: DbResource,
    locale: Locale,
    user: User,
    now: datetime,
    applied: list[PendingChange],
    *,
    match_fields: tuple[str, ...],
    mark_changed: bool,
) -> None:
    """
    Write the staged changes to the database, along with their check results,
    action log entries and stats. Must run inside a transaction.

    `match_fields` are the only fields saved for matched translations.
    `mark_changed` marks the written translations as changed for sync.

    Raises `UploadConflictError` if another transaction reviewed or deleted a
    translation the changes were decided on after this import read it.
    """
    from pontoon.checks.models import Error, Warning

    lock_read_translations(applied)

    reject_ids = [pk for change in applied for pk in change.reject_ids]
    deactivate_ids = [pk for change in applied for pk in change.deactivate_ids]
    matched = [change.match for change in applied if change.match is not None]
    created = [change.new for change in applied if change.new is not None]

    actions: list[ActionLog] = []
    # Rejections and deactivations must be written before translations are activated,
    # to keep a single active translation per entity and locale.
    actions.extend(reject_translations(reject_ids, now=now, user=user))
    if deactivate_ids:
        Translation.objects.filter(pk__in=deactivate_ids).update(active=False)
    if matched:
        Translation.objects.bulk_update(matched, list(match_fields))
    if created:
        Translation.objects.bulk_create(created)

    actions.extend(
        ActionLog(
            action_type=ActionLog.ActionType.TRANSLATION_CREATED,
            created_at=now,
            performed_by=user,
            translation=tx,
        )
        for tx in created
    )
    actions.extend(
        ActionLog(
            action_type=change.match_action,
            created_at=now,
            performed_by=user,
            translation=change.match,
        )
        for change in applied
        if change.match is not None and change.match_action is not None
    )
    if actions:
        ActionLog.objects.bulk_create(actions)

    # Failed checks must be stored before stats are updated (bug 1521606).
    matched_ids = [tx.pk for tx in matched]
    if matched_ids:
        # A matched translation's stored checks date from when it was written; the
        # source string or the checks may have changed since. Replace them with the
        # results just computed.
        Warning.objects.filter(translation_id__in=matched_ids).delete()
        Error.objects.filter(translation_id__in=matched_ids).delete()
    warnings, errors = [], []
    for change in applied:
        if change.check_results:
            translation_warnings, translation_errors = get_failed_checks_db_objects(
                change.translation, change.check_results
            )
            warnings += translation_warnings
            errors += translation_errors
    if warnings:
        Warning.objects.bulk_create(warnings)
    if errors:
        Error.objects.bulk_create(errors)

    if created:
        # bulk_create() skips Translation.save(), which would do this
        created[0].update_latest_translation()

    changed_pks = [tx.pk for tx in created + matched]
    if changed_pks or reject_ids:
        update_target_stats(db_res, locale)
        if mark_changed:
            Translation.objects.filter(
                pk__in=reject_ids + changed_pks
            ).bulk_mark_changed()


@dataclass
class PretranslationUploadResult:
    """
    Summary of an uploaded pretranslation file import:
    - `created`: number of pretranslations added for strings with
      no pretranslation or fuzzy translation
    - `replaced`: number of pretranslations replacing a previous,
      different pretranslation or fuzzy translation
    - `converted`: number of existing translations made the
      active pretranslation, as they match the uploaded translation
    - `unchanged`: number of translations identical to the current pretranslation
    - `skipped`: number of strings left untouched, because they have
      an approved translation or are marked as fuzzy in the uploaded file
    - `failed_checks`: keys of the strings left untouched because the uploaded
      translation fails checks, with the errors and warnings reported for each of them
    - `undefined_keys`: keys of translations with no matching entity in Pontoon
    - `translation_ids`: ids of the pretranslations written by the import, keyed by
      entity key
    """

    created: int = 0
    replaced: int = 0
    converted: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed_checks: list[FailedCheck] = field(default_factory=list)
    undefined_keys: list[L10nId] = field(default_factory=list)
    translation_ids: dict[L10nId, int] = field(default_factory=dict)


@dataclass
class PretranslationDecision:
    """
    How to treat a string's translations, given a pretranslation for it:
    - `outcome`: "skipped" if the string has an approved translation, "unchanged" if
      the pretranslation is already its active pretranslation, "change" otherwise
    - `match`: the translation equal to the pretranslation, if any
    - `reject_ids`: ids of the other pretranslated or fuzzy translations, to reject
    - `deactivate_ids`: ids of the other active translations, to deactivate
    """

    outcome: Literal["skipped", "unchanged", "change"]
    match: Translation | None = None
    reject_ids: list[int] = field(default_factory=list)
    deactivate_ids: list[int] = field(default_factory=list)


def decide_pretranslation(
    translations: list[Translation],
    value: Message,
    properties: dict[str, Message] | None,
) -> PretranslationDecision:
    """
    Decide how to treat the unrejected `translations` of a string, given a
    pretranslation with `value` and `properties`.
    """
    if any(tx.approved for tx in translations):
        return PretranslationDecision(outcome="skipped")

    match = next(
        (
            tx
            for tx in translations
            if translations_equal(value, properties, tx.value, tx.properties)
        ),
        None,
    )
    if match is not None and match.pretranslated and match.active:
        return PretranslationDecision(outcome="unchanged", match=match)

    decision = PretranslationDecision(outcome="change", match=match)
    for tx in translations:
        if tx is match:
            continue
        if tx.pretranslated or tx.fuzzy:
            decision.reject_ids.append(tx.pk)
        elif tx.active:
            decision.deactivate_ids.append(tx.pk)
    return decision


def import_uploaded_pretranslations(
    project: Project,
    locale: Locale,
    db_res: DbResource,
    upload: File,
    user: User,
) -> PretranslationUploadResult:
    """
    Store translations from an uploaded file in the database as pretranslations.

    Strings with an approved translation are skipped, so that reviewed translations are
    never replaced. Strings with unreviewed suggestions are pretranslated: a suggestion
    matching the uploaded translation is marked as a pretranslation, keeping its
    original author, while other suggestions are kept as they are. A previous, different
    pretranslation or fuzzy translation is rejected, and a matching one is made the
    active pretranslation. The built-in pretranslation makes the same decision through
    `decide_pretranslation()`, but skips strings that already have a pretranslation.

    Translations marked as fuzzy in the uploaded file are skipped.

    Uploaded translations that fail any quality check are left out, so that a broken
    translation never replaces a good one. A new pretranslation is not stored, a
    matching one is not converted, and the previous translation stays in place.

    Must run inside a transaction. Raises `UploadConflictError` if a translation of a
    targeted string was reviewed or deleted after this import read it, and that change
    was committed first.

    This does not reuse `update_db_translations()`, which has the same overall shape,
    but makes a different call at nearly every decision point:

    |                    | Sync from repo        | Pretranslation upload           |
    | ------------------ | --------------------- | ------------------------------- |
    | Approved           | replaced              | entity skipped                  |
    | Rejects others     | all                   | only pretranslated or fuzzy     |
    | Fuzzy in upload    | stored as fuzzy       | skipped                         |
    | Checks             | after write           | before write, failures dropped  |
    | TM entries         | created               | none                            |
    """
    result = PretranslationUploadResult()
    upload_translations, entities, result.undefined_keys = parse_upload_for_entities(
        locale, db_res, upload
    )
    target_ids = [entities[key] for key in upload_translations]
    lock_import_target(target_ids)
    current = translations_by_entity(locale, target_ids, include_rejected=False)

    now = timezone.now()
    pending: list[PendingChange] = []
    for key, rt in upload_translations.items():
        entity_id = entities[key]
        translations = current.get(entity_id, [])
        if rt.fuzzy:
            result.skipped += 1
            continue

        decision = decide_pretranslation(translations, rt.value, rt.properties)
        if decision.outcome == "skipped":
            result.skipped += 1
            continue
        if decision.outcome == "unchanged":
            result.unchanged += 1
            continue

        change = PendingChange(
            key=key,
            read_state=read_state(translations),
            match=decision.match,
            reject_ids=decision.reject_ids,
            deactivate_ids=decision.deactivate_ids,
        )

        if decision.match is None:
            change.new = build_translation(rt, entity_id, locale.pk, user, now)
            change.new.pretranslated = True
            change.new.active = True
        pending.append(change)

    run_staged_checks(pending, db_res, locale)

    applied: list[PendingChange] = []
    for change in pending:
        if are_blocking_checks(change.check_results, ignore_warnings=False):
            result.failed_checks.append(
                FailedCheck.from_check_results(change.key, change.check_results)
            )
        else:
            applied.append(change)

    for change in applied:
        if change.match is not None:
            result.converted += 1
            change.match.pretranslated = True
            change.match.fuzzy = False
            change.match.active = True
        elif change.reject_ids:
            result.replaced += 1
        else:
            result.created += 1

    write_changes(
        db_res,
        locale,
        user,
        now,
        applied,
        match_fields=("active", "fuzzy", "pretranslated"),
        mark_changed=True,
    )
    result.translation_ids = {c.key: c.translation.pk for c in applied}
    return result


@dataclass
class SuggestionUploadResult:
    """
    Summary of an uploaded suggestion file import:
    - `created`: number of suggestions added
    - `restored`: number of rejected translations matching the upload that were
      unrejected, becoming pending suggestions again
    - `unchanged`: number of uploaded translations that the string already has as an
      unrejected translation, in any review state
    - `failed_checks`: keys of the strings left untouched because the uploaded
      translation has errors, with the errors and warnings reported for each of them
    - `undefined_keys`: keys of translations with no matching entity in Pontoon
    - `translation_ids`: ids of the suggestions created or restored by the import,
      keyed by entity key
    """

    created: int = 0
    restored: int = 0
    unchanged: int = 0
    failed_checks: list[FailedCheck] = field(default_factory=list)
    undefined_keys: list[L10nId] = field(default_factory=list)
    translation_ids: dict[L10nId, int] = field(default_factory=dict)


def import_uploaded_suggestions(
    project: Project,
    locale: Locale,
    db_res: DbResource,
    upload: File,
    user: User,
) -> SuggestionUploadResult:
    """
    Store translations from an uploaded file in the database as unreviewed suggestions.

    Nothing already in Pontoon is replaced or rejected: every uploaded translation is
    stored as a suggestion, unless the string already has an unrejected translation
    with the same value, whether approved, pretranslated or unreviewed. The fuzzy flag
    of the uploaded file is ignored: the translation is stored as a plain suggestion.

    A rejected translation matching the upload is unrejected instead of suggested
    again, so that a translation rejected by mistake can be re-proposed.

    Uploaded translations reported with errors are left out, as the editor rejects them
    as well. Translations with warnings are stored, with their warnings, as a reviewer
    can still accept them.

    Must run inside a transaction. Raises `UploadConflictError` if a translation of a
    targeted string was reviewed or deleted after this import read it, and that change
    was committed first.
    """
    result = SuggestionUploadResult()
    upload_translations, entities, result.undefined_keys = parse_upload_for_entities(
        locale, db_res, upload
    )
    target_ids = [entities[key] for key in upload_translations]
    lock_import_target(target_ids)
    # Rejected translations are read as well, to be restored rather than duplicated.
    current = translations_by_entity(locale, target_ids, include_rejected=True)

    now = timezone.now()
    pending: list[PendingChange] = []
    for key, rt in upload_translations.items():
        entity_id = entities[key]
        translations = current.get(entity_id, [])
        matches = [
            tx
            for tx in translations
            if translations_equal(rt.value, rt.properties, tx.value, tx.properties)
        ]
        if any(not tx.rejected for tx in matches):
            result.unchanged += 1
            continue

        change = PendingChange(key=key, read_state=read_state(translations))
        if matches:
            # Restore the most recent match, preserving its original author and date.
            change.match = max(matches, key=lambda tx: tx.date)
            change.match.rejected = False
            change.match.unrejected_user = user
            change.match.unrejected_date = now
            change.match_action = ActionLog.ActionType.TRANSLATION_UNREJECTED
            suggestion = change.match
        else:
            change.new = build_translation(rt, entity_id, locale.pk, user, now)
            suggestion = change.new

        # The suggestion is the active translation of its string unless another
        # unrejected translation takes precedence.
        others = [
            tx for tx in translations if tx is not change.match and not tx.rejected
        ]
        suggestion.active = not any(
            tx.approved or tx.pretranslated or tx.fuzzy or tx.date > suggestion.date
            for tx in others
        )
        if suggestion.active:
            change.deactivate_ids = [tx.pk for tx in others if tx.active]
        pending.append(change)

    run_staged_checks(pending, db_res, locale)

    applied: list[PendingChange] = []
    for change in pending:
        if are_blocking_checks(change.check_results, ignore_warnings=True):
            result.failed_checks.append(
                FailedCheck.from_check_results(change.key, change.check_results)
            )
        else:
            applied.append(change)
    result.restored = sum(1 for change in applied if change.match is not None)
    result.created = len(applied) - result.restored

    write_changes(
        db_res,
        locale,
        user,
        now,
        applied,
        match_fields=("active", "rejected", "unrejected_user", "unrejected_date"),
        mark_changed=False,
    )
    result.translation_ids = {c.key: c.translation.pk for c in applied}
    return result
