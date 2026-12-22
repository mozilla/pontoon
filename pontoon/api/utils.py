from django.db.models import Exists, Q, QuerySet, Subquery
from django.http import Http404, HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.urls import reverse

from pontoon.base.models import (
    Entity,
    Locale,
    LocaleCodeHistory,
    Project,
    ProjectSlugHistory,
)


def _former_project_q(slug: str) -> Q:
    latest = (
        ProjectSlugHistory.objects.filter(old_slug=slug)
        .order_by("-created_at")
        .values("project")[:1]
    )
    return Q(pk=Subquery(latest)) & ~Q(Exists(Project.objects.filter(slug=slug)))


def _former_locale_q(code: str) -> Q:
    latest = (
        LocaleCodeHistory.objects.filter(old_code=code)
        .order_by("-created_at")
        .values("locale")[:1]
    )
    return Q(pk=Subquery(latest)) & ~Q(Exists(Locale.objects.filter(code=code)))


def former_project(queryset, slug: str) -> Project | None:
    """The project in `queryset` formerly known by `slug`, unless a project uses it now."""
    return queryset.filter(_former_project_q(slug)).first()


def former_locale(code: str) -> Locale | None:
    """The locale formerly known by `code`, unless a locale uses it now."""
    return Locale.objects.filter(_former_locale_q(code)).first()


def get_project_or_404(queryset, slug: str) -> Project:
    """Like `get_object_or_404`, also matching a former slug of the project."""
    try:
        return get_object_or_404(queryset, slug=slug)
    except Http404:
        if (project := former_project(queryset, slug)) is None:
            raise
        return project


def get_locale_or_404(code: str) -> Locale:
    """Like `get_object_or_404`, also matching a former code of the locale."""
    try:
        return Locale.objects.get(code=code)
    except Locale.DoesNotExist:
        if (locale := former_locale(code)) is None:
            raise Http404
        return locale


def locales_by_code(code: str) -> QuerySet[Locale]:
    """The locale with `code`, or else the locale formerly known by it, as a lazy queryset."""
    return Locale.objects.filter(Q(code=code) | _former_locale_q(code))


def get_entity_by_key(
    queryset: QuerySet[Entity], project_slug: str, path: str, key: str
) -> Entity:
    """
    The entity with `key` as any part of its key, preferring one that is not obsolete.

    Raises `Http404` if there is none, `Entity.MultipleObjectsReturned` if ambiguous.
    """
    matches = list(
        queryset.filter(
            resource__project__slug=project_slug,
            resource__path=path,
            key__overlap=[key],
        ).order_by("obsolete", "pk")[:2]
    )
    if not matches:
        raise Http404
    if len(matches) == 2 and matches[0].obsolete == matches[1].obsolete:
        raise Entity.MultipleObjectsReturned
    return matches[0]


def redirect_with_query(request, viewname: str, **kwargs) -> HttpResponseRedirect:
    """Redirect to a view, keeping the query string of the request."""
    url = reverse(viewname, kwargs=kwargs)
    if query := request.META.get("QUERY_STRING"):
        url = f"{url}?{query}"
    return HttpResponseRedirect(url)
