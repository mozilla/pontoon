from io import StringIO
from types import SimpleNamespace

import pytest

from drf_spectacular.drainage import reset_generator_stats
from moz.l10n.formats.fluent import fluent_parse_entry
from moz.l10n.formats.mf2 import mf2_parse_message
from moz.l10n.message import message_to_json
from rest_framework.request import Request
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from django.contrib.auth.hashers import make_password
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.management import call_command
from django.db.models import Prefetch
from django.utils.timezone import now, timedelta

from pontoon.actionlog.models import ActionLog
from pontoon.api.models import PersonalAccessToken
from pontoon.api.serializers import EntitySearchSerializer
from pontoon.base.models.locale import Locale
from pontoon.base.models.project import Project
from pontoon.base.models.project_locale import ProjectLocale
from pontoon.base.models.resource import Resource
from pontoon.base.models.translation_memory import TranslationMemoryEntry
from pontoon.settings.base import (
    PRETRANSLATION_API_MAX_CHARS,
    TERMINOLOGY_API_MAX_CHARS,
)
from pontoon.terminology.models import Term, TermTranslation
from pontoon.test.factories import (
    EntityFactory,
    LocaleCodeHistoryFactory,
    LocaleFactory,
    ProjectFactory,
    ProjectSlugHistoryFactory,
    ResourceFactory,
    TranslatedResourceFactory,
    TranslationCommentFactory,
    TranslationFactory,
)


@pytest.mark.django_db
def test_user_actions_project_not_visible(member):
    client = APIClient()
    client.force_authenticate(user=member.user)

    private_project = ProjectFactory(
        slug="private-project",
        visibility="private",
    )

    date = now().strftime("%Y-%m-%d")

    response = client.get(
        f"/api/v2/user-actions/{date}/project/{private_project.slug}/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 403
    assert response.data == {
        "detail": "You do not have permission to access data for this project."
    }


@pytest.mark.django_db
def test_user_actions_renamed_slug_redirects(member):
    project = ProjectFactory(slug="new-slug")
    ProjectSlugHistoryFactory(project=project, old_slug="old-slug")

    response = member.client.get(
        "/api/v2/user-actions/2025-01-01/project/old-slug/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 302
    assert response["Location"] == "/api/v2/user-actions/2025-01-01/project/new-slug/"


@pytest.mark.django_db
def test_user_actions_renamed_private_project_not_redirected(member):
    project = ProjectFactory(slug="new-slug", visibility="private")
    ProjectSlugHistoryFactory(project=project, old_slug="old-slug")

    response = member.client.get(
        "/api/v2/user-actions/2025-01-01/project/old-slug/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 404
    assert "Location" not in response


@pytest.mark.django_db
def test_user_actions_includes_implicit_flag(member):
    client = APIClient()
    client.force_authenticate(user=member.user)

    project = ProjectFactory(slug="public-project", visibility="public")
    resource = ResourceFactory(project=project)
    entity = EntityFactory(resource=resource)
    translation = TranslationFactory(entity=entity, user=member.user)

    # Self-approval on submission: created + implicit approved.
    ActionLog.objects.create(
        action_type=ActionLog.ActionType.TRANSLATION_CREATED,
        performed_by=member.user,
        translation=translation,
    )
    ActionLog.objects.create(
        action_type=ActionLog.ActionType.TRANSLATION_APPROVED,
        performed_by=member.user,
        translation=translation,
        is_implicit_action=True,
    )

    date = now().strftime("%Y-%m-%d")
    response = client.get(
        f"/api/v2/user-actions/{date}/project/{project.slug}/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 200
    actions = response.data["actions"]
    flags = {action["type"]: action["is_implicit_action"] for action in actions}
    assert flags == {
        "translation:created": False,
        "translation:approved": True,
    }


def test_schema_documents_user_actions_and_entity_lookups():
    response = APIClient().get(
        "/api/v2/schema/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 200
    paths = response.data["paths"]
    assert paths["/api/v2/user-actions/{date}/project/{slug}/"]["get"]["responses"][
        "200"
    ]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/UserActionsResponse"
    }
    resource_schema = response.data["components"]["schemas"]["UserActionResource"]
    assert {"$ref": "#/components/schemas/BlankEnum"} in resource_schema["properties"][
        "format"
    ]["oneOf"]
    assert paths["/api/v2/entities/{id}/"]["get"]["operationId"] == (
        "entities_retrieve"
    )
    assert (
        paths["/api/v2/entities/{project}/{resource}/{entity}/"]["get"]["operationId"]
        == "entities_retrieve_by_path"
    )


@pytest.fixture
def user_translations_url(user_b):
    return f"/api/v2/users/{user_b.username}/translations/"


@pytest.mark.django_db
def test_user_translations_requires_authentication(user_translations_url):
    response = APIClient().get(user_translations_url, HTTP_ACCEPT="application/json")

    assert response.status_code == 403


@pytest.mark.django_db
def test_user_translations_unknown_user(member):
    response = member.client.get(
        "/api/v2/users/unknown-user/translations/", HTTP_ACCEPT="application/json"
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_user_translations_profile_username_takes_precedence(member, user_b, user_c):
    user_c.profile.username = user_b.username
    user_c.profile.save()
    TranslationFactory(user=user_b)
    translation = TranslationFactory(user=user_c)

    response = member.client.get(
        f"/api/v2/users/{user_b.username}/translations/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 200
    assert response.data["count"] == 1
    assert response.data["results"][0]["translation_pk"] == translation.pk


@pytest.mark.django_db
def test_user_translations_output(member, user_b, user_c, user_translations_url):
    project = ProjectFactory(slug="public-project", name="Public Project")
    resource = ResourceFactory(
        project=project, path="main.properties", format="properties"
    )
    entity = EntityFactory(resource=resource, key=["key"])
    locale = LocaleFactory(code="xx-test", name="Test Locale")
    translation = TranslationFactory(
        entity=entity,
        locale=locale,
        user=user_b,
        string="Traduzione",
        value=["Traduzione"],
        rejected=True,
        rejected_date=now(),
    )
    TranslationCommentFactory(translation=translation, author=user_c, content="No")
    # Translations by other users are excluded
    TranslationFactory(entity=entity, locale=locale, user=user_c)

    response = member.client.get(user_translations_url, HTTP_ACCEPT="application/json")

    assert response.status_code == 200
    assert response.data["count"] == 1
    result = response.data["results"][0]
    assert result["translation_pk"] == translation.pk
    assert result["preview"] == "Traduzione"
    assert result["value"] == ["Traduzione"]
    assert result["properties"] is None
    assert result["format"] == "properties"
    assert result["status"] == "rejected"
    assert result["approved_date"] is None
    assert result["rejected_date"] is not None
    assert result["entity"] == "key"
    assert result["resource"] == "main.properties"
    assert result["project"] == "public-project"
    assert result["locale"] == "xx-test"
    assert result["url"] == (
        f"http://testserver/xx-test/public-project/main.properties/?string={entity.pk}"
    )
    assert len(result["comments"]) == 1
    assert result["comments"][0]["author"] == {
        "username": user_c.username,
        "name": user_c.display_name,
    }
    assert result["comments"][0]["content"] == "No"


@pytest.mark.django_db
def test_user_translations_message_content(member, user_b, user_translations_url):
    xliff_resource = ResourceFactory(path="app.xliff", format="xliff")
    xliff_string = "Accept {$arg @source=|%@|} terms"
    xliff = TranslationFactory(
        entity=EntityFactory(resource=xliff_resource),
        user=user_b,
        string=xliff_string,
        value=message_to_json(mf2_parse_message(xliff_string)),
    )

    ftl_resource = ResourceFactory(path="app.ftl", format="fluent")
    ftl_string = "msg = Value\n    .title = Title\n"
    ftl_entry = fluent_parse_entry(ftl_string)
    ftl = TranslationFactory(
        entity=EntityFactory(resource=ftl_resource, string=ftl_string),
        user=user_b,
        string=ftl_string,
        value=message_to_json(ftl_entry.value),
        properties={
            name: message_to_json(msg) for name, msg in ftl_entry.properties.items()
        },
    )

    response = member.client.get(user_translations_url, HTTP_ACCEPT="application/json")

    assert response.status_code == 200
    results = {t["translation_pk"]: t for t in response.data["results"]}

    assert results[xliff.pk]["preview"] == "Accept %@ terms"
    assert results[xliff.pk]["value"] == xliff.value
    assert results[xliff.pk]["properties"] is None
    assert results[xliff.pk]["format"] == "xliff"

    assert results[ftl.pk]["preview"] == "Value"
    assert results[ftl.pk]["value"] == ["Value"]
    assert results[ftl.pk]["properties"] == {"title": ["Title"]}
    assert results[ftl.pk]["format"] == "fluent"


@pytest.mark.django_db
def test_user_translations_comment_without_author(
    member, user_b, user_translations_url
):
    translation = TranslationFactory(user=user_b)
    TranslationCommentFactory(translation=translation, author=None)

    response = member.client.get(user_translations_url, HTTP_ACCEPT="application/json")

    assert response.data["results"][0]["comments"][0]["author"] is None


@pytest.mark.django_db
@pytest.mark.parametrize(
    "format, key, expected",
    [
        ("properties", ["menu", "file", "open"], "open • file • menu"),
        ("gettext", ["Source string", "context"], "context"),
        ("gettext", ["Source string"], None),
    ],
)
def test_user_translations_entity(
    member, user_b, user_translations_url, format, key, expected
):
    resource = ResourceFactory(format=format)
    TranslationFactory(user=user_b, entity=EntityFactory(resource=resource, key=key))

    response = member.client.get(user_translations_url, HTTP_ACCEPT="application/json")

    assert response.data["results"][0]["entity"] == expected


@pytest.mark.django_db
def test_user_translations_date_range(member, user_b, user_translations_url):
    today = now()
    recent = TranslationFactory(user=user_b, date=today - timedelta(days=3))
    old = TranslationFactory(user=user_b, date=today - timedelta(days=20))
    TranslationFactory(user=user_b, date=today - timedelta(days=40))

    def get_pks(**params):
        response = member.client.get(
            user_translations_url, params, HTTP_ACCEPT="application/json"
        )
        assert response.status_code == 200
        return [t["translation_pk"] for t in response.data["results"]]

    # Default: last 14 days
    assert get_pks() == [recent.pk]

    # end_date is inclusive, results are sorted by most recent first
    start = (today - timedelta(days=25)).strftime("%Y-%m-%d")
    end = today.strftime("%Y-%m-%d")
    assert get_pks(start_date=start, end_date=end) == [recent.pk, old.pk]

    old_day = (today - timedelta(days=20)).strftime("%Y-%m-%d")
    assert get_pks(start_date=old_day, end_date=old_day) == [old.pk]


@pytest.mark.django_db
def test_user_translations_change_date(member, user_b, user_translations_url):
    today = now()
    old = today - timedelta(days=40)
    created = TranslationFactory(user=user_b, date=today - timedelta(days=2))
    approved = TranslationFactory(
        user=user_b, date=old, approved=True, approved_date=today
    )
    rejected = TranslationFactory(
        user=user_b,
        date=old,
        rejected=True,
        rejected_date=today - timedelta(days=1),
    )
    # Reviewed outside the date range
    TranslationFactory(user=user_b, date=old, approved=True, approved_date=old)

    response = member.client.get(user_translations_url, HTTP_ACCEPT="application/json")

    # Sorted by most recent change
    assert [t["translation_pk"] for t in response.data["results"]] == [
        approved.pk,
        rejected.pk,
        created.pk,
    ]


@pytest.mark.django_db
def test_user_translations_unreviewed_change_date(
    member, user_b, user_translations_url
):
    today = now()
    old = today - timedelta(days=400)
    unrejected = TranslationFactory(
        user=user_b,
        date=old,
        rejected_date=old,
        unrejected_date=today - timedelta(days=1),
    )
    unapproved = TranslationFactory(
        user=user_b,
        date=old,
        approved_date=old,
        unapproved_date=today,
    )

    response = member.client.get(user_translations_url, HTTP_ACCEPT="application/json")

    results = response.data["results"]
    assert [t["translation_pk"] for t in results] == [unapproved.pk, unrejected.pk]
    assert results[0]["status"] == "unreviewed"
    assert results[0]["approved_date"] is not None
    assert results[0]["unapproved_date"] is not None
    assert results[1]["status"] == "unreviewed"
    assert results[1]["rejected_date"] is not None
    assert results[1]["unrejected_date"] is not None
    assert [t["restored"] for t in results] == [False, False]


@pytest.mark.django_db
def test_user_translations_include_restored(
    member, user_b, user_c, user_translations_url
):
    today = now()
    old = today - timedelta(days=400)

    def unrejected_by(performer, date, **kwargs):
        kwargs = {"user": user_c, "date": old, **kwargs}
        translation = TranslationFactory(
            unrejected_user=performer, unrejected_date=date, **kwargs
        )
        ActionLog.objects.create(
            action_type=ActionLog.ActionType.TRANSLATION_UNREJECTED,
            performed_by=performer,
            translation=translation,
        )
        return translation

    own = TranslationFactory(user=user_b, date=today - timedelta(days=2))
    own_unrejected = unrejected_by(user_b, today - timedelta(days=5), user=user_b)
    restored = unrejected_by(user_b, today - timedelta(days=1))
    rejected_again = unrejected_by(
        user_b,
        today - timedelta(days=3),
        rejected=True,
        rejected_user=user_c,
        rejected_date=today,
    )
    # Restored outside the date range
    unrejected_by(user_b, old)
    # Restored by another user
    unrejected_by(member.user, today)
    # Restored by the user, then rejected and restored again by another user
    restored_twice = unrejected_by(user_b, today - timedelta(days=4))
    restored_twice.unrejected_user = member.user
    restored_twice.save()
    ActionLog.objects.create(
        action_type=ActionLog.ActionType.TRANSLATION_UNREJECTED,
        performed_by=member.user,
        translation=restored_twice,
    )

    def get_results(**params):
        response = member.client.get(
            user_translations_url, params, HTTP_ACCEPT="application/json"
        )
        assert response.status_code == 200
        return response.data["results"]

    results = get_results()
    assert [t["translation_pk"] for t in results] == [own.pk, own_unrejected.pk]
    assert [t["restored"] for t in results] == [False, False]

    results = get_results(include="restored")
    assert [t["translation_pk"] for t in results] == [
        rejected_again.pk,
        restored.pk,
        own.pk,
        restored_twice.pk,
        own_unrejected.pk,
    ]
    assert [t["restored"] for t in results] == [True, True, False, True, False]
    assert results[0]["status"] == "rejected"


@pytest.mark.django_db
def test_user_translations_invalid_include(member, user_translations_url):
    response = member.client.get(
        user_translations_url, {"include": "other"}, HTTP_ACCEPT="application/json"
    )

    assert response.status_code == 400
    assert "include" in response.data


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params",
    [
        {"start_date": "2026/01/01"},
        {"end_date": "not-a-date"},
        {"start_date": "2026-02-10", "end_date": "2026-02-01"},
        {"start_date": "2026-01-01", "end_date": "2026-02-01"},
        {"end_date": "0001-01-01"},
        {"start_date": "9999-12-31", "end_date": "9999-12-31"},
    ],
)
def test_user_translations_invalid_dates(member, user_translations_url, params):
    response = member.client.get(
        user_translations_url, params, HTTP_ACCEPT="application/json"
    )

    assert response.status_code == 400


@pytest.mark.django_db
def test_user_translations_max_range(member, user_translations_url):
    response = member.client.get(
        user_translations_url,
        {"start_date": "2026-01-01", "end_date": "2026-01-31"},
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 200


@pytest.mark.django_db
def test_user_translations_project_and_locale_filters(
    member, user_b, user_translations_url
):
    project_a = ProjectFactory(slug="project-a")
    project_b = ProjectFactory(slug="project-b")
    locale_a = LocaleFactory(code="aa")
    locale_b = LocaleFactory(code="bb")
    entity_a = EntityFactory(resource=ResourceFactory(project=project_a))
    entity_b = EntityFactory(resource=ResourceFactory(project=project_b))
    t_a_a = TranslationFactory(user=user_b, entity=entity_a, locale=locale_a)
    t_a_b = TranslationFactory(user=user_b, entity=entity_a, locale=locale_b)
    t_b_a = TranslationFactory(user=user_b, entity=entity_b, locale=locale_a)

    def get_pks(**params):
        response = member.client.get(
            user_translations_url, params, HTTP_ACCEPT="application/json"
        )
        assert response.status_code == 200
        return {t["translation_pk"] for t in response.data["results"]}

    assert get_pks(project="project-a") == {t_a_a.pk, t_a_b.pk}
    assert get_pks(locale="aa") == {t_a_a.pk, t_b_a.pk}
    assert get_pks(project="project-a", locale="aa") == {t_a_a.pk}


@pytest.mark.django_db
def test_user_translations_renamed_project_and_locale(
    member, user_b, user_translations_url
):
    project = ProjectFactory(slug="new-slug")
    ProjectSlugHistoryFactory(project=project, old_slug="old-slug")
    locale = LocaleFactory(code="new-code")
    LocaleCodeHistoryFactory(locale=locale, old_code="old-code")
    entity = EntityFactory(resource=ResourceFactory(project=project))
    translation = TranslationFactory(user=user_b, entity=entity, locale=locale)
    TranslationFactory(user=user_b)

    response = member.client.get(
        user_translations_url,
        {"project": "old-slug", "locale": "old-code"},
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 200
    assert [t["translation_pk"] for t in response.data["results"]] == [translation.pk]


@pytest.mark.django_db
def test_user_translations_reused_slug(member, user_b, user_translations_url):
    """A slug in use by a hidden project doesn't match a project formerly using it."""
    renamed = ProjectFactory(slug="new-slug")
    ProjectSlugHistoryFactory(project=renamed, old_slug="reused-slug")
    ProjectFactory(slug="reused-slug", visibility="private")
    entity = EntityFactory(resource=ResourceFactory(project=renamed))
    TranslationFactory(user=user_b, entity=entity)

    response = member.client.get(
        user_translations_url,
        {"project": "reused-slug"},
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_user_translations_renamed_private_project(
    member, user_b, user_translations_url
):
    project = ProjectFactory(slug="new-slug", visibility="private")
    ProjectSlugHistoryFactory(project=project, old_slug="old-slug")

    response = member.client.get(
        user_translations_url, {"project": "old-slug"}, HTTP_ACCEPT="application/json"
    )

    assert response.status_code == 404


@pytest.mark.django_db
@pytest.mark.parametrize(
    "params", [{"project": "unknown-project"}, {"locale": "unknown-locale"}]
)
def test_user_translations_unknown_project_or_locale(
    member, user_translations_url, params
):
    response = member.client.get(
        user_translations_url, params, HTTP_ACCEPT="application/json"
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_user_translations_private_projects(
    member, admin, user_b, user_translations_url
):
    private_project = ProjectFactory(visibility="private")
    entity = EntityFactory(resource=ResourceFactory(project=private_project))
    translation = TranslationFactory(user=user_b, entity=entity)

    response = member.client.get(user_translations_url, HTTP_ACCEPT="application/json")
    assert response.data["count"] == 0

    # Same response as for a project that doesn't exist
    response = member.client.get(
        user_translations_url,
        {"project": private_project.slug},
        HTTP_ACCEPT="application/json",
    )
    assert response.status_code == 404

    client = APIClient()
    client.force_authenticate(user=admin)
    response = client.get(user_translations_url, HTTP_ACCEPT="application/json")
    assert [t["translation_pk"] for t in response.data["results"]] == [translation.pk]


@pytest.mark.django_db
def test_user_translations_num_queries(
    member, user_b, user_c, user_translations_url, django_assert_num_queries
):
    for _ in range(3):
        translation = TranslationFactory(user=user_b)
        TranslationCommentFactory(translation=translation, author=user_c)

    # session, request user, target user, count, translations, comments
    with django_assert_num_queries(6):
        response = member.client.get(
            user_translations_url, HTTP_ACCEPT="application/json"
        )

    assert response.data["count"] == 3


def test_schema_documents_user_translations():
    response = APIClient().get("/api/v2/schema/", HTTP_ACCEPT="application/json")

    operation = response.data["paths"]["/api/v2/users/{username}/translations/"]["get"]
    assert {p["name"] for p in operation["parameters"]} >= {
        "start_date",
        "end_date",
        "project",
        "locale",
        "include",
        "page",
        "page_size",
    }


def test_schema_generation_has_no_warnings():
    reset_generator_stats()
    # Raises SchemaGenerationError if any warning is logged.
    call_command("spectacular", "--fail-on-warn", stdout=StringIO())


def test_schema_documents_method_field_types():
    response = APIClient().get("/api/v2/schema/", HTTP_ACCEPT="application/json")
    schemas = response.data["components"]["schemas"]

    project = schemas["NestedIndividualProject"]["properties"]
    assert project["total_strings"]["type"] == "integer"
    assert project["complete"]["type"] == "boolean"
    assert project["contact"]["type"] == "string"
    assert project["contact"]["nullable"] is True
    assert project["locales"]["type"] == "array"
    assert project["locales"]["items"] == {"type": "string"}
    assert project["localizations"]["items"] == {
        "$ref": "#/components/schemas/ProjectLocalization"
    }
    assert "project" not in schemas["ProjectLocalization"]["properties"]

    locale = schemas["NestedIndividualLocale"]["properties"]
    assert locale["projects"]["items"] == {"type": "string"}
    assert locale["localizations"]["items"] == {
        "$ref": "#/components/schemas/LocaleLocalization"
    }
    assert "locale" not in schemas["LocaleLocalization"]["properties"]

    entity = schemas["EntitySearch"]["properties"]
    assert entity["project"]["allOf"] == [
        {"$ref": "#/components/schemas/CompactProject"}
    ]
    assert entity["project"]["readOnly"] is True
    assert "nullable" not in entity["project"]
    assert entity["translation"]["allOf"] == [
        {"$ref": "#/components/schemas/Translation"}
    ]
    assert entity["translation"]["nullable"] is True
    translation_locale = schemas["Translation"]["properties"]["locale"]
    assert translation_locale["allOf"] == [
        {"$ref": "#/components/schemas/CompactLocale"}
    ]
    assert "nullable" not in translation_locale


@pytest.mark.django_db
def test_entity_search_translation_is_null_without_active_translation(rf):
    entity = EntityFactory.create()
    entity.active_translations = []
    request = Request(rf.get("/api/v2/search/translations/"))

    data = EntitySearchSerializer(entity, context={"request": request}).data

    assert data["translation"] is None
    assert data["project"] == {
        "slug": entity.resource.project.slug,
        "name": entity.resource.project.name,
    }


@pytest.mark.django_db
def test_dynamic_fields(django_assert_num_queries):
    expected_results = [
        {
            "code": loc.code,
            "name": loc.name,
        }
        for loc in (
            Locale.objects.filter(
                translatedresources__resource__project__disabled=False,
                translatedresources__resource__project__system_project=False,
                translatedresources__resource__project__visibility="public",
            ).order_by("code")
        )
    ][:100]

    with django_assert_num_queries(2):
        response = APIClient().get("/api/v2/locales/?fields=code,name")

    results = sorted(response.data["results"], key=lambda loc: loc["code"])

    assert response.status_code == 200
    assert response.data["count"] == 108
    assert results == expected_results


@pytest.mark.django_db
def test_dynamic_page_sizes(django_assert_num_queries):
    for page in range(1, 3):
        with django_assert_num_queries(3):
            response = APIClient().get(f"/api/v2/locales/?page_size=33&page={page}")

        assert response.status_code == 200
        assert len(response.data["results"]) == 33

    with django_assert_num_queries(3):
        response = APIClient().get("/api/v2/locales/?page_size=33&page=4")

    assert response.data["count"] == 108
    assert response.status_code == 200
    assert len(response.data["results"]) == 9


@pytest.mark.django_db
def test_locale(django_assert_num_queries):
    locale_a = LocaleFactory(
        code="kg",
        name="Klingon",
    )
    project_terminology = Project.objects.get(slug="terminology")

    resource = ResourceFactory.create(
        project=project_terminology,
        path=f"resource_{project_terminology.slug}_1.po",
        format="gettext",
    )

    # append extra TranslatedResource to simulate multiple Translated Resources per project
    translated_resource = TranslatedResourceFactory.create(
        locale=locale_a, resource=resource
    )

    translated_resource.total_strings = 25
    translated_resource.approved_strings = 10
    translated_resource.pretranslated_strings = 5
    translated_resource.strings_with_errors = 3
    translated_resource.strings_with_warnings = 2
    translated_resource.missing_strings = 5
    translated_resource.unreviewed_strings = 5
    translated_resource.save()

    with django_assert_num_queries(4):
        response = APIClient().get(
            f"/api/v2/locales/{locale_a.code}/", HTTP_ACCEPT="application/json"
        )

    assert response.status_code == 200

    localizations = response.data.pop("localizations", None)

    assert response.data == {
        "code": "kg",
        "name": "Klingon",
        "direction": "ltr",
        "population": 0,
        "cldr_plurals": "",
        "plural_rule": "",
        "script": "Latn",
        "script_name": "Latin",
        "google_translate_code": "",
        "ms_terminology_code": "",
        "ms_translator_code": "",
        "team_description": "",
        "total_strings": 25,
        "approved_strings": 10,
        "pretranslated_strings": 5,
        "strings_with_warnings": 2,
        "strings_with_errors": 3,
        "missing_strings": 5,
        "unreviewed_strings": 5,
        "completed_strings": 12,
        "complete": False,
        "projects": ["terminology"],
    }

    assert {
        "project": {
            "slug": "terminology",
            "name": "Terminology",
        },
        "total_strings": 25,
        "approved_strings": 10,
        "pretranslated_strings": 5,
        "strings_with_warnings": 2,
        "strings_with_errors": 3,
        "missing_strings": 5,
        "unreviewed_strings": 5,
        "completed_strings": 12,
        "complete": False,
    } in localizations


@pytest.mark.django_db
def test_locale_renamed_code_redirects():
    """Requesting a locale by its old code redirects to the new code."""
    locale = Locale.objects.get(code="af")
    locale.code = "af-renamed"
    locale.save()

    response = APIClient().get(
        "/api/v2/locales/af/?fields=code", HTTP_ACCEPT="application/json"
    )

    assert response.status_code == 302
    assert response["Location"] == "/api/v2/locales/af-renamed/?fields=code"


@pytest.mark.django_db
def test_locales(django_assert_num_queries):
    project_a = ProjectFactory(
        slug="project_a",
        name="Project A",
    )
    project_b = ProjectFactory(
        slug="project_b",
        name="Project B",
    )

    locales = LocaleFactory.create_batch(3)

    resources = [
        ResourceFactory.create(
            project=project_a, path=f"resource_{project_a.slug}.po", format="gettext"
        ),
        ResourceFactory.create(
            project=project_b, path=f"resource_{project_b.slug}.po", format="gettext"
        ),
    ]

    translated_resources = [
        TranslatedResourceFactory.create(locale=locale, resource=resources[0])
        for locale in locales
    ] + [
        TranslatedResourceFactory.create(locale=locale, resource=resources[1])
        for locale in locales
    ]

    for translated_resource in translated_resources:
        translated_resource.total_strings = 25
        translated_resource.approved_strings = 10
        translated_resource.pretranslated_strings = 5
        translated_resource.strings_with_errors = 3
        translated_resource.strings_with_warnings = 2
        translated_resource.missing_strings = 5
        translated_resource.unreviewed_strings = 5
        translated_resource.save()

    expected_results = [
        {
            "code": loc.code,
            "name": loc.name,
            "direction": loc.direction,
            "population": loc.population,
            "cldr_plurals": loc.cldr_plurals,
            "plural_rule": loc.plural_rule,
            "script": loc.script,
            "script_name": loc.get_script_display(),
            "google_translate_code": loc.google_translate_code,
            "ms_terminology_code": loc.ms_terminology_code,
            "ms_translator_code": loc.ms_translator_code,
            "team_description": loc.team_description,
            "total_strings": loc.total_strings,
            "approved_strings": loc.approved_strings,
            "pretranslated_strings": loc.pretranslated_strings,
            "strings_with_warnings": loc.strings_with_warnings,
            "strings_with_errors": loc.strings_with_errors,
            "missing_strings": loc.missing_strings,
            "unreviewed_strings": loc.unreviewed_strings,
            "completed_strings": loc.completed_strings,
            "complete": loc.complete,
        }
        for loc in sorted(
            Locale.objects.prefetch_related(
                Prefetch(
                    "project_locale",
                    queryset=ProjectLocale.objects.visible().select_related("project"),
                    to_attr="fetched_project_locales",
                )
            )
            .distinct()
            .filter(
                translatedresources__resource__project__disabled=False,
                translatedresources__resource__project__system_project=False,
                translatedresources__resource__project__visibility="public",
            ),
            key=lambda loc: loc.pk,
        )
    ]

    with django_assert_num_queries(3):
        response = APIClient().get("/api/v2/locales/")

    assert response.status_code == 200

    for locale in response.data["results"]:
        locale.pop("projects", None)

    results = sorted(response.data["results"], key=lambda loc: loc["code"])

    # Split the expected results to match pagination limit of 100
    expected_results = sorted(expected_results, key=lambda loc: loc["code"])[:100]

    assert response.data["count"] == 111

    assert results == expected_results


@pytest.mark.django_db
def test_project(django_assert_num_queries):
    locale_af = Locale.objects.get(code="af")
    locale_a = LocaleFactory(
        code="kg",
        name="Klingon",
    )
    project = Project.objects.get(slug="terminology")
    # append extra Resource to simulate multiple resource per project
    resources = [
        ResourceFactory.create(
            project=project, path=f"resource_{project.slug}_1.po", format="gettext"
        ),
        ResourceFactory.create(
            project=project, path=f"resource_{project.slug}_2.po", format="gettext"
        ),
    ]

    # append extra TranslatedResource to simulate multiple Translated Resources per project
    translated_resources = [
        TranslatedResourceFactory.create(locale=locale_af, resource=resources[0]),
        TranslatedResourceFactory.create(locale=locale_a, resource=resources[1]),
    ]

    for translated_resource in translated_resources:
        translated_resource.total_strings = 25
        translated_resource.approved_strings = 10
        translated_resource.pretranslated_strings = 5
        translated_resource.strings_with_errors = 3
        translated_resource.strings_with_warnings = 2
        translated_resource.missing_strings = 5
        translated_resource.unreviewed_strings = 5
        translated_resource.save()

    with django_assert_num_queries(6):
        response = APIClient().get(
            f"/api/v2/projects/{project.slug}/", HTTP_ACCEPT="application/json"
        )

    assert response.status_code == 200

    localizations = response.data.pop("localizations", None)
    assert response.data == {
        "slug": "terminology",
        "name": "Terminology",
        "priority": 1,
        "deadline": None,
        "visibility": "public",
        "contact": None,
        "info": "A project used to localize terminology.",
        "system_project": False,
        "disabled": False,
        "sync_disabled": True,
        "pretranslation_enabled": False,
        "is_db_project": True,
        "total_strings": 50,
        "approved_strings": 20,
        "pretranslated_strings": 10,
        "strings_with_warnings": 4,
        "strings_with_errors": 6,
        "missing_strings": 10,
        "unreviewed_strings": 10,
        "completed_strings": 24,
        "complete": False,
        "tags": [],
        "locales": [
            "fur",
            "af",
            "pt",
            "an",
            "uz",
            "cy",
            "ca",
            "ms",
            "zu",
            "km",
            "da",
            "ko",
            "lv",
            "es-ES",
            "ast",
            "son",
            "fa",
            "kk",
            "eo",
            "nn-NO",
            "ar",
            "ne-NP",
            "ff",
            "ja",
            "ta",
            "nb-NO",
            "ro",
            "kn",
            "mn",
            "sr",
            "mai",
            "es-CL",
            "eu",
            "gd",
            "vi",
            "is",
            "hy-AM",
            "fy-NL",
            "sl",
            "si",
            "el",
            "es-MX",
            "es-AR",
            "sw",
            "uk",
            "gl",
            "nso",
            "fi",
            "it",
            "lt",
            "hsb",
            "bs",
            "ta-LK",
            "mr",
            "wo",
            "xh",
            "cs",
            "lij",
            "bn-IN",
            "ml",
            "ak",
            "bg",
            "mk",
            "pl",
            "te",
            "or",
            "hu",
            "ur",
            "be",
            "he",
            "th",
            "es",
            "ru",
            "ht",
            "gu-IN",
            "ilo",
            "hi-IN",
            "csb",
            "fr",
            "as",
            "az",
            "tr",
            "de",
            "br",
            "pa-IN",
            "ga",
            "bn-BD",
            "en-GB",
            "sk",
            "oc",
            "tl",
            "pt-PT",
            "nl",
            "ku",
            "dsb",
            "rm",
            "zh-CN",
            "pt-BR",
            "sv-SE",
            "et",
            "hr",
            "ga-IE",
            "id",
            "sq",
            "my",
            "en-ZA",
            "ka",
            "zh-TW",
            "kg",
        ],
    }

    assert {
        "locale": {
            "code": "kg",
            "name": "Klingon",
        },
        "total_strings": 25,
        "approved_strings": 10,
        "pretranslated_strings": 5,
        "strings_with_warnings": 2,
        "strings_with_errors": 3,
        "missing_strings": 5,
        "unreviewed_strings": 5,
        "completed_strings": 12,
        "complete": False,
    } in localizations

    assert {
        "locale": {
            "code": "af",
            "name": "Afrikaans",
        },
        "total_strings": 25,
        "approved_strings": 10,
        "pretranslated_strings": 5,
        "strings_with_warnings": 2,
        "strings_with_errors": 3,
        "missing_strings": 5,
        "unreviewed_strings": 5,
        "completed_strings": 12,
        "complete": False,
    } in localizations


@pytest.mark.django_db
def test_project_locale_renamed_redirects():
    """Requesting a project locale by an old code and old slug redirects to the new URL."""
    locale = Locale.objects.get(code="af")
    locale.code = "af-renamed"
    locale.save()
    project = Project.objects.get(slug="terminology")
    project.slug = "terminology-renamed"
    project.save()

    response = APIClient().get(
        "/api/v2/af/terminology/", HTTP_ACCEPT="application/json"
    )

    assert response.status_code == 302
    assert response["Location"] == "/api/v2/af-renamed/terminology-renamed/"


@pytest.mark.django_db
def test_project_locale_private_project(client_superuser):
    project = ProjectFactory(slug="private-project", visibility="private")
    locale = LocaleFactory(code="new-code")
    LocaleCodeHistoryFactory(locale=locale, old_code="old-code")
    ProjectLocale.objects.create(project=project, locale=locale)
    TranslatedResourceFactory(resource=ResourceFactory(project=project), locale=locale)

    for code in ("new-code", "old-code"):
        response = APIClient().get(
            f"/api/v2/{code}/private-project/", HTTP_ACCEPT="application/json"
        )
        assert response.status_code == 404
        assert "Location" not in response

    response = client_superuser.get(
        "/api/v2/new-code/private-project/", HTTP_ACCEPT="application/json"
    )
    assert response.status_code == 200


@pytest.mark.django_db
def test_system_project(django_assert_num_queries):
    project = Project.objects.get(slug="tutorial")

    with django_assert_num_queries(6):
        response = APIClient().get(
            f"/api/v2/projects/{project.slug}/", HTTP_ACCEPT="application/json"
        )

    assert response.status_code == 200

    assert response.data["slug"] == "tutorial"
    assert response.data["name"] == "Tutorial"


@pytest.mark.django_db
def test_disabled_project(django_assert_num_queries):
    project = ProjectFactory.create(slug="disabled-1", disabled=True)
    # 1 project lookup + 1 ProjectSlugHistory fallback lookup on the 404 path
    with django_assert_num_queries(2):
        response = APIClient().get(
            f"/api/v2/projects/{project.slug}/", HTTP_ACCEPT="application/json"
        )

    assert response.status_code == 404


@pytest.mark.django_db
def test_projects(django_assert_num_queries):
    locale_a = LocaleFactory(
        code="kg",
        name="Klingon",
    )
    locale_b = LocaleFactory(code="hut", name="Huttese")

    projects = ProjectFactory.create_batch(3, disabled=True)
    ProjectFactory.create_batch(3, system_project=True)

    project_1 = projects[0]
    project_2 = projects[1]

    # append extra Resource to simulate multiple resource per project
    resources = [
        ResourceFactory.create(
            project=project, path=f"resource_{project.slug}.po", format="gettext"
        )
        for project in Project.objects.all()
    ] + [
        ResourceFactory.create(
            project=project_1, path="resource_a_2.po", format="gettext"
        )
    ]

    # append extra TranslatedResource to simulate multiple Translated Resources per project
    translated_resources = [
        TranslatedResourceFactory.create(locale=locale_a, resource=resource)
        for resource in resources
    ] + [
        TranslatedResourceFactory.create(
            locale=locale_b, resource=Resource.objects.filter(project=project_2).first()
        )
    ]

    for translated_resource in translated_resources:
        translated_resource.total_strings = 25
        translated_resource.approved_strings = 10
        translated_resource.pretranslated_strings = 5
        translated_resource.strings_with_errors = 3
        translated_resource.strings_with_warnings = 2
        translated_resource.missing_strings = 5
        translated_resource.unreviewed_strings = 5
        translated_resource.save()

    expected_results = [
        {
            "slug": p.slug,
            "name": p.name,
            "priority": p.priority,
            "deadline": p.deadline,
            "visibility": p.visibility,
            "contact": p.contact,
            "info": p.info,
            "system_project": p.system_project,
            "disabled": p.disabled,
            "sync_disabled": p.sync_disabled,
            "pretranslation_enabled": p.pretranslation_enabled,
            "is_db_project": p.is_db_project,
            "total_strings": p.total_strings,
            "approved_strings": p.approved_strings,
            "pretranslated_strings": p.pretranslated_strings,
            "strings_with_warnings": p.strings_with_warnings,
            "strings_with_errors": p.strings_with_errors,
            "missing_strings": p.missing_strings,
            "unreviewed_strings": p.unreviewed_strings,
            "completed_strings": p.completed_strings,
            "complete": p.complete,
        }
        for p in sorted(Project.objects.all(), key=lambda p: p.pk)
    ]

    with django_assert_num_queries(5):
        response = APIClient().get(
            "/api/v2/projects/?include_system=True&include_disabled=True"
        )

    assert response.status_code == 200

    for project in response.data["results"]:
        project.pop("locales", None)
        project.pop("tags", None)

    results = sorted(response.data["results"], key=lambda p: p["slug"])
    expected_results = sorted(expected_results, key=lambda p: p["slug"])

    # includes Terminology, Tutorial project
    assert response.data["count"] == 8
    assert response.data["count"] == 8
    assert results == expected_results


@pytest.mark.django_db
def test_system_projects(
    django_assert_num_queries,
):
    ProjectFactory.create_batch(3, disabled=True)
    ProjectFactory.create_batch(3, system_project=True)
    with django_assert_num_queries(5):
        response = APIClient().get("/api/v2/projects/?include_system=True")

    assert response.status_code == 200

    expected_results = [
        {
            "slug": p.slug,
            "name": p.name,
            "priority": p.priority,
            "deadline": p.deadline,
            "visibility": p.visibility,
            "contact": p.contact,
            "info": p.info,
            "system_project": p.system_project,
            "disabled": p.disabled,
            "sync_disabled": p.sync_disabled,
            "pretranslation_enabled": p.pretranslation_enabled,
            "is_db_project": p.is_db_project,
            "total_strings": p.total_strings,
            "approved_strings": p.approved_strings,
            "pretranslated_strings": p.pretranslated_strings,
            "strings_with_warnings": p.strings_with_warnings,
            "strings_with_errors": p.strings_with_errors,
            "missing_strings": p.missing_strings,
            "unreviewed_strings": p.unreviewed_strings,
            "completed_strings": p.completed_strings,
            "complete": p.complete,
        }
        for p in sorted(
            Project.objects.filter(system_project=True)
            | Project.objects.filter(disabled=False, system_project=False),
            key=lambda p: p.pk,
        )
    ]

    for project in response.data["results"]:
        project.pop("locales", None)
        project.pop("tags", None)

    results = sorted(response.data["results"], key=lambda p: p["slug"])
    expected_results = sorted(expected_results, key=lambda p: p["slug"])

    # includes Terminology, Tutorial and 3 system projects
    assert response.data["count"] == 5
    assert results == expected_results


@pytest.mark.django_db
def test_disabled_projects(
    django_assert_num_queries,
):
    ProjectFactory.create_batch(3, disabled=True)
    ProjectFactory.create_batch(3, system_project=True)
    with django_assert_num_queries(5):
        response = APIClient().get("/api/v2/projects/?include_disabled=True")

        assert response.status_code == 200

    expected_results = [
        {
            "slug": p.slug,
            "name": p.name,
            "priority": p.priority,
            "deadline": p.deadline,
            "visibility": p.visibility,
            "contact": p.contact,
            "info": p.info,
            "system_project": p.system_project,
            "disabled": p.disabled,
            "sync_disabled": p.sync_disabled,
            "pretranslation_enabled": p.pretranslation_enabled,
            "is_db_project": p.is_db_project,
            "total_strings": p.total_strings,
            "approved_strings": p.approved_strings,
            "pretranslated_strings": p.pretranslated_strings,
            "strings_with_warnings": p.strings_with_warnings,
            "strings_with_errors": p.strings_with_errors,
            "missing_strings": p.missing_strings,
            "unreviewed_strings": p.unreviewed_strings,
            "completed_strings": p.completed_strings,
            "complete": p.complete,
        }
        for p in sorted(
            Project.objects.filter(disabled=True)
            | Project.objects.filter(disabled=False, system_project=False),
            key=lambda p: p.pk,
        )
    ]

    for project in response.data["results"]:
        project.pop("locales", None)
        project.pop("tags", None)

    results = sorted(response.data["results"], key=lambda p: p["slug"])
    expected_results = sorted(expected_results, key=lambda p: p["slug"])

    # includes Terminology and 3 other disabled projects
    assert response.data["count"] == 4
    assert results == expected_results


@pytest.mark.django_db
def test_project_visibility(django_assert_num_queries, client_superuser):
    ProjectFactory.create_batch(3, disabled=True, visibility="public")
    ProjectFactory.create_batch(3, disabled=True, visibility="private")
    ProjectFactory.create_batch(3, system_project=True, visibility="public")
    ProjectFactory.create_batch(3, system_project=True, visibility="private")

    url = "/api/v2/projects/?fields=slug,visibility&include_disabled=true&include_system=true"

    # public API usage
    with django_assert_num_queries(2):
        response = APIClient().get(url)

        assert response.status_code == 200

    # 8 projects includes Tutorial & Terminology
    assert response.data["count"] == 8
    for res in response.data["results"]:
        assert res["visibility"] == "public"

    # admin API usage
    with django_assert_num_queries(4):
        response = client_superuser.get(url)

        assert response.status_code == 200

    # 14 projects includes Tutorial & Terminology
    assert response.data["count"] == 14


@pytest.mark.django_db
def test_entity(django_assert_num_queries):
    project_a = ProjectFactory(
        slug="project_a",
        name="Project A",
    )

    resource = ResourceFactory.create(
        project=project_a, path=f"resource_{project_a.slug}.po", format="gettext"
    )

    entity = EntityFactory.create(string="Test String", resource=resource)

    with django_assert_num_queries(4):
        response = APIClient().get(
            f"/api/v2/entities/{entity.pk}/", HTTP_ACCEPT="application/json"
        )
    assert response.status_code == 200

    assert response.data == {
        "id": entity.pk,
        "key": [],
        "string": "Test String",
        "project": {"name": "Project A", "slug": "project_a"},
        "resource": {"path": "resource_project_a.po", "format": "gettext"},
    }


@pytest.mark.django_db
def test_entity_with_translations(django_assert_num_queries):
    project_a = ProjectFactory(
        slug="project_a",
        name="Project A",
    )

    locales = [
        LocaleFactory(
            code="kg",
            name="Klingon",
        ),
        LocaleFactory(code="hut", name="Huttese"),
        LocaleFactory(code="gs", name="Geonosian"),
    ]

    resource = ResourceFactory.create(
        project=project_a, path=f"resource_{project_a.slug}.po", format="gettext"
    )

    entity = EntityFactory.create(string="Test String", resource=resource)

    for locale in locales:
        (
            TranslationFactory.create(
                entity=entity,
                locale=locale,
                string=f"approved_translation_{locale.name}",
                approved=True,
            ),
        )
        TranslationFactory.create(
            entity=entity,
            locale=locale,
            string=f"suggested_translation_{locale.name}",
        )

    with django_assert_num_queries(4):
        response = APIClient().get(
            f"/api/v2/entities/{entity.pk}/?include_translations=True",
            HTTP_ACCEPT="application/json",
        )
    assert response.status_code == 200

    assert response.data == {
        "id": entity.pk,
        "string": "Test String",
        "key": [],
        "project": {"slug": "project_a", "name": "Project A"},
        "resource": {"path": "resource_project_a.po", "format": "gettext"},
        "translations": [
            {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "approved_translation_Geonosian",
            },
            {
                "locale": {"code": "hut", "name": "Huttese"},
                "string": "approved_translation_Huttese",
            },
            {
                "locale": {"code": "kg", "name": "Klingon"},
                "string": "approved_translation_Klingon",
            },
        ],
    }


@pytest.mark.django_db
def test_entity_alternate(django_assert_num_queries):
    project_a = ProjectFactory(
        slug="project_a",
        name="Project A",
    )

    project_b = ProjectFactory(
        slug="project_b",
        name="Project B",
    )

    resource_a = ResourceFactory.create(
        project=project_a, path=f"resource_{project_a.slug}.po", format="gettext"
    )

    resource_b = ResourceFactory.create(
        project=project_b, path=f"resource_{project_b.slug}.po", format="gettext"
    )

    entities = [
        EntityFactory.create(
            string="Test String A",
            resource=resource_a,
            key=["entityKey1", "entityKey2"],
        ),
        EntityFactory.create(
            string="Test String B", resource=resource_a, key=["entityKey3"]
        ),
        EntityFactory.create(
            string="Test String C", resource=resource_b, key=["entityKey4"]
        ),
    ]

    with django_assert_num_queries(4):
        response = APIClient().get(
            f"/api/v2/entities/{project_a.slug}/{resource_a.path}/{entities[0].key[0]}/",
            HTTP_ACCEPT="application/json",
        )
    assert response.status_code == 200

    assert response.data == {
        "id": entities[0].pk,
        "key": ["entityKey1", "entityKey2"],
        "string": "Test String A",
        "project": {"name": "Project A", "slug": "project_a"},
        "resource": {"path": "resource_project_a.po", "format": "gettext"},
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "obsolete_flags", [(True, False), (False, True), (True, False, True)]
)
def test_entity_alternate_prefers_current_entity(obsolete_flags):
    resource = ResourceFactory(project=ProjectFactory(slug="project"), path="a.xliff")
    entities = [
        EntityFactory(resource=resource, key=[f"file-{i}", "ID"], obsolete=obsolete)
        for i, obsolete in enumerate(obsolete_flags)
    ]

    response = APIClient().get("/api/v2/entities/project/a.xliff/ID/")

    assert response.status_code == 200
    assert response.data["id"] == entities[obsolete_flags.index(False)].pk


@pytest.mark.django_db
def test_entity_alternate_single_obsolete_entity():
    resource = ResourceFactory(project=ProjectFactory(slug="project"), path="a.xliff")
    entity = EntityFactory(resource=resource, key=["file", "ID"], obsolete=True)

    response = APIClient().get("/api/v2/entities/project/a.xliff/ID/")

    assert response.status_code == 200
    assert response.data["id"] == entity.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    "obsolete_flags",
    [(False, False), (True, True), (True, False, False), (True, True, True)],
)
def test_entity_alternate_ambiguous_key(obsolete_flags):
    resource = ResourceFactory(project=ProjectFactory(slug="project"), path="a.xliff")
    for i, obsolete in enumerate(obsolete_flags):
        EntityFactory(resource=resource, key=[f"file-{i}", "ID"], obsolete=obsolete)

    response = APIClient().get("/api/v2/entities/project/a.xliff/ID/")

    assert response.status_code == 400
    assert "entity" in response.json()


@pytest.mark.django_db
def test_entity_alternate_renamed_slug_redirects():
    project = ProjectFactory(slug="new-slug")
    ProjectSlugHistoryFactory(project=project, old_slug="old-slug")
    resource = ResourceFactory(project=project, path="dir/resource.po")
    EntityFactory(resource=resource, key=["entityKey"])

    response = APIClient().get(
        "/api/v2/entities/old-slug/dir/resource.po/entityKey/?fields=id",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 302
    assert (
        response["Location"]
        == "/api/v2/entities/new-slug/dir/resource.po/entityKey/?fields=id"
    )


@pytest.mark.django_db
def test_entity_alternate_renamed_slug_missing_entity_not_redirected():
    project = ProjectFactory(slug="new-slug")
    ProjectSlugHistoryFactory(project=project, old_slug="old-slug")
    resource = ResourceFactory(project=project, path="resource.po")
    EntityFactory(resource=resource, key=["entityKey"])

    response = APIClient().get(
        "/api/v2/entities/old-slug/resource.po/missingKey/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 404
    assert "Location" not in response


@pytest.mark.django_db
def test_entity_alternate_reused_slug_not_redirected():
    """A slug in use by a project takes precedence over the slug history."""
    renamed = ProjectFactory(slug="new-slug")
    ProjectSlugHistoryFactory(project=renamed, old_slug="reused-slug")
    ProjectFactory(slug="reused-slug")

    response = APIClient().get(
        "/api/v2/entities/reused-slug/resource.po/entityKey/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_entity_alternate_renamed_private_project_not_redirected():
    project = ProjectFactory(slug="new-slug", visibility="private")
    ProjectSlugHistoryFactory(project=project, old_slug="old-slug")
    resource = ResourceFactory(project=project, path="resource.po")
    EntityFactory(resource=resource, key=["entityKey"])

    response = APIClient().get(
        "/api/v2/entities/old-slug/resource.po/entityKey/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 404
    assert "Location" not in response


@pytest.mark.django_db
def test_entities(django_assert_num_queries):
    project_a = ProjectFactory(
        slug="project_a",
        name="Project A",
    )

    resource_a = ResourceFactory.create(
        project=project_a, path=f"resource_{project_a.slug}.po", format="gettext"
    )

    entities = [
        EntityFactory.create(string="Test String A", resource=resource_a),
        EntityFactory.create(string="Test String B", resource=resource_a),
        EntityFactory.create(string="Test String C", resource=resource_a),
    ]

    with django_assert_num_queries(4):
        response = APIClient().get("/api/v2/entities/", HTTP_ACCEPT="application/json")
    assert response.status_code == 200

    expected_data = [
        {
            "id": entity.pk,
            "string": entity.string,
            "key": entity.key,
            "project": {"slug": "project_a", "name": "Project A"},
            "resource": {"path": "resource_project_a.po", "format": "gettext"},
        }
        for entity in entities
    ]

    for entity in expected_data:
        assert entity in response.data["results"]


@pytest.mark.django_db
def test_project_locale(django_assert_num_queries):
    locale_af = Locale.objects.get(code="af")
    locale_a = LocaleFactory(
        code="kg",
        name="Klingon",
    )
    project = Project.objects.get(slug="terminology")
    # append extra Resource to simulate multiple resource per project
    resources = [
        ResourceFactory.create(
            project=project, path=f"resource_{project.slug}_1.po", format="gettext"
        ),
        ResourceFactory.create(
            project=project, path=f"resource_{project.slug}_2.po", format="gettext"
        ),
    ]

    # append extra TranslatedResource to simulate multiple Translated Resources per project
    translated_resources = [
        TranslatedResourceFactory.create(locale=locale_af, resource=resources[0]),
        TranslatedResourceFactory.create(locale=locale_a, resource=resources[1]),
    ]

    for translated_resource in translated_resources:
        translated_resource.total_strings = 25
        translated_resource.approved_strings = 10
        translated_resource.pretranslated_strings = 5
        translated_resource.strings_with_errors = 3
        translated_resource.strings_with_warnings = 2
        translated_resource.missing_strings = 5
        translated_resource.unreviewed_strings = 5
        translated_resource.save()

    with django_assert_num_queries(7):
        response = APIClient().get(
            "/api/v2/af/terminology/", HTTP_ACCEPT="application/json"
        )
    assert response.status_code == 200

    assert response.data == {
        "locale": {
            "code": "af",
            "name": "Afrikaans",
            "direction": "ltr",
            "population": 8643000,
            "cldr_plurals": "1,5",
            "plural_rule": "(n != 1)",
            "script": "Latn",
            "script_name": "Latin",
            "google_translate_code": "af",
            "ms_terminology_code": "af-za",
            "ms_translator_code": "af",
            "team_description": "",
            "total_strings": 25,
            "approved_strings": 10,
            "pretranslated_strings": 5,
            "strings_with_warnings": 2,
            "strings_with_errors": 3,
            "missing_strings": 5,
            "unreviewed_strings": 5,
            "completed_strings": 12,
            "complete": False,
        },
        "total_strings": 25,
        "approved_strings": 10,
        "pretranslated_strings": 5,
        "strings_with_warnings": 2,
        "strings_with_errors": 3,
        "missing_strings": 5,
        "unreviewed_strings": 5,
        "completed_strings": 12,
        "complete": False,
        "project": {
            "slug": "terminology",
            "name": "Terminology",
            "priority": 1,
            "deadline": None,
            "visibility": "public",
            "contact": None,
            "info": "A project used to localize terminology.",
            "system_project": False,
            "disabled": False,
            "sync_disabled": True,
            "pretranslation_enabled": False,
            "is_db_project": True,
            "total_strings": 50,
            "approved_strings": 20,
            "pretranslated_strings": 10,
            "strings_with_warnings": 4,
            "strings_with_errors": 6,
            "missing_strings": 10,
            "unreviewed_strings": 10,
            "completed_strings": 24,
            "complete": False,
        },
    }


@pytest.mark.django_db
def test_project_renamed_slug_redirects():
    """Requesting a project by its old slug redirects to the new slug."""
    project = Project.objects.get(slug="terminology")
    project.slug = "terminology-renamed"
    project.save()

    response = APIClient().get(
        "/api/v2/projects/terminology/", HTTP_ACCEPT="application/json"
    )

    assert response.status_code == 302
    assert response["Location"] == "/api/v2/projects/terminology-renamed/"


@pytest.mark.django_db
def test_entity_search_renamed_project_and_locale():
    project = ProjectFactory(slug="new-slug")
    ProjectSlugHistoryFactory(project=project, old_slug="old-slug")
    locale = LocaleFactory(code="new-code")
    LocaleCodeHistoryFactory(locale=locale, old_code="old-code")
    ProjectLocale.objects.create(project=project, locale=locale)
    resource = ResourceFactory(project=project)
    entity = EntityFactory(resource=resource, string="squibble")
    TranslationFactory(entity=entity, locale=locale, string="squib", approved=True)

    response = APIClient().get(
        "/api/v2/search/translations/",
        {"text": "squib", "locale": "old-code", "project": "old-slug"},
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 200
    assert [e["id"] for e in response.data["results"]] == [entity.pk]


@pytest.mark.django_db
@pytest.mark.parametrize("slug", ["new-slug", "old-slug"])
def test_entity_search_private_project(slug):
    project = ProjectFactory(slug="new-slug", visibility="private")
    ProjectSlugHistoryFactory(project=project, old_slug="old-slug")
    locale = LocaleFactory(code="kg")
    ProjectLocale.objects.create(project=project, locale=locale)
    resource = ResourceFactory(project=project)
    entity = EntityFactory(resource=resource, string="squibble")
    TranslationFactory(entity=entity, locale=locale, string="squib", approved=True)

    response = APIClient().get(
        "/api/v2/search/translations/",
        {"text": "squib", "locale": "kg", "project": slug},
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_terminology_search(django_assert_num_queries):
    locale_a = LocaleFactory(
        code="kg",
        name="Klingon",
    )
    locale_b = LocaleFactory(
        code="gs",
        name="Geonosian",
    )
    term1 = Term.objects.create(
        text="open",
        part_of_speech="verb",
        definition="Allow access",
        usage="Open the door.",
    )
    term2 = Term.objects.create(
        text="close",
        part_of_speech="verb",
        definition="Shut or block access",
        usage="Close the door.",
    )
    term3 = Term.objects.create(
        text="opened",
        part_of_speech="verb",
        definition="Allow access (past tense)",
        usage="Opened the door.",
    )
    term4 = Term.objects.create(
        text="click",
        part_of_speech="verb",
        definition="press",
        usage="Click the button.",
    )

    TermTranslation.objects.create(term=term1, locale=locale_a, text="odpreti")
    TermTranslation.objects.create(term=term2, locale=locale_a, text="zapreti")
    TermTranslation.objects.create(term=term3, locale=locale_a, text="odprto")
    TermTranslation.objects.create(term=term4, locale=locale_b, text="klikni")

    with django_assert_num_queries(3):
        response = APIClient().get("/api/v2/search/terminology/?text=open&locale=kg")

    assert response.status_code == 200

    assert response.data == {
        "count": 2,
        "next": None,
        "previous": None,
        "results": [
            {
                "definition": "Allow access",
                "part_of_speech": "verb",
                "text": "open",
                "translation_text": "odpreti",
                "usage": "Open the door.",
                "notes": "",
            },
            {
                "definition": "Allow access (past tense)",
                "part_of_speech": "verb",
                "text": "opened",
                "translation_text": "odprto",
                "usage": "Opened the door.",
                "notes": "",
            },
        ],
    }


@pytest.mark.django_db
def test_terminology_search_renamed_locale():
    locale = LocaleFactory(code="new-code")
    LocaleCodeHistoryFactory(locale=locale, old_code="old-code")
    term = Term.objects.create(text="open", part_of_speech="verb", definition="x")
    TermTranslation.objects.create(term=term, locale=locale, text="odpreti")

    response = APIClient().get("/api/v2/search/terminology/?text=open&locale=old-code")

    assert response.status_code == 200
    assert [t["translation_text"] for t in response.data["results"]] == ["odpreti"]


@pytest.mark.django_db
def test_terminology_search_reused_locale_code():
    """A code in use by a locale doesn't match a locale formerly using it."""
    renamed = LocaleFactory(code="new-code")
    LocaleCodeHistoryFactory(locale=renamed, old_code="reused-code")
    LocaleFactory(code="reused-code")
    term = Term.objects.create(text="open", part_of_speech="verb", definition="x")
    TermTranslation.objects.create(term=term, locale=renamed, text="odpreti")

    response = APIClient().get(
        "/api/v2/search/terminology/?text=open&locale=reused-code"
    )

    assert response.status_code == 200
    assert response.data["count"] == 0


@pytest.mark.django_db
def test_tm_search_renamed_locale():
    locale = LocaleFactory(code="new-code")
    LocaleCodeHistoryFactory(locale=locale, old_code="old-code")
    project = ProjectFactory()
    entity = EntityFactory(resource=ResourceFactory(project=project))
    TranslationMemoryEntry.objects.create(
        source="Hello", target="Hola", locale=locale, project=project, entity=entity
    )

    response = APIClient().get("/api/v2/search/tm/?text=Hello&locale=old-code")

    assert response.status_code == 200
    assert [t["target"] for t in response.data["results"]] == ["Hola"]


@pytest.fixture
def terminology_matches_setup():
    locale = LocaleFactory(code="kg", name="Klingon")
    other_locale = LocaleFactory(code="gs", name="Geonosian")

    term_open = Term.objects.create(
        text="open",
        part_of_speech="verb",
        definition="Allow access",
        usage="Open the door.",
    )
    term_tab = Term.objects.create(
        text="tab",
        part_of_speech="noun",
        definition="A page in the browser",
        usage="Open a new tab.",
    )
    term_click = Term.objects.create(
        text="click",
        part_of_speech="verb",
        definition="Press",
        usage="Click the button.",
    )
    Term.objects.create(
        text="Firefox",
        part_of_speech="noun",
        definition="A web browser",
        do_not_translate=True,
    )
    # Terms without a definition, or forbidden, are never matched
    Term.objects.create(text="window", part_of_speech="noun", definition="")
    Term.objects.create(
        text="bookmark",
        part_of_speech="noun",
        definition="A saved page",
        forbidden=True,
    )

    TermTranslation.objects.create(term=term_open, locale=locale, text="odpri")
    TermTranslation.objects.create(term=term_tab, locale=locale, text="zavihek")
    TermTranslation.objects.create(term=term_click, locale=other_locale, text="klikni")

    return SimpleNamespace(locale=locale, other_locale=other_locale)


@pytest.mark.django_db
def test_terminology_matches(terminology_matches_setup, django_assert_num_queries):
    with django_assert_num_queries(3):
        response = APIClient().get(
            "/api/v2/terminology/matches/",
            {"locale": "kg", "text": "Open a new tab in this window."},
        )

    assert response.status_code == 200
    assert response.data == {
        "count": 2,
        "next": None,
        "previous": None,
        "results": [
            {
                "definition": "Allow access",
                "part_of_speech": "verb",
                "text": "open",
                "translation_text": "odpri",
                "usage": "Open the door.",
                "notes": "",
            },
            {
                "definition": "A page in the browser",
                "part_of_speech": "noun",
                "text": "tab",
                "translation_text": "zavihek",
                "usage": "Open a new tab.",
                "notes": "",
            },
        ],
    }


@pytest.mark.django_db
def test_terminology_matches_renamed_locale(terminology_matches_setup):
    LocaleCodeHistoryFactory(
        locale=terminology_matches_setup.locale, old_code="old-code"
    )

    response = APIClient().get(
        "/api/v2/terminology/matches/",
        {"locale": "old-code", "text": "Open a new tab."},
    )

    assert response.status_code == 200
    assert [t["translation_text"] for t in response.data["results"]] == [
        "odpri",
        "zavihek",
    ]


@pytest.mark.django_db
def test_terminology_matches_word_start(terminology_matches_setup):
    """Terms are matched at the start of a word, to also catch inflected forms."""
    response = APIClient().get(
        "/api/v2/terminology/matches/",
        {"locale": "kg", "text": "Reopened the crab."},
    )

    assert response.status_code == 200
    assert response.data["results"] == []

    response = APIClient().get(
        "/api/v2/terminology/matches/",
        {"locale": "kg", "text": "Opened the tabs."},
    )

    assert response.status_code == 200
    assert [t["text"] for t in response.data["results"]] == ["open", "tab"]


@pytest.mark.django_db
def test_terminology_matches_missing_translation(
    terminology_matches_setup,
):
    response = APIClient().get(
        "/api/v2/terminology/matches/",
        {"locale": "kg", "text": "Click here."},
    )

    assert response.status_code == 200
    assert [(t["text"], t["translation_text"]) for t in response.data["results"]] == [
        ("click", None)
    ]


@pytest.mark.django_db
def test_terminology_matches_do_not_translate(terminology_matches_setup):
    """Terms that must not be translated are reported as-is, in every locale."""
    response = APIClient().get(
        "/api/v2/terminology/matches/",
        {"locale": "kg", "text": "Open Firefox."},
    )

    assert response.status_code == 200
    assert [(t["text"], t["translation_text"]) for t in response.data["results"]] == [
        ("Firefox", "Firefox"),
        ("open", "odpri"),
    ]


@pytest.mark.django_db
def test_terminology_matches_fields(terminology_matches_setup):
    response = APIClient().get(
        "/api/v2/terminology/matches/",
        {"locale": "kg", "text": "Open a new tab.", "fields": "text"},
    )

    assert response.status_code == 200
    assert response.data["results"] == [{"text": "open"}, {"text": "tab"}]


@pytest.mark.django_db
def test_terminology_matches_errors(terminology_matches_setup):
    client = APIClient()

    response = client.get("/api/v2/terminology/matches/", {"text": "Open"})
    assert response.status_code == 400
    assert response.data == {"locale": ["This field is required."]}

    response = client.get("/api/v2/terminology/matches/", {"locale": "kg"})
    assert response.status_code == 400
    assert response.data == {"text": ["This field is required."]}

    response = client.get(
        "/api/v2/terminology/matches/", {"locale": "missing", "text": "Open"}
    )
    assert response.status_code == 404

    response = client.get(
        "/api/v2/terminology/matches/",
        {"locale": "kg", "text": "Open a new tab. " * TERMINOLOGY_API_MAX_CHARS},
    )
    assert response.status_code == 400
    assert response.data == {
        "text": [
            f"Text exceeds maximum length of {TERMINOLOGY_API_MAX_CHARS} characters."
        ]
    }

    # Whitespace-only text that is also too long reports the length error
    response = client.get(
        "/api/v2/terminology/matches/",
        {"locale": "kg", "text": " " * (TERMINOLOGY_API_MAX_CHARS + 1)},
    )
    assert response.status_code == 400
    assert response.data == {
        "text": [
            f"Text exceeds maximum length of {TERMINOLOGY_API_MAX_CHARS} characters."
        ]
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "rates",
    [
        {"terminology_burst": "2/minute", "terminology_sustained": "1000/hour"},
        {"terminology_burst": "60/minute", "terminology_sustained": "2/hour"},
    ],
)
def test_terminology_matches_throttled(monkeypatch, terminology_matches_setup, rates):
    # DRF copies the rates into a class attribute at import time, so overriding the
    # REST_FRAMEWORK setting has no effect here.
    monkeypatch.setattr(SimpleRateThrottle, "THROTTLE_RATES", rates)
    cache.clear()

    client = APIClient()
    for expected_status in (200, 200, 429):
        response = client.get(
            "/api/v2/terminology/matches/", {"locale": "kg", "text": "Open a new tab."}
        )
        assert response.status_code == expected_status

    cache.clear()


@pytest.mark.django_db
def test_tm_search(django_assert_num_queries):
    locale_a = LocaleFactory(
        code="kg",
        name="Klingon",
    )
    project_a = ProjectFactory(
        slug="project_a",
        name="Project A",
        repositories=[],
    )
    resource_a = ResourceFactory.create(
        project=project_a,
        path=f"resource_{project_a.slug}.po",
        format="gettext",
    )
    entity_a = EntityFactory.create(
        string="Entity A",
        resource=resource_a,
    )
    locale_b = LocaleFactory(
        code="gs",
        name="Geonosian",
    )
    project_b = ProjectFactory(
        slug="project_b",
        name="Project B",
    )
    resource_b = ResourceFactory.create(
        project=project_b,
        path=f"resource_{project_b.slug}.po",
        format="gettext",
    )
    entity_b = EntityFactory.create(
        string="Entity B",
        resource=resource_b,
    )
    project_private = ProjectFactory(
        slug="project_private",
        name="Project Private",
        visibility="private",
    )
    resource_private = ResourceFactory.create(
        project=project_private,
        path=f"resource_{project_private.slug}.po",
        format="gettext",
    )
    entity_private = EntityFactory.create(
        string="Entity Private",
        resource=resource_private,
    )
    TranslationMemoryEntry.objects.create(
        source="Hello",
        target="Hola",
        locale=locale_a,
        project=project_a,
        entity=entity_a,
    )
    TranslationMemoryEntry.objects.create(
        source="Goodbye",
        target="Adiós",
        locale=locale_a,
        project=project_b,
        entity=entity_b,
    )
    TranslationMemoryEntry.objects.create(
        source="Hello",
        target="Bonjour",
        locale=locale_b,
        project=project_b,
        entity=entity_b,
    )
    TranslationMemoryEntry.objects.create(
        source="Hello",
        target="Hola",
        locale=locale_a,
        project=project_private,
        entity=entity_private,
    )

    with django_assert_num_queries(2):
        response = APIClient().get("/api/v2/search/tm/?text=hello&locale=kg")

    assert response.status_code == 200

    assert response.data == {
        "count": 1,
        "next": None,
        "previous": None,
        "results": [
            {
                "locale": "kg",
                "project": "project_a",
                "entity": entity_a.pk,
                "source": "Hello",
                "target": "Hola",
            }
        ],
    }


@pytest.mark.django_db
def test_entity_search(django_assert_num_queries):
    locale_a = LocaleFactory(code="gs", name="Geonosian")

    locale_b = LocaleFactory(code="kg", name="Klingon")

    project_a = ProjectFactory(slug="project-a", name="Project A")

    project_b = ProjectFactory(slug="project-b", name="Project B")

    resources = {
        "resource_a": ResourceFactory.create(
            project=project_a, path=f"resource_{project_a.slug}_1.po", format="gettext"
        ),
        "resource_b": ResourceFactory.create(
            project=project_a, path=f"resource_{project_a.slug}_2.ini", format="ini"
        ),
        "resource_c": ResourceFactory.create(
            project=project_b, path=f"resource_{project_b.slug}_3.ftl", format="ftl"
        ),
    }

    entities = {
        "entity_a": EntityFactory.create(
            string="the project_a test",
            resource=resources["resource_a"],
            key=["TestKey_A_squibble"],
        ),
        "entity_b": EntityFactory.create(
            string="the project_a Test",
            resource=resources["resource_a"],
            key=["TestKey_B_squibb"],
        ),
        "entity_c": EntityFactory.create(
            string="theproject_aTestsquibb",
            resource=resources["resource_a"],
            key=["TestKey_C dinglehopper"],
        ),
        "entity_d": EntityFactory.create(
            string="theproject_a Test", resource=resources["resource_a"]
        ),
        "entity_e": EntityFactory.create(
            string="the project_a test", resource=resources["resource_b"]
        ),
        "entity_f": EntityFactory.create(
            string="the project_a Flibbertigibbet Test",
            resource=resources["resource_b"],
        ),
        "entity_g": EntityFactory.create(
            string="the project_a test Flibbertigibbet",
            resource=resources["resource_b"],
            key=["TestKey_G dinglehopperite"],
        ),
        "entity_h": EntityFactory.create(
            string="the project_aTest Flibbertigibbet",
            resource=resources["resource_b"],
            key=["Test_H_dinglehopper"],
        ),
        "entity_i": EntityFactory.create(
            string="the project_b Test", resource=resources["resource_c"]
        ),
        "entity_j": EntityFactory.create(
            string="theproject_b Test Flibbertigibbet dinglehopper",
            resource=resources["resource_c"],
            key=["TestKey_J_squibble"],
        ),
        "entity_k": EntityFactory.create(
            string="the project_btest Flibbertigibbet dinglehopper",
            resource=resources["resource_c"],
            key=["TestKey_K_squibb"],
        ),
        "entity_l": EntityFactory.create(
            string="the project_b Test Flibbertigibbetelle Dinglehopper",
            resource=resources["resource_c"],
        ),
    }

    for entity in entities.values():
        TranslationFactory.create(
            entity=entity,
            locale=locale_a,
            string=f"translation_{locale_a.name}",
            approved=True,
        )

    for entity in (
        entities["entity_c"],
        entities["entity_g"],
        entities["entity_h"],
        entities["entity_k"],
        entities["entity_l"],
    ):
        TranslationFactory.create(
            entity=entity,
            locale=locale_b,
            string=f"translation_{locale_b.name}",
            approved=True,
        )

    # Test search without any parameters
    with django_assert_num_queries(0):
        response = APIClient().get(
            "/api/v2/search/translations/",
            HTTP_ACCEPT="application/json",
        )

    assert response.status_code == 400

    assert response.data == {
        "locale": ["This field is required."],
        "text": ["This field is required."],
    }

    # Test search without locale parameter
    with django_assert_num_queries(0):
        response = APIClient().get(
            "/api/v2/search/translations/?text=test",
            HTTP_ACCEPT="application/json",
        )

    assert response.status_code == 400

    assert response.data == {"locale": ["This field is required."]}

    # Test search with required parameters only
    with django_assert_num_queries(6):
        response = APIClient().get(
            f"/api/v2/search/translations/?text=Flibbertigibbetelle&locale={locale_a.code}",
            HTTP_ACCEPT="application/json",
        )

    assert response.status_code == 200

    assert response.data["results"] == [
        {
            "id": entities["entity_l"].id,
            "string": "the project_b Test Flibbertigibbetelle Dinglehopper",
            "key": [],
            "project": {"slug": "project-b", "name": "Project B"},
            "resource": {"path": "resource_project-b_3.ftl", "format": "ftl"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        }
    ]

    # Test search_match_whole_word parameter
    with django_assert_num_queries(6):
        response = APIClient().get(
            f"/api/v2/search/translations/?text=Flibbertigibbet&locale={locale_a.code}&search_match_whole_word=true",
            HTTP_ACCEPT="application/json",
        )

    assert response.status_code == 200

    assert response.data["results"] == [
        {
            "id": entities["entity_f"].id,
            "string": "the project_a Flibbertigibbet Test",
            "key": [],
            "project": {"slug": "project-a", "name": "Project A"},
            "resource": {"path": "resource_project-a_2.ini", "format": "ini"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_g"].id,
            "string": "the project_a test Flibbertigibbet",
            "key": ["TestKey_G dinglehopperite"],
            "project": {"slug": "project-a", "name": "Project A"},
            "resource": {"path": "resource_project-a_2.ini", "format": "ini"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_h"].id,
            "string": "the project_aTest Flibbertigibbet",
            "key": ["Test_H_dinglehopper"],
            "project": {"slug": "project-a", "name": "Project A"},
            "resource": {"path": "resource_project-a_2.ini", "format": "ini"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_j"].id,
            "string": "theproject_b Test Flibbertigibbet dinglehopper",
            "key": ["TestKey_J_squibble"],
            "project": {"slug": "project-b", "name": "Project B"},
            "resource": {"path": "resource_project-b_3.ftl", "format": "ftl"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_k"].id,
            "string": "the project_btest Flibbertigibbet dinglehopper",
            "key": ["TestKey_K_squibb"],
            "project": {"slug": "project-b", "name": "Project B"},
            "resource": {"path": "resource_project-b_3.ftl", "format": "ftl"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
    ]

    # Test search_match_case parameter
    with django_assert_num_queries(6):
        response = APIClient().get(
            f"/api/v2/search/translations/?text=Dinglehopper&locale={locale_a.code}&search_match_case=true",
            HTTP_ACCEPT="application/json",
        )

    assert response.status_code == 200

    assert response.data["results"] == [
        {
            "id": entities["entity_l"].id,
            "string": "the project_b Test Flibbertigibbetelle Dinglehopper",
            "key": [],
            "project": {"slug": "project-b", "name": "Project B"},
            "resource": {"path": "resource_project-b_3.ftl", "format": "ftl"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        }
    ]

    # Test search_identifiers parameter
    with django_assert_num_queries(6):
        response = APIClient().get(
            f"/api/v2/search/translations/?text=Dinglehopper&locale={locale_a.code}&search_identifiers=true",
            HTTP_ACCEPT="application/json",
        )

    assert response.status_code == 200

    assert response.data["results"] == [
        {
            "id": entities["entity_c"].id,
            "string": "theproject_aTestsquibb",
            "key": ["TestKey_C dinglehopper"],
            "project": {"slug": "project-a", "name": "Project A"},
            "resource": {"path": "resource_project-a_1.po", "format": "gettext"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_g"].id,
            "string": "the project_a test Flibbertigibbet",
            "key": ["TestKey_G dinglehopperite"],
            "project": {"slug": "project-a", "name": "Project A"},
            "resource": {"path": "resource_project-a_2.ini", "format": "ini"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_h"].id,
            "string": "the project_aTest Flibbertigibbet",
            "key": ["Test_H_dinglehopper"],
            "project": {"slug": "project-a", "name": "Project A"},
            "resource": {"path": "resource_project-a_2.ini", "format": "ini"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_j"].id,
            "string": "theproject_b Test Flibbertigibbet dinglehopper",
            "key": ["TestKey_J_squibble"],
            "project": {"slug": "project-b", "name": "Project B"},
            "resource": {"path": "resource_project-b_3.ftl", "format": "ftl"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_k"].id,
            "string": "the project_btest Flibbertigibbet dinglehopper",
            "key": ["TestKey_K_squibb"],
            "project": {"slug": "project-b", "name": "Project B"},
            "resource": {"path": "resource_project-b_3.ftl", "format": "ftl"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_l"].id,
            "string": "the project_b Test Flibbertigibbetelle Dinglehopper",
            "key": [],
            "project": {"slug": "project-b", "name": "Project B"},
            "resource": {"path": "resource_project-b_3.ftl", "format": "ftl"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
    ]

    # Test search with multiple parameters
    with django_assert_num_queries(7):
        response = APIClient().get(
            f"/api/v2/search/translations/?locale={locale_a.code}&project={project_a.slug}&text=the%20Test&search_match_whole_word=true&search_match_case=true",
            HTTP_ACCEPT="application/json",
        )

    assert response.status_code == 200

    assert response.data["results"] == [
        {
            "id": entities["entity_b"].id,
            "string": "the project_a Test",
            "key": ["TestKey_B_squibb"],
            "project": {"slug": "project-a", "name": "Project A"},
            "resource": {"path": "resource_project-a_1.po", "format": "gettext"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
        {
            "id": entities["entity_f"].id,
            "string": "the project_a Flibbertigibbet Test",
            "key": [],
            "project": {"slug": "project-a", "name": "Project A"},
            "resource": {"path": "resource_project-a_2.ini", "format": "ini"},
            "translation": {
                "locale": {"code": "gs", "name": "Geonosian"},
                "string": "translation_Geonosian",
            },
        },
    ]


@pytest.mark.django_db
def test_pretranslation_group_authentication(member):
    dummy_group = Group.objects.create(name="dummies")

    member.user.groups.add(dummy_group)
    token = PersonalAccessToken.objects.create(
        user=member.user,
        name="Test Token 1",
        token_hash="hashed_token",
        expires_at=now() + timedelta(days=1),
    )
    token_id = token.id
    token_unhashed = "unhashed-token"
    token.token_hash = make_password(token_unhashed)
    token.save()

    # test no pretranslators group
    response = APIClient().post(
        "/api/v2/pretranslate/",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 403
    assert response.data == {
        "detail": "You do not have permission to perform this action."
    }


def test_pretranslation_schema():
    response = APIClient().get(
        "/api/v2/schema/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 200
    operation = response.data["paths"]["/api/v2/pretranslate/"]["post"]
    assert [parameter["name"] for parameter in operation["parameters"]] == [
        "locale",
        "resource_format",
    ]
    assert operation["parameters"][0]["required"] is True
    assert operation["parameters"][1]["schema"]["enum"] == Resource.Format.values
    assert operation["requestBody"]["content"]["text/plain"]["schema"] == {
        "type": "string",
        "maxLength": PRETRANSLATION_API_MAX_CHARS,
        "description": "Source string to pretranslate.",
    }
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/PretranslationResponse"
    }


@pytest.mark.django_db
def test_pretranslation_tm(member):
    pretranslators = Group.objects.get(name="pretranslators")
    member.user.groups.add(pretranslators)
    token = PersonalAccessToken.objects.create(
        user=member.user,
        name="Test Token 1",
        token_hash="hashed_token",
        expires_at=now() + timedelta(days=1),
    )
    token_id = token.id
    token_unhashed = "unhashed-token"
    token.token_hash = make_password(token_unhashed)
    token.save()

    locale_a = LocaleFactory(
        code="kg",
        name="Klingon",
    )
    project_a = ProjectFactory(
        slug="project_a",
        name="Project A",
        repositories=[],
    )
    resource_a = ResourceFactory.create(
        project=project_a,
        path=f"resource_{project_a.slug}.po",
        format="po",
    )
    entity_a = EntityFactory.create(
        string="Entity A",
        resource=resource_a,
    )
    locale_b = LocaleFactory(
        code="gs",
        name="Geonosian",
    )
    project_b = ProjectFactory(
        slug="project_b",
        name="Project B",
    )
    resource_b = ResourceFactory.create(
        project=project_b,
        path=f"resource_{project_b.slug}.ftl",
        format="fluent",
    )
    entity_b = EntityFactory.create(
        string="entity-b = Entity B\n",
        resource=resource_b,
    )
    project_c = ProjectFactory(
        slug="project_c",
        name="Project C",
    )
    resource_c = ResourceFactory.create(
        project=project_c,
        path=f"resource_{project_c.slug}.ftl",
        format="android",
    )
    entity_c = EntityFactory.create(
        string="Entity C",
        resource=resource_c,
    )
    entity_d = EntityFactory.create(
        string="Entity D",
        resource=resource_c,
    )
    TranslationMemoryEntry.objects.create(
        source="Hello",
        target="Hola",
        locale=locale_a,
        project=project_a,
        entity=entity_a,
    )
    TranslationMemoryEntry.objects.create(
        source="{ -object-name } is a test",
        target="{ -object-name } es una prueba",
        locale=locale_a,
        project=project_b,
        entity=entity_b,
    )
    (
        TranslationMemoryEntry.objects.create(
            source="Hello",
            target="Bonjour",
            locale=locale_b,
            project=project_b,
            entity=entity_b,
        ),
    )
    (
        TranslationMemoryEntry.objects.create(
            source="The page at %1$s says:",
            target="La página en %1$s dice:",
            locale=locale_b,
            project=project_b,
            entity=entity_c,
        ),
    )
    TranslationMemoryEntry.objects.create(
        source="Your app failed validation with {0} error.",
        target="La validación de tu app ha fallado con {0} error:",
        locale=locale_b,
        project=project_c,
        entity=entity_d,
    )

    # test no locale no text
    response = APIClient().post(
        "/api/v2/pretranslate/",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 400
    assert response.data == {
        "locale": ["This field is required."],
        "text": ["This field is required."],
    }

    # test corrupted input
    corrupted_data = b"\x80\x81\x82"  # Invalid UTF-8
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=kg",
        data=corrupted_data,
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 400
    assert response.data == {
        "text": ["Unable to decode request body as UTF-8."],
    }

    # test string with spaces
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=kg",
        data="    ",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 400
    assert response.data == {
        "text": ["This field is required."],
    }

    # test empty string
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=kg",
        data="",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 400
    assert response.data == {
        "text": ["This field is required."],
    }

    # test massive character payload
    large_char_data = "a" * 2049  # payload larger than 2048 characters
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=kg",
        data=large_char_data,
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 400
    assert response.data == {
        "text": ["Text exceeds maximum length of 2048 characters."],
    }

    # test bad resource format
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=kg&resource_format=blah",
        data="Hello",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 400
    assert response.data == {
        "resource_format": ["Choose a correct resource format."],
    }

    # test no resource format
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=kg",
        data="Hello",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 200
    assert response.data == {
        "text": "Hola",
        "author": "tm",
    }

    # test former locale code
    LocaleCodeHistoryFactory(locale=locale_a, old_code="old-code")
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=old-code",
        data="Hello",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 200
    assert response.data == {
        "text": "Hola",
        "author": "tm",
    }

    # test fluent resource format
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=kg&resource_format=fluent",
        data="testing-alias = { -object-name } is a test",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 200
    assert response.data == {
        "text": "testing-alias = { -object-name } es una prueba\n",
        "author": "tm",
    }

    # test incorrect format on fluent
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=kg&resource_format=fluent",
        data="The page at %1$s says:",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 400

    # test android resource format
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=gs&resource_format=android",
        data="The page at %1$s says:",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 200
    assert response.data == {
        "text": "La página en %1$s dice:",
        "author": "tm",
    }

    # test incorrect format on android
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=gs&resource_format=android",
        data="testing-alias = { -object-name } is a test",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 400

    # test gettext resource format
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=gs&resource_format=gettext",
        data="Your app failed validation with {0} error.",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 200
    assert response.data == {
        "text": "La validación de tu app ha fallado con \\{0\\} error:",
        "author": "tm",
    }

    # test incorrect format on gettext
    response = APIClient().post(
        "/api/v2/pretranslate/?locale=gs&resource_format=gettext",
        data="testing-alias = { -object-name } is a test",
        content_type="text/plain",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 400


@pytest.mark.django_db
def test_pat_auth_on_locales_endpoint(member):
    """PAT authentication works on non-pretranslation endpoints."""
    token = PersonalAccessToken.objects.create(
        user=member.user,
        name="Test Token PAT Locales",
        token_hash="hashed_token",
        expires_at=now() + timedelta(days=1),
    )
    token_id = token.id
    token_unhashed = "unhashed-token"
    token.token_hash = make_password(token_unhashed)
    token.save()

    response = APIClient().get(
        "/api/v2/locales/",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 200


@pytest.mark.django_db
def test_session_auth_still_works_on_user_actions(member):
    """Session authentication continues to work after PAT auth is added to defaults."""
    client = APIClient()
    client.force_authenticate(user=member.user)

    project = ProjectFactory(slug="test-session-project")
    date = now().strftime("%Y-%m-%d")

    response = client.get(
        f"/api/v2/user-actions/{date}/project/{project.slug}/",
        HTTP_ACCEPT="application/json",
    )

    assert response.status_code == 200


@pytest.mark.django_db
def test_expired_pat_rejected_on_non_pretranslation_endpoint(member):
    """Expired PAT returns 403 on non-pretranslation endpoints."""
    token = PersonalAccessToken.objects.create(
        user=member.user,
        name="Test Token Expired",
        token_hash="hashed_token",
        expires_at=now() - timedelta(days=1),
    )
    token_id = token.id
    token_unhashed = "unhashed-token"
    token.token_hash = make_password(token_unhashed)
    token.save()

    response = APIClient().get(
        "/api/v2/locales/",
        HTTP_ACCEPT="application/json",
        headers={"Authorization": f"Bearer {token_id}_{token_unhashed}"},
    )

    assert response.status_code == 403
