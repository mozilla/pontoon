from typing import TYPE_CHECKING, Literal

from dirtyfields import DirtyFieldsMixin

from django.contrib.postgres.fields import ArrayField
from django.db import IntegrityError, models, transaction
from django.db.models import Count, Exists, OuterRef, Q, QuerySet
from django.utils import timezone

from pontoon.actionlog.models import ActionLog
from pontoon.actionlog.utils import log_action
from pontoon.base.models.changed_entity_locale import ChangedEntityLocale
from pontoon.base.models.entity import Entity
from pontoon.base.models.locale import Locale
from pontoon.base.models.project import Project
from pontoon.base.models.project_locale import ProjectLocale
from pontoon.base.models.repository import Repository
from pontoon.base.models.user import User
from pontoon.base.simple_preview import get_simple_preview
from pontoon.checks import DB_FORMATS
from pontoon.checks.utils import save_failed_checks


if TYPE_CHECKING:
    from pontoon.base.models import Comment
    from pontoon.base.models.translation_memory import TranslationMemoryEntryQuerySet
    from pontoon.checks.models import Error, Warning


class TranslationQuerySet(models.QuerySet["Translation"]):
    def aggregate_stats(self) -> dict[str, int]:
        """
        Aggregate translation stats for this queryset.

        :return: a dictionary with approved, pretranslated, errors, warnings,
                 and unreviewed counts.
        """
        stats = self.aggregate(
            approved_count=Count(
                "pk",
                filter=Q(approved=True, errors__isnull=True, warnings__isnull=True),
            ),
            pretranslated_count=Count(
                "pk",
                filter=Q(
                    pretranslated=True, errors__isnull=True, warnings__isnull=True
                ),
            ),
            errors_count=Count(
                "pk",
                distinct=True,
                filter=Q(
                    Q(Q(approved=True) | Q(pretranslated=True) | Q(fuzzy=True))
                    & Q(errors__isnull=False)
                ),
            ),
            warnings_count=Count(
                "pk",
                distinct=True,
                filter=Q(
                    Q(Q(approved=True) | Q(pretranslated=True) | Q(fuzzy=True))
                    & Q(warnings__isnull=False)
                ),
            ),
            unreviewed_count=Count(
                "pk",
                distinct=True,
                filter=Q(
                    approved=False, rejected=False, pretranslated=False, fuzzy=False
                ),
            ),
        )
        return {
            "approved": stats["approved_count"],
            "pretranslated": stats["pretranslated_count"],
            "errors": stats["errors_count"],
            "warnings": stats["warnings_count"],
            "unreviewed": stats["unreviewed_count"],
        }

    def translated_resources(self, locale):
        from pontoon.base.models.translated_resource import TranslatedResource

        return TranslatedResource.objects.filter(
            resource__entities__translation__in=self, locale=locale
        ).distinct()

    def for_checks(self, only_db_formats=True):
        """
        Return an optimized queryset for `checks`-related functions.
        :arg bool only_db_formats: filter translations by formats supported by checks.
        """
        translations = self.prefetch_related(
            "entity__resource__entities",
            "locale",
        )

        if only_db_formats:
            translations = translations.filter(
                entity__resource__format__in=DB_FORMATS,
            )

        return translations

    def bulk_mark_changed(self):
        changed_entities = {}
        existing = ChangedEntityLocale.objects.values_list(
            "entity", "locale"
        ).distinct()

        for translation in self.filter(
            Exists(
                Repository.objects.filter(project=OuterRef("entity__resource__project"))
            )
        ):
            key = (translation.entity.pk, translation.locale.pk)

            if key not in existing:
                changed_entities[key] = ChangedEntityLocale(
                    entity=translation.entity, locale=translation.locale
                )

        ChangedEntityLocale.objects.bulk_create(
            changed_entities.values(), ignore_conflicts=True
        )


class Translation(DirtyFieldsMixin, models.Model):
    entity: models.ForeignKey[Entity] = models.ForeignKey(Entity, models.CASCADE)
    entity_id: int
    locale: models.ForeignKey[Locale] = models.ForeignKey(Locale, models.CASCADE)
    locale_id: int
    user: models.ForeignKey[User | None] = models.ForeignKey(
        User, models.SET_NULL, null=True, blank=True
    )
    user_id: int | None
    string = models.TextField()
    value = models.JSONField()
    properties = models.JSONField(null=True, blank=True)
    date = models.DateTimeField(default=timezone.now)

    # Active translations are displayed in the string list and as the first
    # entry in the History tab. There can only be one active translation for
    # each (entity, locale) combination. See bug 1481175.
    active = models.BooleanField(default=False)

    pretranslated = models.BooleanField(default=False)
    fuzzy = models.BooleanField(default=False)

    approved = models.BooleanField(default=False)
    approved_user = models.ForeignKey(
        User,
        models.SET_NULL,
        related_name="approved_translations",
        null=True,
        blank=True,
    )
    approved_user_id: int | None
    approved_date = models.DateTimeField(null=True, blank=True)

    unapproved_user = models.ForeignKey(
        User,
        models.SET_NULL,
        related_name="unapproved_translations",
        null=True,
        blank=True,
    )
    unapproved_user_id: int | None
    unapproved_date = models.DateTimeField(null=True, blank=True)

    rejected = models.BooleanField(default=False)
    rejected_user = models.ForeignKey(
        User,
        models.SET_NULL,
        related_name="rejected_translations",
        null=True,
        blank=True,
    )
    rejected_user_id: int | None
    rejected_date = models.DateTimeField(null=True, blank=True)

    unrejected_user = models.ForeignKey(
        User,
        models.SET_NULL,
        related_name="unrejected_translations",
        null=True,
        blank=True,
    )
    unrejected_user_id: int | None
    unrejected_date = models.DateTimeField(null=True, blank=True)

    class MachinerySource(models.TextChoices):
        TRANSLATION_MEMORY = "translation-memory", "Translation Memory"
        CONCORDANCE_SEARCH = "concordance-search", "Concordance Search"
        GOOGLE_TRANSLATE = "google-translate", "Google Translate"
        MICROSOFT_TRANSLATOR = "microsoft-translator", "Microsoft Translator"
        SYSTRAN_TRANSLATE = "systran-translate", "Systran Translate"
        MICROSOFT_TERMINOLOGY = "microsoft-terminology", "Microsoft"
        CAIGHDEAN = "caighdean", "Caighdean"
        OPENAI_CHATGPT = "openai-chatgpt", "OpenAI ChatGPT"

    machinery_sources = ArrayField(
        models.CharField(max_length=30, choices=MachinerySource.choices),
        default=list,
        blank=True,
    )

    objects = TranslationQuerySet.as_manager()

    comments: QuerySet["Comment"]
    """Actually a RelatedManager"""
    errors: QuerySet["Error"]
    """Actually a RelatedManager"""
    memory_entries: "TranslationMemoryEntryQuerySet"
    """Actually a RelatedManager"""
    warnings: QuerySet["Warning"]
    """Actually a RelatedManager"""

    class Meta:
        indexes = [
            models.Index(fields=["entity", "user", "approved", "pretranslated"]),
            models.Index(fields=["entity", "locale", "approved"]),
            models.Index(fields=["entity", "locale", "pretranslated"]),
            models.Index(fields=["entity", "locale", "fuzzy"]),
            models.Index(fields=["locale", "user", "entity"]),
            models.Index(fields=["date", "locale"]),
            models.Index(fields=["approved_date", "locale"]),
        ]
        constraints = [
            models.UniqueConstraint(
                name="entity_locale_active",
                fields=["entity", "locale", "active"],
                condition=Q(active=True),
            ),
        ]

    @property
    def latest_activity(self):
        """
        Return the date and user associated with the latest activity on
        this translation.
        """
        if self.approved_date is not None and self.approved_date > self.date:
            return {
                "translation": self,
                "date": self.approved_date,
                "user": self.approved_user,
                "type": "approved",
            }
        else:
            return {
                "translation": self,
                "date": self.date,
                "user": self.user,
                "type": "submitted",
            }

    @property
    def machinery_sources_values(self):
        """
        Returns the corresponding comma-separated machinery_sources values
        """
        result = [
            str(self.MachinerySource(source).label) for source in self.machinery_sources
        ]
        return ", ".join(result)

    @property
    def tm_source(self):
        return get_simple_preview(self.entity.resource.format, self.entity.string)

    @property
    def tm_target(self):
        return get_simple_preview(self.entity.resource.format, self.string)

    @property
    def status(
        self,
    ) -> Literal["approved", "fuzzy", "pretranslated", "rejected", "unreviewed"]:
        if self.approved:
            return "approved"
        if self.rejected:
            return "rejected"
        if self.pretranslated:
            return "pretranslated"
        if self.fuzzy:
            return "fuzzy"
        return "unreviewed"

    def __str__(self):
        return self.string

    def save(self, failed_checks=None, *args, **kwargs):
        from pontoon.base.models.translated_resource import TranslatedResource
        from pontoon.base.models.translation_memory import TranslationMemoryEntry

        stats_before = self.entity.translation_set.filter(
            locale=self.locale
        ).aggregate_stats()

        super().save(*args, **kwargs)

        project = self.entity.resource.project

        # Only one translation can be approved at a time for any
        # Entity/Locale.
        if self.approved:
            approved_translations = Translation.objects.filter(
                entity=self.entity,
                locale=self.locale,
                rejected=False,
            ).exclude(pk=self.pk)

            # Log that all those translations are rejected.
            for t in approved_translations:
                log_action(
                    ActionLog.ActionType.TRANSLATION_REJECTED,
                    self.approved_user or self.user,
                    translation=t,
                    is_implicit_action=True,
                )

            # Remove any TM entries of old translations that will get rejected.
            # Must be executed before translations set changes.
            TranslationMemoryEntry.objects.filter(
                translation__in=approved_translations
            ).delete()

            approved_translations.update(
                approved=False,
                approved_user=None,
                approved_date=None,
                rejected=True,
                rejected_user=self.approved_user,
                rejected_date=self.approved_date,
                pretranslated=False,
                fuzzy=False,
            )

            if not self.memory_entries.exists():
                TranslationMemoryEntry.objects.create(
                    source=self.tm_source,
                    target=self.tm_target,
                    entity=self.entity,
                    translation=self,
                    locale=self.locale,
                    project=project,
                )

        # Whenever a translation changes, mark the entity as having
        # changed in the appropriate locale. We could be smarter about
        # this but for now this is fine.
        if self.approved:
            self.mark_changed()

        if project.slug == "terminology":
            self.entity.reset_term_translation(self.locale)

        # We use get_or_create() instead of just get() to make it easier to test.
        translatedresource, created = TranslatedResource.objects.get_or_create(
            resource=self.entity.resource, locale=self.locale
        )

        # Update latest translation where necessary
        self.update_latest_translation()

        # Failed checks must be saved before stats are updated (bug 1521606)
        if failed_checks is not None:
            save_failed_checks(self, failed_checks)

        # Update stats AFTER changing approval status.
        # Use entity-scoped aggregate delta for performance. Fall back to a
        # full resource recount on IntegrityError.
        stats_after = self.entity.translation_set.filter(
            locale=self.locale
        ).aggregate_stats()
        try:
            with transaction.atomic():
                translatedresource.adjust_stats(stats_before, stats_after, created)
        except IntegrityError:
            translatedresource.calculate_stats()

    def update_latest_translation(self):
        """
        Set `latest_translation` to this translation if its more recent than
        the currently stored translation. Do this for all affected models.
        """
        from pontoon.base.models.translated_resource import TranslatedResource

        resource = self.entity.resource
        project = resource.project
        locale = self.locale

        to_update = [
            (TranslatedResource, Q(Q(resource=resource) & Q(locale=locale))),
            (ProjectLocale, Q(Q(project=project) & Q(locale=locale))),
            (Project, Q(pk=project.pk)),
        ]

        if not project.system_project:
            to_update.append((Locale, Q(pk=locale.pk)))

        for model, query in to_update:
            model.objects.filter(
                Q(
                    query
                    & Q(
                        Q(latest_translation=None)
                        | Q(latest_translation__date__lt=self.latest_activity["date"])
                    )
                )
            ).update(latest_translation=self)

    def approve(self, user):
        """
        Approve translation.
        """
        from pontoon.base.models.translation_memory import TranslationMemoryEntry

        self.approved = True
        self.approved_user = user
        self.approved_date = timezone.now()

        self.pretranslated = False
        self.fuzzy = False

        self.unapproved_user = None
        self.unapproved_date = None

        self.rejected = False
        self.rejected_user = None
        self.rejected_date = None

        self.save()

        if not self.memory_entries.exists():
            TranslationMemoryEntry.objects.create(
                source=self.tm_source,
                target=self.tm_target,
                entity=self.entity,
                translation=self,
                locale=self.locale,
                project=self.entity.resource.project,
            )

        self.mark_changed()

    def unapprove(self, user):
        """
        Unapprove translation.
        """
        from pontoon.base.models.translation_memory import TranslationMemoryEntry

        self.approved = False
        self.unapproved_user = user
        self.unapproved_date = timezone.now()
        self.save()

        TranslationMemoryEntry.objects.filter(translation=self).delete()
        self.mark_changed()

    def reject(self, user):
        """
        Reject translation.
        """
        from pontoon.base.models.translation_memory import TranslationMemoryEntry

        # Check if translation was approved or pretranslated or fuzzy.
        # We must do this before rejecting it.
        if self.approved or self.pretranslated or self.fuzzy:
            TranslationMemoryEntry.objects.filter(translation=self).delete()
            self.mark_changed()

        self.rejected = True
        self.rejected_user = user
        self.rejected_date = timezone.now()
        self.approved = False
        self.approved_user = None
        self.approved_date = None
        self.pretranslated = False
        self.fuzzy = False
        self.save()

    def unreject(self, user):
        """
        Unreject translation.
        """
        self.rejected = False
        self.unrejected_user = user
        self.unrejected_date = timezone.now()
        self.save()

    def serialize(self):
        data = {
            "pk": self.pk,
            "status": self.status,
            "string": self.string,
            "value": self.value,
        }
        if self.properties:
            data["properties"] = self.properties
        if self.pk:
            if errors := [error.message for error in self.errors.all()]:
                data["errors"] = errors
            if warnings := [warning.message for warning in self.warnings.all()]:
                data["warnings"] = warnings
        return data

    def mark_changed(self):
        """
        Mark the given locale as having changed translations since the
        last sync.
        """
        if self.entity.resource.project.is_db_project:
            return

        ChangedEntityLocale.objects.get_or_create(
            entity=self.entity, locale=self.locale
        )
