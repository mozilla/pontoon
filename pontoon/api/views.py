from datetime import datetime, time, timedelta
from types import SimpleNamespace

from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from psycopg2.errors import DeadlockDetected
from rest_framework import generics, status
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import (
    BooleanField,
    Exists,
    ExpressionWrapper,
    OuterRef,
    Prefetch,
    Q,
)
from django.db.models.functions import Greatest
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.html import escape
from django.utils.timezone import localdate, make_aware

from pontoon.actionlog.models import ActionLog
from pontoon.actionlog.utils import log_action
from pontoon.api.authentication import (
    IsPretranslator,
    PersonalAccessTokenAuthentication,
)
from pontoon.api.filters import TermFilter, TranslationMemoryFilter
from pontoon.api.throttling import SCOPED_THROTTLE_CLASSES
from pontoon.api.utils import (
    former_locale,
    former_project,
    get_locale_or_404,
    get_project_or_404,
    locales_by_code,
    redirect_with_query,
)
from pontoon.base import forms
from pontoon.base.badge_utils import badge_levels, new_badge_levels
from pontoon.base.get_entities import get_entities_for_project_locale
from pontoon.base.models import (
    Comment,
    Entity,
    Locale,
    Project,
    ProjectLocale,
    Resource,
    TranslatedResource,
    Translation,
    TranslationMemoryEntry,
)
from pontoon.base.services import readonly_exists, send_add_comment_notifications
from pontoon.base.user_utils import can_translate, get_user_by_username
from pontoon.messaging.notifications import send_badge_notification
from pontoon.pretranslation.pretranslate import get_pretranslation
from pontoon.settings.base import (
    PRETRANSLATION_API_MAX_CHARS,
    TERMINOLOGY_API_MAX_CHARS,
)
from pontoon.terminology.models import (
    Term,
    TermTranslation,
)
from pontoon.terminology.utils import get_terms_for_text
from pontoon.translations.utils import parse_source_string_to_json

from .serializers import (
    TRANSLATION_STATS_FIELDS,
    UPLOAD_KEYS_ERROR_LIMIT,
    UPLOAD_REQUEST_SCHEMA,
    EntitySearchSerializer,
    EntitySerializer,
    NestedEntitySerializer,
    NestedIndividualLocaleSerializer,
    NestedIndividualProjectSerializer,
    NestedLocaleSerializer,
    NestedProjectLocaleSerializer,
    NestedProjectSerializer,
    PretranslationResponseSerializer,
    TermSerializer,
    TranslationCommentRequestSerializer,
    TranslationCommentResponseSerializer,
    TranslationMemorySerializer,
    UploadPretranslationsResponseSerializer,
    UploadSuggestionsResponseSerializer,
    UploadTranslationsResponseSerializer,
    UserActionsResponseSerializer,
    UserTranslationSerializer,
)


class RequestFieldsMixin:
    """Mixin to parse the 'fields' query parameter into a set of requested field names."""

    def request_fields(self):
        fields_param = self.request.query_params.get("fields", "")
        return {fs for f in fields_param.split(",") if (fs := f.strip())}


class UserActionsView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        responses={200: UserActionsResponseSerializer},
        description="List translation actions for a project on a given date.",
    )
    def get(self, request, date, slug):
        try:
            start_date = make_aware(datetime.strptime(date, "%Y-%m-%d"))
        except ValueError:
            raise ValidationError("Bad Request in kwarg: 'date'.")

        end_date = start_date + timedelta(days=1)

        try:
            project = generics.get_object_or_404(Project, slug=slug)
        except Http404:
            visible_projects = Project.objects.visible_for(request.user)
            if (renamed := former_project(visible_projects, slug)) is None:
                raise
            return redirect_with_query(
                request, "user-actions", date=date, slug=renamed.slug
            )
        if not Project.objects.filter(pk=project.pk).visible_for(request.user).exists():
            raise PermissionDenied(
                "You do not have permission to access data for this project."
            )

        actions = ActionLog.objects.filter(
            action_type__startswith="translation:",
            created_at__gte=start_date,
            created_at__lt=end_date,
            translation__entity__resource__project=project,
        )

        actions = actions.prefetch_related(
            "performed_by__profile",
            "translation__entity__resource",
            "translation__errors",
            "translation__warnings",
            "translation__locale",
            "entity__resource",
            "locale",
        )

        output = []

        for action in actions:
            user = action.performed_by
            locale = action.locale or action.translation.locale
            entity = action.entity or action.translation.entity
            resource = entity.resource

            data = {
                "type": action.action_type,
                "is_implicit_action": action.is_implicit_action,
                "date": action.created_at,
                "user": {
                    "pk": user.pk,
                    "name": user.display_name,
                    "system_user": user.profile.system_user,
                },
                "locale": {
                    "pk": locale.pk,
                    "code": locale.code,
                    "name": locale.name,
                },
                "entity": {
                    "pk": entity.pk,
                    "key": entity.key,
                },
                "resource": {
                    "pk": resource.pk,
                    "path": resource.path,
                    "format": resource.format,
                },
            }

            if action.translation:
                data["translation"] = action.translation.serialize()

            output.append(data)

        return Response(
            {
                "actions": output,
                "project": {
                    "pk": project.pk,
                    "slug": project.slug,
                    "name": project.name,
                },
            }
        )


USER_TRANSLATIONS_DEFAULT_DAYS = 14
USER_TRANSLATIONS_MAX_DAYS = 30


@extend_schema(
    description=(
        "List translations submitted by a user, and created, approved, unapproved, "
        "rejected or unrejected within the date range, most recently changed "
        f"first. Defaults to the last {USER_TRANSLATIONS_DEFAULT_DAYS} days; the date "
        f"range can span at most {USER_TRANSLATIONS_MAX_DAYS} days."
    ),
    parameters=[
        OpenApiParameter(
            "start_date",
            str,
            description=(
                "First day of the range (YYYY-MM-DD). Defaults to "
                f"{USER_TRANSLATIONS_DEFAULT_DAYS} days before end_date."
            ),
        ),
        OpenApiParameter(
            "end_date",
            str,
            description="Last day of the range, inclusive (YYYY-MM-DD). Defaults to today.",
        ),
        OpenApiParameter("project", str, description="Project slug"),
        OpenApiParameter("locale", str, description="Locale code"),
        OpenApiParameter(
            "include",
            str,
            enum=["restored"],
            description=(
                "Use `restored` to also list translations by other users that the "
                "user unrejected, e.g. by uploading a matching suggestion."
            ),
        ),
    ],
)
class UserTranslationListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = UserTranslationSerializer

    def parse_date(self, name):
        value = self.request.query_params.get(name)
        if not value:
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d").date()
        except ValueError:
            raise ValidationError({name: ["Invalid date, use the YYYY-MM-DD format."]})

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Translation.objects.none()

        user = get_user_by_username(self.kwargs["username"])
        if user is None:
            raise Http404

        end_date = self.parse_date("end_date") or localdate()
        try:
            start_date = self.parse_date("start_date") or end_date - timedelta(
                days=USER_TRANSLATIONS_DEFAULT_DAYS
            )
            start = make_aware(datetime.combine(start_date, time.min))
            end = make_aware(datetime.combine(end_date + timedelta(days=1), time.min))
        except OverflowError:
            raise ValidationError({"end_date": ["Date out of range."]})
        if start_date > end_date:
            raise ValidationError(
                {"start_date": ["start_date must not be later than end_date."]}
            )
        if (end_date - start_date).days > USER_TRANSLATIONS_MAX_DAYS:
            raise ValidationError(
                {
                    "end_date": [
                        f"The date range can span at most {USER_TRANSLATIONS_MAX_DAYS} days."
                    ]
                }
            )

        include = self.request.query_params.get("include")
        if include not in (None, "", "restored"):
            raise ValidationError(
                {"include": ["The only supported value is restored."]}
            )
        # ActionLog keeps every unrejection, while unrejected_user only tracks the
        # latest one.
        unrejected_by_user = ActionLog.objects.filter(
            performed_by=user,
            action_type=ActionLog.ActionType.TRANSLATION_UNREJECTED,
        )
        users = Q(user=user)
        if include == "restored":
            # A subquery here would make Postgres scan the whole translation table.
            restored_ids = list(
                unrejected_by_user.values_list("translation_id", flat=True)
            )
            users |= Q(pk__in=restored_ids)

        visible_projects = Project.objects.visible_for(self.request.user)
        qs = Translation.objects.filter(
            users,
            Q(date__gte=start, date__lt=end)
            | Q(approved_date__gte=start, approved_date__lt=end)
            | Q(unapproved_date__gte=start, unapproved_date__lt=end)
            | Q(rejected_date__gte=start, rejected_date__lt=end)
            | Q(unrejected_date__gte=start, unrejected_date__lt=end),
            entity__resource__project__in=visible_projects,
        )

        if slug := self.request.query_params.get("project"):
            project = get_project_or_404(visible_projects, slug)
            qs = qs.filter(entity__resource__project=project)
        if code := self.request.query_params.get("locale"):
            locale = get_locale_or_404(code)
            qs = qs.filter(locale=locale)

        return (
            qs.select_related("locale", "entity__resource__project")
            .prefetch_related(
                Prefetch(
                    "comments",
                    queryset=Comment.objects.select_related("author").order_by(
                        "timestamp"
                    ),
                )
            )
            .annotate(
                last_change=Greatest(
                    "date",
                    "approved_date",
                    "unapproved_date",
                    "rejected_date",
                    "unrejected_date",
                ),
                restored=ExpressionWrapper(
                    Exists(unrejected_by_user.filter(translation=OuterRef("pk")))
                    & ~Q(user=user),
                    output_field=BooleanField(),
                ),
            )
            .order_by("-last_change", "-pk")
        )


class LocaleListView(RequestFieldsMixin, generics.ListAPIView):
    serializer_class = NestedLocaleSerializer

    def get_queryset(self):
        qs = Locale.objects.visible()

        requested = self.request_fields()

        # Only prefetch project data when requested
        if not requested or "projects" in requested:
            visible_projects = Project.objects.visible().visible_for(self.request.user)
            qs = qs.prefetch_related(
                Prefetch(
                    "project_locale",
                    queryset=ProjectLocale.objects.visible()
                    .filter(project__in=visible_projects)
                    .select_related("project"),
                    to_attr="fetched_project_locales",
                )
            )

        # Only gather stats when requested
        if not requested or requested & set(TRANSLATION_STATS_FIELDS):
            qs = qs.stats_data()

        return qs.distinct().order_by("code")


class LocaleIndividualView(RequestFieldsMixin, generics.RetrieveAPIView):
    serializer_class = NestedIndividualLocaleSerializer
    lookup_field = "code"

    def get_queryset(self):
        qs = Locale.objects.visible()

        requested = self.request_fields()

        # Only prefetch project data when requested
        if not requested or "projects" in requested:
            visible_projects = Project.objects.visible().visible_for(self.request.user)
            qs = qs.prefetch_related(
                Prefetch(
                    "project_locale",
                    queryset=ProjectLocale.objects.visible()
                    .filter(project__in=visible_projects)
                    .select_related("project"),
                    to_attr="fetched_project_locales",
                )
            )

        # Only gather stats when requested
        if not requested or requested & set(TRANSLATION_STATS_FIELDS):
            qs = qs.stats_data()

        return qs

    def retrieve(self, request, *args, **kwargs):
        try:
            return super().retrieve(request, *args, **kwargs)
        except Http404:
            if (renamed := former_locale(self.kwargs["code"])) is None:
                raise
            return redirect_with_query(request, "locale-individual", code=renamed.code)


class ProjectListView(RequestFieldsMixin, generics.ListAPIView):
    serializer_class = NestedProjectSerializer

    def get_queryset(self):
        query_params = self.request.query_params
        include_disabled = query_params.get("include_disabled", "").lower()
        include_system = query_params.get("include_system", "").lower()

        qs = Project.objects.visible().visible_for(self.request.user)

        requested = self.request_fields()

        # Only prefetch locale data when requested
        if not requested or "locales" in requested:
            qs = qs.prefetch_related(
                Prefetch(
                    "project_locale",
                    queryset=ProjectLocale.objects.visible().select_related("locale"),
                    to_attr="fetched_project_locales",
                )
            )

        # Only prefetch contact when requested
        if not requested or "contact" in requested:
            qs = qs.prefetch_related("contact")

        # Only prefetch tags when requested
        if not requested or "tags" in requested:
            qs = qs.prefetch_related("tags")

        if not requested or "is_db_project" in requested:
            qs = qs.prefetch_related("repositories")

        filters = Q()
        if include_disabled == "true":
            filters |= Q(disabled=True)
        if include_system == "true":
            filters |= Q(system_project=True)
        if filters:
            qs = (
                qs
                | Project.objects.visible_for(self.request.user)
                .filter(filters)
                .distinct()
            )

        # Only gather stats when requested
        if not requested or requested & set(TRANSLATION_STATS_FIELDS):
            qs = qs.stats_data()

        return qs.order_by("slug")


class ProjectIndividualView(RequestFieldsMixin, generics.RetrieveAPIView):
    serializer_class = NestedIndividualProjectSerializer
    lookup_field = "slug"

    def get_queryset(self):
        qs = Project.objects.available().visible_for(self.request.user)

        requested = self.request_fields()

        # Only prefetch locale data when requested
        if not requested or "locales" in requested:
            qs = qs.prefetch_related(
                Prefetch(
                    "project_locale",
                    queryset=ProjectLocale.objects.visible().select_related("locale"),
                    to_attr="fetched_project_locales",
                )
            )

        # Only prefetch contact when requested
        if not requested or "contact" in requested:
            qs = qs.prefetch_related("contact")

        # Only prefetch tags when requested
        if not requested or "tags" in requested:
            qs = qs.prefetch_related("tags")

        if not requested or "is_db_project" in requested:
            qs = qs.prefetch_related("repositories")

        # Only gather stats when requested
        if not requested or requested & set(TRANSLATION_STATS_FIELDS):
            qs = qs.stats_data()

        return qs.distinct()

    def retrieve(self, request, *args, **kwargs):
        try:
            return super().retrieve(request, *args, **kwargs)
        except Http404:
            visible_projects = Project.objects.available().visible_for(request.user)
            renamed = former_project(visible_projects, self.kwargs["slug"])
            if renamed is None:
                raise
            return redirect_with_query(request, "project-individual", slug=renamed.slug)


class EntityListView(RequestFieldsMixin, generics.ListAPIView):
    serializer_class = EntitySerializer

    def get_queryset(self):
        visible_projects = Project.objects.visible().visible_for(self.request.user)
        qs = Entity.objects.filter(
            resource__project__in=visible_projects,
        ).prefetch_related("resource")

        requested = self.request_fields()

        if not requested or "project" in requested:
            qs = qs.prefetch_related("resource__project")

        return qs.order_by("id")


class EntityIndividualView(RequestFieldsMixin, generics.RetrieveAPIView):
    serializer_class = NestedEntitySerializer

    def get_queryset(self):
        visible_projects = Project.objects.visible().visible_for(self.request.user)
        qs = Entity.objects.filter(
            resource__project__in=visible_projects,
        )

        requested = self.request_fields()

        if not requested or "translations" in requested:
            qs = qs.prefetch_related(
                Prefetch(
                    "translation_set",
                    queryset=Translation.objects.filter(approved=True)
                    .select_related("locale")
                    .order_by("locale__code"),
                    to_attr="filtered_translations",
                )
            )
        return qs

    def get_object(self):
        queryset = self.get_queryset()
        if "pk" in self.kwargs:
            return get_object_or_404(queryset, pk=self.kwargs["pk"])

        try:
            return queryset.get_by_key(
                self.kwargs["project"],
                self.kwargs["resource"],
                self.kwargs["entity"],
            )
        except Entity.DoesNotExist:
            raise Http404
        except Entity.MultipleObjectsReturned:
            raise ValidationError(
                {"entity": ["Multiple entities match this key. Use the entity ID."]}
            )


class EntityIndividualByPathView(EntityIndividualView):
    @extend_schema(operation_id="entities_retrieve_by_path")
    def get(self, request, *args, **kwargs):
        try:
            return super().get(request, *args, **kwargs)
        except Http404:
            renamed = former_project(Project.objects.all(), kwargs["project"])
            if (
                renamed is None
                or not self.get_queryset()
                .filter(
                    resource__project=renamed,
                    resource__path=kwargs["resource"],
                    key__overlap=[kwargs["entity"]],
                )
                .exists()
            ):
                raise
            return redirect_with_query(
                request,
                "entity-individual-alternate",
                project=renamed.slug,
                resource=kwargs["resource"],
                entity=kwargs["entity"],
            )


class ProjectLocaleIndividualView(RequestFieldsMixin, generics.RetrieveAPIView):
    serializer_class = NestedProjectLocaleSerializer

    def visible_project_locales(self):
        return ProjectLocale.objects.filter(
            project__in=Project.objects.visible_for(self.request.user)
        )

    def get_queryset(self):
        slug = self.kwargs["slug"]
        code = self.kwargs["code"]

        qs = self.visible_project_locales().filter(
            project__slug=slug, locale__code=code
        )

        requested = self.request_fields()

        # Only prefetch locale when requested
        if not requested or "locale" in requested:
            qs = qs.prefetch_related("locale")

        # Only prefetch project when requested
        if not requested or "project" in requested:
            qs = qs.prefetch_related("project")

        # Only gather stats when requested
        if not requested or requested & set(TRANSLATION_STATS_FIELDS):
            project = get_object_or_404(
                Project.objects.visible_for(self.request.user), slug=slug
            )
            qs = qs.stats_data(project)

        return qs

    def get_object(self):
        queryset = self.get_queryset()
        slug = self.kwargs["slug"]
        code = self.kwargs["code"]

        obj = get_object_or_404(queryset, project__slug=slug, locale__code=code)

        return obj

    def retrieve(self, request, *args, **kwargs):
        try:
            return super().retrieve(request, *args, **kwargs)
        except Http404:
            code = self.kwargs["code"]
            slug = self.kwargs["slug"]

            renamed_locale = former_locale(code)
            renamed_project = former_project(Project.objects.all(), slug)
            if renamed_locale is None and renamed_project is None:
                raise

            if renamed_locale is not None:
                code = renamed_locale.code
            if renamed_project is not None:
                slug = renamed_project.slug
            if (
                not self.visible_project_locales()
                .filter(project__slug=slug, locale__code=code)
                .exists()
            ):
                raise
            return redirect_with_query(
                request, "project-locale-individual", code=code, slug=slug
            )


class TermSearchListView(RequestFieldsMixin, generics.ListAPIView):
    serializer_class = TermSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = TermFilter

    def get_queryset(self):
        locale = self.request.query_params.get("locale", "")

        qs = Term.objects.order_by("id")

        requested = self.request_fields()

        # Only prefetch translation_text when requested
        if not requested or "translation_text" in requested:
            qs = qs.prefetch_related(
                (
                    Prefetch(
                        "translations",
                        queryset=TermTranslation.objects.filter(
                            locale__in=locales_by_code(locale)
                        ).select_related("locale"),
                        to_attr="filtered_translations",
                    )
                ),
            ).select_related("entity")

        return qs


class TermMatchListView(generics.ListAPIView):
    """Terms matching a text."""

    serializer_class = TermSerializer
    queryset = Term.objects.none()
    throttle_classes = SCOPED_THROTTLE_CLASSES
    throttle_scope = "terminology"

    @extend_schema(
        parameters=[
            OpenApiParameter("locale", str, required=True, description="Locale code."),
            OpenApiParameter(
                "text",
                str,
                required=True,
                description="Text to match terms against "
                f"(max {TERMINOLOGY_API_MAX_CHARS} characters).",
            ),
        ],
        responses={
            200: TermSerializer(many=True),
            400: OpenApiResponse(
                description="Missing parameter, or a text that is too long."
            ),
            404: OpenApiResponse(description="Unknown locale."),
            429: OpenApiResponse(description="Rate limit exceeded."),
        },
        description=(
            "Find all known terms appearing in a text, with their "
            "translation in the given locale."
        ),
    )
    def get(self, request, *args, **kwargs):
        return super().get(request, *args, **kwargs)

    def get_queryset(self):
        locale_code = self.request.query_params.get("locale")
        text = self.request.query_params.get("text", "")

        errors = {}
        if not locale_code:
            errors["locale"] = ["This field is required."]
        if not text.strip():
            errors["text"] = ["This field is required."]
        if len(text) > TERMINOLOGY_API_MAX_CHARS:
            errors["text"] = [
                f"Text exceeds maximum length of {TERMINOLOGY_API_MAX_CHARS} characters."
            ]
        if errors:
            raise ValidationError(errors)

        locale = get_locale_or_404(locale_code)

        return get_terms_for_text(locale, text)


class TranslationMemorySearchListView(generics.ListAPIView):
    serializer_class = TranslationMemorySerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = TranslationMemoryFilter
    queryset = TranslationMemoryEntry.objects.select_related(
        "project", "locale"
    ).order_by("id")


class TranslationSearchListView(RequestFieldsMixin, generics.ListAPIView):
    serializer_class = EntitySearchSerializer
    queryset = Entity.objects.none()

    def get_queryset(self):
        query_params = self.request.query_params.copy()
        text = query_params.get("text")
        locale = query_params.get("locale")

        if query_params.get("search_identifiers", "").lower() != "true":
            query_params.pop("search_identifiers", None)
        if query_params.get("search_match_case", "").lower() != "true":
            query_params.pop("search_match_case", None)
        if query_params.get("search_match_whole_word", "").lower() != "true":
            query_params.pop("search_match_whole_word", None)

        errors = {}
        if not text:
            errors["text"] = ["This field is required."]
        if not locale:
            errors["locale"] = ["This field is required."]
        if errors:
            raise ValidationError(errors)

        query_params["search"] = query_params.pop("text")[0]
        query_params["project"] = query_params.get("project", "all-projects")

        form = forms.GetEntitiesForm(query_params)

        if not form.is_valid():
            raise ValidationError(form.errors)

        locale_code = form.cleaned_data["locale"]
        locale = get_locale_or_404(locale_code)

        project_slug = form.cleaned_data["project"]

        if project_slug == "all-projects":
            project = Project(slug="all-projects")
        else:
            project = get_project_or_404(
                Project.objects.visible_for(self.request.user), project_slug
            )

        restrict_to_keys = (
            "search",
            "search_identifiers",
            "search_match_case",
            "search_match_whole_word",
        )
        form_data = {
            k: form.cleaned_data[k] for k in restrict_to_keys if k in form.cleaned_data
        }

        try:
            qs = get_entities_for_project_locale(
                self.request.user, project, locale, status="translated", **form_data
            ).select_related("resource__project")

            requested = self.request_fields()

            # Only prefetch translation_text when requested
            if not requested or "translation" in requested:
                qs = qs.prefetch_related(
                    (
                        Prefetch(
                            "translation_set",
                            queryset=(
                                Translation.objects.filter(locale=locale, approved=True)
                            ).select_related("locale"),
                            to_attr="active_translations",
                        )
                    ),
                )

        except ValueError as error:
            raise ValueError(error)

        return qs


class PretranslationView(APIView):
    permission_classes = [IsAuthenticated, IsPretranslator]
    authentication_classes = [PersonalAccessTokenAuthentication]

    @extend_schema(
        parameters=[
            OpenApiParameter("locale", str, required=True, description="Locale code."),
            OpenApiParameter(
                "resource_format",
                str,
                enum=Resource.Format.values,
                description="Source format; omit for plain text.",
            ),
        ],
        request={
            "text/plain": {
                "type": "string",
                "maxLength": PRETRANSLATION_API_MAX_CHARS,
                "description": "Source string to pretranslate.",
            }
        },
        responses={
            200: PretranslationResponseSerializer,
            400: OpenApiResponse(
                description="Missing or invalid parameters, text, format, or syntax."
            ),
            403: OpenApiResponse(
                description="Authentication required, or user is not a member of the pretranslators group."
            ),
            404: OpenApiResponse(description="Unknown locale."),
        },
        description=(
            "Pretranslate a source string using a 100% translation memory match, "
            "falling back to Google Translate."
        ),
    )
    def post(self, request):
        resource_format = request.query_params.get("resource_format")
        locale = request.query_params.get("locale")

        errors = {}
        try:
            text = request.body.decode("utf-8")
        except UnicodeDecodeError:
            errors["text"] = ["Unable to decode request body as UTF-8."]
            text = None

        if text is not None:
            if len(text) > PRETRANSLATION_API_MAX_CHARS:
                errors["text"] = [
                    f"Text exceeds maximum length of {PRETRANSLATION_API_MAX_CHARS} characters."
                ]
            elif not text.strip():
                errors["text"] = ["This field is required."]

        if not locale:
            errors["locale"] = ["This field is required."]
        if resource_format and resource_format not in set(Resource.Format):
            errors["resource_format"] = ["Choose a correct resource format."]
        if errors:
            raise ValidationError(errors)

        locale = get_locale_or_404(locale)

        fmt = resource_format or None
        project = SimpleNamespace(slug="temp-project")
        resource = SimpleNamespace(project=project, format=fmt)

        # TODO: refactor `get_pretranslation` (and `Pretranslation`) to accept the
        # parsed `(value, properties)` directly, so callers not backed by a synced
        # row don't need to fake `Project`, `Resource`, and `Entity` objects just
        # to satisfy the attribute access in the pipeline. `key` is only read by
        # `Pretranslation.serialize()`, to id an Entry that `set_accesskey()`
        # ignores — once that serialization goes away, `parse_source_string_to_json`
        # can stop returning an identifier nothing uses.
        try:
            # Parsing happens here (not before) so invalid syntax for the chosen
            # format is reported as a 400 rather than escaping as a 500.
            key, value, properties = parse_source_string_to_json(fmt, text)
            entity = SimpleNamespace(
                resource=resource,
                string=text,
                key=key,
                value=value,
                properties=properties,
            )
            pretranslation = get_pretranslation(entity=entity, locale=locale)
        except Exception as e:
            return Response(
                {
                    "error": f"An error occurred: {str(e)}. Please verify the resource format and syntax."
                },
                status=400,
            )

        return Response({"text": pretranslation[0], "author": pretranslation[1]})


class UploadConflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = (
        "A concurrent upload or review changed the same translations. "
        "Retry the request."
    )


def upload_schema(
    response,
    *,
    accepted: str,
    forbidden: str,
    description: str,
):
    """OpenAPI schema of an upload endpoint, with the error responses they all share."""
    return extend_schema(
        request={"multipart/form-data": UPLOAD_REQUEST_SCHEMA},
        responses={
            200: OpenApiResponse(response=response, description=accepted),
            400: OpenApiResponse(
                description="Invalid parameters, or a file that is too large, "
                "cannot be parsed, or contains no translations."
            ),
            403: OpenApiResponse(description=forbidden),
            404: OpenApiResponse(
                description="Unknown or disabled project, unknown locale or resource, "
                "or a project or resource not enabled for the locale."
            ),
            409: OpenApiResponse(
                description="A concurrent upload or review changed the same "
                "translations."
            ),
            429: OpenApiResponse(description="Rate limit exceeded."),
        },
        description=description,
    )


class UploadView(APIView):
    """Shared behavior of endpoints writing translations from an uploaded file."""

    permission_classes = [IsAuthenticated]
    throttle_classes = SCOPED_THROTTLE_CLASSES
    # Endpoints share a single upload quota per user.
    throttle_scope = "upload"

    def upload_target(self, request) -> tuple[Project, Locale, Resource, UploadedFile]:
        """The project, locale, resource and file of an upload request."""
        form = forms.UploadTranslationsAPIForm(request.data, request.FILES)
        if not form.is_valid():
            raise ValidationError(form.errors)

        code = form.cleaned_data["locale"]
        project_slug = form.cleaned_data["project"]
        res_path = form.cleaned_data["resource"]

        locale = get_locale_or_404(code)
        project = get_project_or_404(
            Project.objects.visible_for(request.user).available(), project_slug
        )
        # Resources of DB projects have a blank format, so uploaded files can't be
        # parsed. See https://github.com/mozilla/pontoon/issues/4567
        if project.is_db_project:
            raise PermissionDenied("Uploads are not supported for this project.")

        get_object_or_404(ProjectLocale, project=project, locale=locale)

        if not can_translate(request.user, project, locale) or readonly_exists(
            project, locale
        ):
            raise PermissionDenied("You don't have permission to upload files.")

        resource = get_object_or_404(
            Resource, project=project, path=res_path, obsolete=False
        )
        if not TranslatedResource.objects.filter(
            resource=resource, locale=locale
        ).exists():
            raise Http404(f"{res_path} is not available for locale {locale.code}.")

        uploadfile = form.cleaned_data["uploadfile"]
        try:
            forms.validate_uploaded_file(uploadfile, res_path)
        except DjangoValidationError as error:
            raise ValidationError({"uploadfile": error.messages})

        return project, locale, resource, uploadfile

    def run_import(self, importer, *args):
        """
        Run an import in a transaction, reporting its failures as API errors.

        Returns the import result and the badge levels the user reached through it,
        after notifying them of each.
        """
        from pontoon.sync.upload import UploadConflictError, UploadError

        user = self.request.user
        levels_before = badge_levels(user)
        try:
            with transaction.atomic():
                result = importer(*args)
        except UploadError as error:
            raise ValidationError({"uploadfile": [str(error)]})
        except (IntegrityError, UploadConflictError):
            raise UploadConflict()
        except OperationalError as error:
            if isinstance(error.__cause__, DeadlockDetected):
                raise UploadConflict()
            raise

        new_levels = new_badge_levels(user, levels_before)
        for badge, level in new_levels:
            send_badge_notification(user, badge, level)
        return result, new_levels

    def badge_updates(self, levels: list[tuple[str, int]]) -> dict:
        """Response field reporting the badge levels the user reached through the import."""
        return {
            "badge_updates": [
                {"name": badge, "level": level} for badge, level in levels
            ]
        }

    def translations(self, result) -> dict:
        """Response field reporting the IDs of the translations written by the import."""
        return {
            "translations": [
                {"key": list(key), "id": pk}
                for key, pk in result.translation_ids.items()
            ]
        }

    def undefined_keys(self, result) -> dict:
        """Response fields reporting the keys with no matching entity in Pontoon."""
        return {
            "undefined_keys": [
                list(key) for key in result.undefined_keys[:UPLOAD_KEYS_ERROR_LIMIT]
            ],
            "undefined_keys_count": len(result.undefined_keys),
        }

    def failed_checks(self, result) -> dict:
        """Response fields reporting the keys left out because they fail checks."""
        return {
            "failed_checks": [
                {"key": list(fc.key), "errors": fc.errors, "warnings": fc.warnings}
                for fc in result.failed_checks[:UPLOAD_KEYS_ERROR_LIMIT]
            ],
            "failed_checks_count": len(result.failed_checks),
        }


class UploadTranslationsView(UploadView):
    @upload_schema(
        UploadTranslationsResponseSerializer,
        accepted="Upload accepted. Reports the number of translations updated and "
        "unchanged, the IDs of the translations updated, and the keys not found in "
        "Pontoon.",
        forbidden="Missing translate permission, or read-only project locale.",
        description=(
            "Update translations from an uploaded file, as the authenticated user. "
            "Requires translator rights for the target locale, and a project locale "
            "that is not read-only. The upload is additive: translations missing from "
            "the file are left untouched, and strings identical to the current "
            "translations are ignored, as are keys not found in Pontoon."
        ),
    )
    def post(self, request):
        from pontoon.sync.upload import import_uploaded_file

        project, locale, resource, uploadfile = self.upload_target(request)

        result, badges = self.run_import(
            import_uploaded_file, project, locale, resource, uploadfile, request.user
        )

        return Response(
            {
                "updated": result.updated,
                "unchanged": result.unchanged,
                **self.translations(result),
                **self.undefined_keys(result),
                **self.badge_updates(badges),
            }
        )


class UploadPretranslationsView(UploadView):
    permission_classes = [IsAuthenticated, IsPretranslator]

    @upload_schema(
        UploadPretranslationsResponseSerializer,
        accepted="Upload accepted. Reports how the pretranslations were stored, the "
        "IDs of the pretranslations stored, and the keys not found in Pontoon.",
        forbidden="Missing membership of the pretranslators group, missing translate "
        "permission, or read-only project locale.",
        description=(
            "Store translations from an uploaded translation file as pretranslations. "
            "This API requires the user to be a member of the `pretranslators` group, "
            "in addition to have translator rights for the target locale and project. "
            "The project locale should also not be set as read-only. "
            "Strings with an approved translation are skipped, as are translations "
            "marked as fuzzy in the uploaded file and keys "
            "not found in Pontoon. A previous, different pretranslation or fuzzy "
            "translation is rejected and replaced. Unreviewed suggestions are kept: "
            "a suggestion matching the uploaded translation is converted to a "
            "pretranslation, preserving its original author. An uploaded translation "
            "that fails quality checks is left out, so that a broken translation does "
            "not replace a good one."
        ),
    )
    def post(self, request):
        from pontoon.sync.upload import import_uploaded_pretranslations

        project, locale, resource, uploadfile = self.upload_target(request)

        result, badges = self.run_import(
            import_uploaded_pretranslations,
            project,
            locale,
            resource,
            uploadfile,
            request.user,
        )

        return Response(
            {
                "created": result.created,
                "replaced": result.replaced,
                "converted": result.converted,
                "unchanged": result.unchanged,
                "skipped": result.skipped,
                **self.translations(result),
                **self.failed_checks(result),
                **self.undefined_keys(result),
                **self.badge_updates(badges),
            }
        )


class UploadSuggestionsView(UploadView):
    @upload_schema(
        UploadSuggestionsResponseSerializer,
        accepted="Upload accepted. Reports the number of suggestions created and "
        "restored, and their IDs, the translations Pontoon already had, and the keys "
        "not found in Pontoon.",
        forbidden="Missing translate permission, or read-only project locale.",
        description=(
            "Store translations from an uploaded translation file as unreviewed "
            "suggestions, authored by the authenticated user. Requires translator "
            "rights for the target locale, and a project locale that is not "
            "read-only, which is stricter than the editor, where any user can "
            "suggest: a write API that did not require them would let a single "
            "account flood a locale with suggestions. Nothing already in Pontoon is "
            "replaced or rejected: every uploaded translation is stored as a "
            "suggestion, unless the string already has an unrejected translation "
            "with the same value, in any review state. A rejected translation "
            "matching the upload is unrejected instead, becoming a pending "
            "suggestion again. "
            "Keys not found in Pontoon are ignored, and the fuzzy flag of the "
            "uploaded file is ignored as well, as a suggestion is unreviewed by "
            "definition. Uploaded translations reported with errors are left out, as "
            "the editor rejects them too; translations with warnings are stored."
        ),
    )
    def post(self, request):
        from pontoon.sync.upload import import_uploaded_suggestions

        project, locale, resource, uploadfile = self.upload_target(request)

        result, badges = self.run_import(
            import_uploaded_suggestions,
            project,
            locale,
            resource,
            uploadfile,
            request.user,
        )

        return Response(
            {
                "created": result.created,
                "restored": result.restored,
                "unchanged": result.unchanged,
                **self.translations(result),
                **self.failed_checks(result),
                **self.undefined_keys(result),
                **self.badge_updates(badges),
            }
        )


class TranslationCommentView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = SCOPED_THROTTLE_CLASSES
    throttle_scope = "comment"

    @extend_schema(
        request=TranslationCommentRequestSerializer,
        responses={
            201: OpenApiResponse(
                response=TranslationCommentResponseSerializer,
                description="Comment added.",
            ),
            400: OpenApiResponse(description="Missing or invalid fields."),
            403: OpenApiResponse(
                description="Not authenticated, invalid or expired token, missing "
                "CSRF token, or missing translate permission for the locale of the "
                "translation."
            ),
            404: OpenApiResponse(
                description="Unknown translation, a translation of an obsolete "
                "string or in a disabled or private project, or a project not enabled "
                "for the locale."
            ),
            429: OpenApiResponse(description="Rate limit exceeded."),
        },
        description=(
            "Add a comment to a translation, as the authenticated user. Requires "
            "translator rights for the locale of the translation, which is stricter "
            "than the editor, where any user can comment: a write API that did not "
            "require them would let a single account flood a locale with comments. "
            "The content is plain text: HTML is escaped, so mentions are not "
            "supported. The author and reviewers of the translation and the authors "
            "of other comments on it are notified, but unlike in the editor, not "
            "all translators and managers of the locale. Pass `notify: false` to "
            "skip notifications, e.g. when the translation already awaits review."
        ),
    )
    def post(self, request):
        serializer = TranslationCommentRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        translation = get_object_or_404(
            Translation.objects.select_related("entity__resource__project", "locale"),
            pk=serializer.validated_data["translation"],
            entity__obsolete=False,
            entity__resource__project__disabled=False,
            entity__resource__project__in=Project.objects.visible_for(request.user),
        )
        entity = translation.entity
        project = entity.resource.project
        locale = translation.locale

        project_locale = get_object_or_404(
            ProjectLocale, project=project, locale=locale
        )
        if not can_translate(request.user, project, locale, project_locale):
            raise PermissionDenied(
                "You don't have permission to comment on this translation."
            )

        # Store the plain text the way the editor stores comments: as HTML, in a
        # paragraph. Line breaks are kept.
        content = f"<p>{escape(serializer.validated_data['content'])}</p>"

        with transaction.atomic():
            comment = Comment.objects.create(
                author=request.user, translation=translation, content=content
            )
            log_action(
                ActionLog.ActionType.COMMENT_ADDED,
                request.user,
                translation=translation,
            )
            if serializer.validated_data["notify"]:
                # A client reviewing many translations would otherwise notify every
                # translator of the locale about each comment.
                send_add_comment_notifications(
                    request.user,
                    content,
                    entity,
                    locale,
                    translation,
                    notify_team=False,
                )

        return Response(
            TranslationCommentResponseSerializer(comment).data,
            status=status.HTTP_201_CREATED,
        )
