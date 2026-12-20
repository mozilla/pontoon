import re
import uuid

from django.contrib.auth.models import User
from django.db.models.query import QuerySet
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse

from pontoon.actionlog.models import ActionLog
from pontoon.api.models import PersonalAccessToken
from pontoon.base.models.comment import Comment
from pontoon.base.models.locale import Locale, LocaleCodeHistory
from pontoon.base.models.permission_changelog import PermissionChangelog
from pontoon.base.models.project import Project, ProjectSlugHistory
from pontoon.base.models.project_locale import ProjectLocale
from pontoon.base.models.translation import Translation
from pontoon.base.user_utils import human_users
from pontoon.messaging.notifications import send_notification
from pontoon.terminology.models import Term


def readonly_exists(projects, locale):
    if not isinstance(projects, (QuerySet, tuple, list)):
        projects = [projects]

    return ProjectLocale.objects.filter(
        project__in=projects,
        locale=locale,
        readonly=True,
    ).exists()


def get_project_or_redirect(
    slug, redirect_view_name, slug_arg_name, request_user, **kwargs
):
    """
    Attempts to get a project with the given slug. If the project doesn't exist, it checks if the slug is in the
    ProjectSlugHistory and if so, it redirects to the current project slug URL. If the old slug is not found in the
    history, it raises an Http404 error.
    """

    try:
        project = Project.objects.visible_for(request_user).available().get(slug=slug)
        return project
    except Project.DoesNotExist:
        slug_history = (
            ProjectSlugHistory.objects.filter(old_slug=slug)
            .order_by("-created_at")
            .first()
        )
        if slug_history is not None:
            redirect_kwargs = {slug_arg_name: slug_history.project.slug}
            redirect_kwargs.update(kwargs)
            redirect_url = reverse(redirect_view_name, kwargs=redirect_kwargs)
            return redirect(redirect_url)
        else:
            raise Http404


def get_locale_or_redirect(code, redirect_view_name=None, url_arg_name=None, **kwargs):
    """
    Attempts to retrieve a locale using the given code. If the locale does not exist, it checks the LocaleCodeHistory
    for a record of the old code. If an entry is found, it either redirects to the view specified by redirect_view_name
    using the new locale code or returns the Locale object if no redirect_view_name is provided.
    The url_arg_name parameter specifies the argument name for the locale code used in the URL pattern of the redirect view.
    If the old code is not found in the history, it raises an Http404 error.
    """

    try:
        return Locale.objects.get(code=code)
    except Locale.DoesNotExist:
        code_history = (
            LocaleCodeHistory.objects.filter(old_code=code)
            .order_by("-created_at")
            .first()
        )
    if code_history:
        if not redirect_view_name or not url_arg_name:
            return code_history.locale

        redirect_kwargs = {url_arg_name: code_history.locale.code}
        redirect_kwargs.update(kwargs)
        redirect_url = reverse(redirect_view_name, kwargs=redirect_kwargs)
        return redirect(redirect_url)

    raise Http404


def anonymize_user(user: User):
    random_hash = uuid.uuid4().hex
    new_user = User.objects.create_user(
        username="deleted-user-" + random_hash,
        email="deleted-user-" + random_hash + "@example.com",
        first_name="Deleted User",
        is_active=False,
    )

    ActionLog.objects.filter(performed_by=user).update(performed_by=new_user)
    PermissionChangelog.objects.filter(performed_by=user).update(performed_by=new_user)
    PermissionChangelog.objects.filter(performed_on=user).update(performed_on=new_user)
    Project.objects.filter(contact=user).update(contact=new_user)
    Translation.objects.filter(user=user).update(user=new_user)
    Translation.objects.filter(approved_user=user).update(approved_user=new_user)
    Translation.objects.filter(unapproved_user=user).update(unapproved_user=new_user)
    Translation.objects.filter(rejected_user=user).update(rejected_user=new_user)
    Translation.objects.filter(unrejected_user=user).update(unrejected_user=new_user)
    Term.objects.filter(created_by=user).update(created_by=new_user)
    Comment.objects.filter(author=user).update(author=new_user)
    PersonalAccessToken.objects.filter(user=user).update(revoked=True)


def send_add_comment_notifications(
    user, comment, entity, locale, translation, notify_team=True
):
    """
    Notify users of a new translation comment or team comment.

    With `notify_team=False`, the translators and managers of the locale are only
    notified if they are otherwise involved, e.g. as the author of the translation.
    """
    # On translation comment, notify:
    #   - project-locale translators or locale translators
    #   - locale managers
    #   - authors of other translation comments in the thread
    #   - translation author
    #   - translation reviewers
    if translation:
        recipients = set(translation.comments.values_list("author__pk", flat=True))

        if translation.user:
            recipients.add(translation.user.pk)
        if translation.approved_user:
            recipients.add(translation.approved_user.pk)
        if translation.unapproved_user:
            recipients.add(translation.unapproved_user.pk)
        if translation.rejected_user:
            recipients.add(translation.rejected_user.pk)
        if translation.unrejected_user:
            recipients.add(translation.unrejected_user.pk)

    # On team comment, notify:
    #   - project-locale translators or locale translators
    #   - locale managers
    #   - authors of other team comments in the thread
    #   - authors of translation comments
    #   - translation authors
    #   - translation reviewers
    else:
        recipients = set()
        translations = Translation.objects.filter(entity=entity, locale=locale)

        recipients = recipients.union(
            Comment.objects.filter(entity=entity, locale=locale).values_list(
                "author__pk", flat=True
            )
        )

        recipients = recipients.union(
            Comment.objects.filter(translation__in=translations).values_list(
                "author__pk", flat=True
            )
        )

        recipients = recipients.union(translations.values_list("user__pk", flat=True))
        recipients = recipients.union(
            translations.values_list("approved_user__pk", flat=True)
        )
        recipients = recipients.union(
            translations.values_list("unapproved_user__pk", flat=True)
        )
        recipients = recipients.union(
            translations.values_list("rejected_user__pk", flat=True)
        )
        recipients = recipients.union(
            translations.values_list("unrejected_user__pk", flat=True)
        )

    # In both cases, notify locale managers and translators
    if notify_team:
        project_locale = ProjectLocale.objects.get(
            project=entity.resource.project,
            locale=locale,
        )
        translators = []
        # Some projects (e.g. system projects) don't have translators group
        if project_locale.translators_group:
            # Only notify translators of the project if defined
            translators = project_locale.translators_group.user_set.values_list(
                "pk", flat=True
            )
        if not translators:
            translators = locale.translators_group.user_set.values_list("pk", flat=True)

        recipients = recipients.union(translators)
        recipients = recipients.union(
            locale.managers_group.user_set.values_list("pk", flat=True)
        )

    # Notify users, mentioned in a comment
    usernames = re.findall(r"<a href=\"\/contributors/([\w.@+-]+)/\">.+</a>", comment)
    recipients = recipients.union(
        User.objects.filter(username__in=usernames).values_list("pk", flat=True)
    )

    for recipient in (
        human_users()
        .filter(pk__in=recipients, profile__comment_notifications=True)
        .exclude(pk=user.pk)
        .select_related("profile")
    ):
        send_notification(
            user,
            recipient=recipient,
            verb="has added a comment in",
            action_object=locale,
            target=entity,
            description=comment,
            category="comment",
        )
