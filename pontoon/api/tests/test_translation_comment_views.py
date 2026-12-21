from datetime import timedelta

import pytest

from notifications.models import Notification
from rest_framework.test import APIClient
from rest_framework.throttling import SimpleRateThrottle

from django.contrib.auth.hashers import make_password
from django.core.cache import cache
from django.utils.timezone import now

from pontoon.actionlog.models import ActionLog
from pontoon.api.models import PersonalAccessToken
from pontoon.base.models import Comment, Project, ProjectLocale
from pontoon.test.factories import (
    TranslationCommentFactory,
    UserFactory,
)


TRANSLATION_COMMENT = "/api/v2/translation-comment/"


def _pat_client(user):
    token = PersonalAccessToken.objects.create(
        user=user,
        name="Comment Token",
        token_hash="placeholder",
        expires_at=now() + timedelta(days=1),
    )
    token_unhashed = "unhashed-token"
    token.token_hash = make_password(token_unhashed)
    token.save()

    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token.id}_{token_unhashed}")
    return client


def _comment(client, translation, content="A comment", **extra):
    return client.post(
        TRANSLATION_COMMENT,
        {"translation": translation.pk, "content": content, **extra},
        format="json",
    )


@pytest.fixture
def commenter(user_b, locale_a):
    """A translator of the locale, who is not the author of `translation_a`."""
    locale_a.translators_group.user_set.add(user_b)
    return user_b


@pytest.mark.django_db
def test_comment_created(commenter, translation_a):
    response = _comment(_pat_client(commenter), translation_a, "Use “scheda”.")

    comment = Comment.objects.get(translation=translation_a)
    assert response.status_code == 201
    assert response.json() == {
        "id": comment.pk,
        "translation": translation_a.pk,
        "author": {"username": commenter.username, "name": commenter.display_name},
        "date": comment.timestamp.isoformat().replace("+00:00", "Z"),
        "content": "<p>Use “scheda”.</p>",
    }
    assert comment.author == commenter
    assert comment.entity is None
    assert comment.locale is None
    assert ActionLog.objects.filter(
        action_type=ActionLog.ActionType.COMMENT_ADDED,
        performed_by=commenter,
        translation=translation_a,
    ).exists()


@pytest.mark.django_db
def test_comment_content_is_escaped(commenter, translation_a):
    """Markup and placeables quoted in the comment are kept as text."""
    response = _comment(
        _pat_client(commenter),
        translation_a,
        "  Keep <b>{ $count }</b> & the <script>tag</script>\nhere  ",
    )

    assert response.status_code == 201
    assert Comment.objects.get(translation=translation_a).content == (
        "<p>Keep &lt;b&gt;{ $count }&lt;/b&gt; &amp; the "
        "&lt;script&gt;tag&lt;/script&gt;\nhere</p>"
    )


@pytest.mark.django_db
def test_comment_session_auth(commenter, translation_a):
    client = APIClient()
    # force_authenticate() would bypass authentication_classes.
    client.force_login(commenter)

    response = _comment(client, translation_a)

    assert response.status_code == 201


@pytest.mark.django_db
def test_comment_session_auth_requires_csrf_token(commenter, translation_a):
    client = APIClient(enforce_csrf_checks=True)
    client.force_login(commenter)

    response = _comment(client, translation_a)

    assert response.status_code == 403
    assert "CSRF" in response.json()["detail"]
    assert not Comment.objects.exists()


@pytest.mark.django_db
def test_comment_requires_authentication(translation_a):
    response = _comment(APIClient(), translation_a)

    assert response.status_code == 403
    assert not Comment.objects.exists()


@pytest.mark.django_db
def test_comment_requires_translate_permission(user_b, translation_a):
    response = _comment(_pat_client(user_b), translation_a)

    assert response.status_code == 403
    assert not Comment.objects.exists()


@pytest.mark.django_db
def test_comment_project_locale_translators(commenter, translation_a):
    """With custom project translators, locale translators may not comment."""
    project_locale = ProjectLocale.objects.get(
        project=translation_a.entity.resource.project, locale=translation_a.locale
    )
    project_locale.has_custom_translators = True
    project_locale.save()

    response = _comment(_pat_client(commenter), translation_a)

    assert response.status_code == 403
    assert not Comment.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "data, invalid_field",
    [
        ({"content": "A comment"}, "translation"),
        ({"translation": "abc", "content": "A comment"}, "translation"),
        ({"translation": None}, "content"),
        ({"translation": None, "content": "   "}, "content"),
        ({"translation": None, "content": "a" * 5001}, "content"),
        ({"translation": None, "content": "A comment", "notify": "maybe"}, "notify"),
    ],
)
def test_comment_invalid_request(commenter, translation_a, data, invalid_field):
    # `None` stands for the ID of a valid translation.
    data = {k: translation_a.pk if v is None else v for k, v in data.items()}

    response = _pat_client(commenter).post(TRANSLATION_COMMENT, data, format="json")

    assert response.status_code == 400
    assert invalid_field in response.json()
    assert not Comment.objects.exists()


@pytest.mark.django_db
def test_comment_unknown_translation(commenter, translation_a):
    response = _pat_client(commenter).post(
        TRANSLATION_COMMENT,
        {"translation": translation_a.pk + 1, "content": "A"},
        format="json",
    )

    assert response.status_code == 404


@pytest.mark.django_db
def test_comment_disabled_project(commenter, translation_a):
    project = translation_a.entity.resource.project
    project.disabled = True
    project.save()

    response = _comment(_pat_client(commenter), translation_a)

    assert response.status_code == 404
    assert not Comment.objects.exists()


@pytest.mark.django_db
def test_comment_private_project(commenter, admin, translation_a):
    """Only administrators can see, and comment on, private projects."""
    project = translation_a.entity.resource.project
    project.visibility = Project.Visibility.PRIVATE
    project.save()

    assert _comment(_pat_client(commenter), translation_a).status_code == 404
    assert _comment(_pat_client(admin), translation_a).status_code == 201


@pytest.mark.django_db
def test_comment_project_not_enabled_for_locale(commenter, translation_a):
    ProjectLocale.objects.filter(
        project=translation_a.entity.resource.project, locale=translation_a.locale
    ).delete()

    response = _comment(_pat_client(commenter), translation_a)

    assert response.status_code == 404
    assert not Comment.objects.exists()


@pytest.mark.django_db
def test_comment_obsolete_string(commenter, translation_a):
    entity = translation_a.entity
    entity.obsolete = True
    entity.save()

    response = _comment(_pat_client(commenter), translation_a)

    assert response.status_code == 404
    assert not Comment.objects.exists()


@pytest.mark.django_db
def test_comment_notifications(commenter, translation_a, locale_a):
    """
    The author of the translation and of other comments on it are notified, but not
    the other translators and managers of the locale, nor the commenter.
    """
    thread_author = UserFactory.create()
    TranslationCommentFactory.create(translation=translation_a, author=thread_author)
    other_translator = UserFactory.create()
    locale_a.translators_group.user_set.add(other_translator)
    manager = UserFactory.create()
    locale_a.managers_group.user_set.add(manager)

    response = _comment(_pat_client(commenter), translation_a)

    assert response.status_code == 201
    assert set(Notification.objects.values_list("recipient", flat=True)) == {
        translation_a.user.pk,
        thread_author.pk,
    }


@pytest.mark.django_db
def test_comment_without_notifications(commenter, translation_a):
    """With `notify: false`, the comment is added and logged, but nobody is notified."""
    TranslationCommentFactory.create(translation=translation_a)

    response = _comment(_pat_client(commenter), translation_a, notify=False)

    assert response.status_code == 201
    assert Comment.objects.filter(translation=translation_a, author=commenter).exists()
    assert ActionLog.objects.filter(
        action_type=ActionLog.ActionType.COMMENT_ADDED, performed_by=commenter
    ).exists()
    assert not Notification.objects.exists()


# Throttling


@pytest.fixture
def empty_cache():
    """Start with an empty cache, and clear it afterwards even if the test fails."""
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "rates",
    [
        {"comment_burst": "2/minute", "comment_sustained": "1000/hour"},
        {"comment_burst": "60/minute", "comment_sustained": "2/hour"},
    ],
)
def test_comment_throttled(monkeypatch, empty_cache, commenter, translation_a, rates):
    # DRF copies the rates into a class attribute at import time, so overriding the
    # REST_FRAMEWORK setting has no effect here.
    monkeypatch.setattr(SimpleRateThrottle, "THROTTLE_RATES", rates)

    client = _pat_client(commenter)
    for expected_status in (201, 201, 429):
        assert _comment(client, translation_a).status_code == expected_status
