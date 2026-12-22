import pytest

from django.urls import reverse

from pontoon.test import factories


@pytest.fixture
def search_url():
    return reverse("pontoon.search")


@pytest.mark.django_db
def test_search_options_no_active_search_uses_profile_defaults(
    member, locale_a, search_url
):
    """Without an active search, checkboxes reflect the user's profile settings."""
    member.user.profile.search_identifiers = True
    member.user.profile.search_match_case = True
    member.user.profile.search_match_whole_word = True
    member.user.profile.save()

    response = member.client.get(search_url, {"locale": locale_a.code})
    assert response.status_code == 200
    content = response.content.decode()
    assert "search-identifiers-enabled enabled" in content
    assert "match-case-enabled enabled" in content
    assert "match-whole-word-enabled enabled" in content


@pytest.mark.django_db
def test_search_options_with_active_search_uses_global_defaults(
    member, locale_a, search_url
):
    """With an active search but no explicit option params, checkboxes use global
    defaults (False) so the UI reflects the actual settings used for that search."""
    member.user.profile.search_identifiers = True
    member.user.profile.search_match_case = True
    member.user.profile.search_match_whole_word = True
    member.user.profile.save()

    response = member.client.get(
        search_url, {"search": "badge-new", "locale": locale_a.code}
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert "search-identifiers-enabled enabled" not in content
    assert "match-case-enabled enabled" not in content
    assert "match-whole-word-enabled enabled" not in content


@pytest.mark.django_db
def test_search_options_explicit_url_params_override_profile(
    member, locale_a, search_url
):
    """Explicit URL params always take precedence over profile defaults."""
    member.user.profile.search_identifiers = False
    member.user.profile.search_match_case = False
    member.user.profile.search_match_whole_word = False
    member.user.profile.save()

    response = member.client.get(
        search_url,
        {
            "search": "badge-new",
            "locale": locale_a.code,
            "search_identifiers": "true",
            "search_match_case": "true",
            "search_match_whole_word": "true",
        },
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert "search-identifiers-enabled enabled" in content
    assert "match-case-enabled enabled" in content
    assert "match-whole-word-enabled enabled" in content


@pytest.mark.django_db
def test_search_locale_defaults_to_homepage_locale(
    member, locale_a, locale_b, search_url
):
    """Homepage locale is used ahead of the Accept-Language header."""
    project = factories.ProjectFactory()
    factories.ResourceFactory(project=project)
    factories.ProjectLocaleFactory(project=project, locale=locale_a)
    factories.ProjectLocaleFactory(project=project, locale=locale_b)
    member.user.profile.custom_homepage = locale_a.code
    member.user.profile.save()

    response = member.client.get(search_url, HTTP_ACCEPT_LANGUAGE=locale_b.code)
    assert response.status_code == 200
    assert f'<span class="code">{locale_a.code}</span>' in response.content.decode()


@pytest.mark.django_db
def test_entity_alternate_prefers_current_entity(client, resource_a):
    """A string moved to another file has both an obsolete and a current entity."""
    factories.EntityFactory(resource=resource_a, key=["old", "ID"], obsolete=True)
    current = factories.EntityFactory(resource=resource_a, key=["new", "ID"])

    response = client.get(
        reverse(
            "pontoon.entity.alternate",
            args=[resource_a.project.slug, resource_a.path, "ID"],
        )
    )

    assert response.status_code == 302
    assert response["Location"] == reverse("pontoon.entity", args=[current.pk])


@pytest.mark.django_db
def test_entity_alternate_ambiguous_key(client, resource_a):
    for path in ("file-1", "file-2"):
        factories.EntityFactory(resource=resource_a, key=[path, "ID"])

    response = client.get(
        reverse(
            "pontoon.entity.alternate",
            args=[resource_a.project.slug, resource_a.path, "ID"],
        )
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_entity_alternate_private_project(client, admin_client, resource_a):
    """The ID of an entity is only exposed to users who can access its project."""
    resource_a.project.visibility = "private"
    resource_a.project.save()
    entity = factories.EntityFactory(resource=resource_a, key=["ID"])
    url = reverse(
        "pontoon.entity.alternate",
        args=[resource_a.project.slug, resource_a.path, "ID"],
    )

    assert client.get(url).status_code == 404

    response = admin_client.get(url)
    assert response.status_code == 302
    assert response["Location"] == reverse("pontoon.entity", args=[entity.pk])
