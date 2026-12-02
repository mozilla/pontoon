from os import makedirs
from os.path import join
from tempfile import TemporaryDirectory
from textwrap import dedent
from unittest.mock import Mock

import pytest

from moz.l10n.paths import L10nDiscoverPaths

from django.conf import settings
from django.utils import timezone

from pontoon.base.models import Entity, Project, Section, TranslatedResource
from pontoon.base.models.translation import Translation
from pontoon.sync.core.checkout import Checkout, Checkouts
from pontoon.sync.core.entities import sync_resources_from_repo
from pontoon.sync.core.paths import find_paths
from pontoon.sync.core.stats import update_stats
from pontoon.sync.tests.utils import build_file_tree
from pontoon.test.factories import (
    EntityFactory,
    LocaleFactory,
    ProjectFactory,
    RepositoryFactory,
    ResourceFactory,
    SectionFactory,
    TranslationFactory,
)


now = timezone.now()


def test_no_changes():
    assert sync_resources_from_repo(
        Mock(Project),
        {},
        Mock(Checkouts, source=Mock(Checkout, changed=[], removed=[], renamed=[])),
        Mock(L10nDiscoverPaths),
        now,
    ) == (0, set(), set(), False)


@pytest.mark.django_db
def test_resource_obsoletion():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-rm", locales=[locale], repositories=[repo]
        )
        res_a = ResourceFactory.create(project=project, path="a.ftl", format="fluent")
        res_b = ResourceFactory.create(project=project, path="b.po", format="gettext")
        res_c = ResourceFactory.create(project=project, path="c.ftl", format="fluent")
        entity_a = EntityFactory.create(resource=res_a, string="key = Window\n")
        entity_b = EntityFactory.create(resource=res_b, string="Close")
        entity_c = EntityFactory.create(resource=res_c, string="key = Hello\n")
        translation_a = TranslationFactory.create(
            entity=entity_a, locale=locale, string="key = Fenetre\n"
        )
        translation_b = TranslationFactory.create(
            entity=entity_b, locale=locale, string="Ferme"
        )
        translation_c = TranslationFactory.create(
            entity=entity_c, locale=locale, string="key = Bonjour\n"
        )

        # Filesystem setup
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"a.ftl": "", "b.pot": ""},
                "fr-Test": {"a.ftl": "", "b.po": "", "c.ftl": ""},
            },
        )

        # check TranslatedResource objects before resource obsoletion
        assert {
            translated.resource.path for translated in TranslatedResource.objects.all()
        } == {"a.ftl", "b.po", "c.ftl", "common", "playground"}

        # Paths setup for resource obsoletion
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=[],
            removed=[join("en-US", "c.ftl")],
            renamed=[],
        )
        paths = find_paths(project, Checkouts(mock_checkout, mock_checkout))

        # Test sync_resources_from_repo
        assert sync_resources_from_repo(
            project, locale_map, Checkouts(mock_checkout, mock_checkout), paths, now
        ) == (0, set(), {"c.ftl"}, False)
        assert {res.path: res.obsolete for res in project.resources.all()} == {
            "a.ftl": False,
            "b.po": False,
            "c.ftl": True,
        }
        assert {res.path for res in project.resources.current()} == {
            "a.ftl",
            "b.po",
        }
        assert not TranslatedResource.objects.filter(resource=res_c).exists()
        assert {
            translated.resource.path for translated in TranslatedResource.objects.all()
        } == {"a.ftl", "b.po", "common", "playground"}
        assert Entity.objects.filter(pk=entity_c.pk).exists()

        assert (
            Translation.objects.filter(
                pk__in=[translation_a.pk, translation_b.pk, translation_c.pk]
            ).count()
            == 3
        )


@pytest.mark.django_db
def test_resource_deobsoletion():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-add", locales=[locale], repositories=[repo]
        )
        ResourceFactory.create(project=project, path="a.ftl", format="fluent")
        ResourceFactory.create(project=project, path="b.po", format="gettext")
        res_c = ResourceFactory.create(
            project=project, path="c.ftl", format="fluent", obsolete=True
        )

        def obsolete_entity(string, **kwargs):
            return EntityFactory.create(
                resource=res_c,
                string=string,
                obsolete=True,
                date_obsoleted=now,
                section=None,
                **kwargs,
            )

        obsolete_entity("key-1 = Message 1\n")
        newest_key_1 = obsolete_entity("key-1 = Message 1\n", comment="Old comment")
        obsolete_entity("key-2 = Old message 2\n")
        obsolete_entity("key-3 = Message 3\n    .attr = Old attribute\n")
        obsolete_entity("key-4 = Message 4\n")

        # Filesystem setup
        c_ftl = dedent(
            """
            # New comment
            key-1 = Message 1
            key-2 = Message 2
            key-3 = Message 3
                .attr = New attribute
            key-5 = Message 5
            """
        )
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"a.ftl": "", "b.pot": "", "c.ftl": c_ftl},
                "fr-Test": {"a.ftl": "", "b.po": ""},
            },
        )

        # Paths setup
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=[join("en-US", "c.ftl")],
            removed=[],
            renamed=[],
        )
        paths = find_paths(project, Checkouts(mock_checkout, mock_checkout))

        # Test
        assert sync_resources_from_repo(
            project, locale_map, Checkouts(mock_checkout, mock_checkout), paths, now
        ) == (3, {"c.ftl"}, set(), True)

        res_c = project.resources.get(path="c.ftl")

        # resource de-obsoleted
        assert not res_c.obsolete

        # Entities with unchanged content are restored, others are created anew
        assert sorted(
            (ent.key[0], ent.obsolete) for ent in Entity.objects.filter(resource=res_c)
        ) == [
            ("key-1", False),
            ("key-1", True),
            ("key-2", False),
            ("key-2", True),
            ("key-3", False),
            ("key-3", True),
            ("key-4", True),
            ("key-5", False),
        ]

        newest_key_1.refresh_from_db()
        assert not newest_key_1.obsolete
        assert newest_key_1.date_obsoleted is None
        assert newest_key_1.section is not None
        assert newest_key_1.comment == "New comment"


@pytest.mark.django_db
def test_entity_deobsoletion():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-restore", locales=[locale], repositories=[repo]
        )
        res_a = ResourceFactory.create(project=project, path="a.ftl", format="fluent")
        res_c = ResourceFactory.create(project=project, path="c.ftl", format="fluent")
        current_key_1 = EntityFactory.create(
            resource=res_a,
            section=SectionFactory(resource=res_a, key=[]),
            string="key-1 = Message 1\n",
        )

        def obsolete_entity(resource, string, **kwargs):
            return EntityFactory.create(
                resource=resource,
                string=string,
                obsolete=True,
                date_obsoleted=now,
                section=None,
                **kwargs,
            )

        obsolete_entity(res_a, "key-1 = Message 1\n")
        obsolete_entity(res_a, "key-2 = Message 2\n")
        newest_key_2 = obsolete_entity(res_a, "key-2 = Message 2\n")
        obsolete_entity(res_a, "key-3 = Old message 3\n")
        obsolete_entity(res_a, "key-4 = Message 4\n")
        obsolete_entity(res_c, "key-5 = Message 5\n")

        # Filesystem setup
        a_ftl = dedent(
            """
            key-2 = Message 2
            key-1 = Message 1
            key-3 = Message 3
            key-5 = Message 5
            """
        )
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {
                    "a.ftl": a_ftl,
                    "c.ftl": "key-1 = Message 1\nkey-6 = Message 6\n",
                },
                "fr-Test": {"a.ftl": "", "c.ftl": ""},
            },
        )

        # Paths setup
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=[join("en-US", "a.ftl"), join("en-US", "c.ftl")],
            removed=[],
            renamed=[],
        )
        paths = find_paths(project, Checkouts(mock_checkout, mock_checkout))

        # Test
        assert sync_resources_from_repo(
            project, locale_map, Checkouts(mock_checkout, mock_checkout), paths, now
        ) == (4, {"a.ftl", "c.ftl"}, set(), True)

        assert sorted(
            (ent.resource.path, ent.key[0], ent.obsolete)
            for ent in Entity.objects.filter(resource__project=project)
        ) == [
            ("a.ftl", "key-1", False),
            ("a.ftl", "key-1", True),
            ("a.ftl", "key-2", False),
            ("a.ftl", "key-2", True),
            ("a.ftl", "key-3", False),
            ("a.ftl", "key-3", True),
            ("a.ftl", "key-4", True),
            ("a.ftl", "key-5", False),
            ("c.ftl", "key-1", False),
            ("c.ftl", "key-5", True),
            ("c.ftl", "key-6", False),
        ]
        current = Entity.objects.get(resource=res_a, key=["key-1"], obsolete=False)
        assert current.pk == current_key_1.pk

        newest_key_2.refresh_from_db()
        assert not newest_key_2.obsolete
        assert newest_key_2.date_obsoleted is None
        assert newest_key_2.section is not None
        assert newest_key_2.order == 0


@pytest.mark.django_db
def test_rename_resource():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-mv", locales=[locale], repositories=[repo]
        )
        ResourceFactory.create(project=project, path="a.ftl", format="fluent")
        ResourceFactory.create(project=project, path="b.po", format="gettext")
        res_c = ResourceFactory.create(project=project, path="c.ftl", format="fluent")

        # Filesystem setup
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"a.ftl": "", "b.pot": "", "d.ftl": ""},
                "fr-Test": {"a.ftl": "", "b.po": "", "c.ftl": ""},
            },
        )

        # Paths setup
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=[],
            removed=[],
            renamed=[(join("en-US", "c.ftl"), join("en-US", "d.ftl"))],
        )
        paths = find_paths(project, Checkouts(mock_checkout, mock_checkout))

        # Test
        assert sync_resources_from_repo(
            project, locale_map, Checkouts(mock_checkout, mock_checkout), paths, now
        ) == (0, {"d.ftl"}, set(), True)
        assert {res.path for res in project.resources.all()} == {
            "a.ftl",
            "b.po",
            "d.ftl",
        }
        res_c.refresh_from_db()
        assert res_c.path == "d.ftl"


@pytest.mark.django_db
def test_rename_resource_with_config():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-mv-config",
            configuration_file="l10n.toml",
            locales=[locale],
            repositories=[repo],
        )
        for path in ["en/a.ftl", "en/b.ftl", "en/c.ftl"]:
            ResourceFactory.create(project=project, path=path, format="fluent")

        # Filesystem setup
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en": {"c.ftl": ""},
                "src": {"a.ftl": "", "b.ftl": ""},
                "l10n.toml": dedent("""\
                    [[paths]]
                    reference = "src/*.ftl"
                    l10n = "{locale}/*.ftl"
                    """),
            },
        )

        # Paths setup
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=["l10n.toml"],
            removed=[],
            renamed=[("en/a.ftl", "src/a.ftl"), ("en/b.ftl", "src/b.ftl")],
            prev_commit=None,
        )
        checkouts = Checkouts(mock_checkout, mock_checkout)
        paths = find_paths(project, checkouts)

        # Test
        assert sync_resources_from_repo(project, locale_map, checkouts, paths, now) == (
            0,
            {"src/a.ftl", "src/b.ftl"},
            {"en/c.ftl"},
            False,
        )
        assert {res.path: res.obsolete for res in project.resources.all()} == {
            "src/a.ftl": False,
            "src/b.ftl": False,
            "en/c.ftl": True,
        }


@pytest.mark.django_db
def test_add_resource():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-add", locales=[locale], repositories=[repo]
        )
        ResourceFactory.create(project=project, path="a.ftl", format="fluent")
        ResourceFactory.create(project=project, path="b.po", format="gettext")

        # Filesystem setup
        c_ftl = dedent(
            """
            key-1 = Message 1
            key-2 = Message 2
            key-3 = Message 3
            """
        )
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"a.ftl": "", "b.pot": "", "c.ftl": c_ftl},
                "fr-Test": {"a.ftl": "", "b.po": ""},
            },
        )

        # Paths setup
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=[join("en-US", "c.ftl")],
            removed=[],
            renamed=[],
        )
        paths = find_paths(project, Checkouts(mock_checkout, mock_checkout))

        # Test
        assert sync_resources_from_repo(
            project, locale_map, Checkouts(mock_checkout, mock_checkout), paths, now
        ) == (3, {"c.ftl"}, set(), True)
        res_c = project.resources.get(path="c.ftl")
        TranslatedResource.objects.get(resource=res_c)
        section = Section.objects.get(resource=res_c)
        assert [
            (*ent.key, ent.section == section)
            for ent in Entity.objects.filter(resource=res_c).order_by("order")
        ] == [("key-1", True), ("key-2", True), ("key-3", True)]


@pytest.mark.django_db
def test_add_resource_with_comments():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-add-comments", locales=[locale], repositories=[repo]
        )

        # Filesystem setup: FTL file with a license header, a resource comment (###)
        # and a group comment (##).
        c_ftl = dedent(
            """\
            # This Source Code Form is subject to the terms of the Mozilla Public
            # License, v. 2.0.

            ### Resource-level comment for this file.

            ## Group comment for the first section.

            key-1 = Message 1
            key-2 = Message 2
            """
        )
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"c.ftl": c_ftl},
                "fr-Test": {},
            },
        )

        # Paths setup
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=[join("en-US", "c.ftl")],
            removed=[],
            renamed=[],
        )
        paths = find_paths(project, Checkouts(mock_checkout, mock_checkout))

        # Test
        assert sync_resources_from_repo(
            project, locale_map, Checkouts(mock_checkout, mock_checkout), paths, now
        ) == (2, {"c.ftl"}, set(), True)
        res_c = project.resources.get(path="c.ftl")
        assert res_c.comment == "Resource-level comment for this file."
        assert res_c.meta == [
            [
                "info",
                "This Source Code Form is subject to the terms of the Mozilla Public\n"
                "License, v. 2.0.",
            ]
        ]
        sections = list(res_c.sections.all())
        assert len(sections) == 1
        assert sections[0].comment == "Group comment for the first section."


@pytest.mark.django_db
def test_update_resource():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-up", locales=[locale], repositories=[repo], visibility="public"
        )
        res = {}
        for n in ("a", "b", "c"):
            res[n] = ResourceFactory.create(
                project=project, path=f"{n}.ftl", format="fluent", total_strings=3
            )
            section = SectionFactory(resource=res[n], key=[])
            for i in (1, 2, 3):
                entity = EntityFactory.create(
                    resource=res[n],
                    section=section,
                    key=[f"key-{n}-{i}"],
                    string=f"key-{n}-{i} = Message {i}\n",
                )
                TranslationFactory.create(
                    entity=entity,
                    locale=locale,
                    string=f"key-{n}-{i} = Translation {i}\n",
                    active=True,
                    approved=True,
                )

        # Filesystem setup
        c_ftl = dedent(
            """
            key-c-2 = Message 2
            key-c-4 = Message 4
            """
        )
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"a.ftl": "", "b.ftl": "", "c.ftl": c_ftl},
                "fr-Test": {"a.ftl": "", "b.ftl": ""},
            },
        )

        # Paths setup
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=[join("en-US", "c.ftl")],
            removed=[],
            renamed=[],
        )
        paths = find_paths(project, Checkouts(mock_checkout, mock_checkout))

        # Test sync
        assert sync_resources_from_repo(
            project, locale_map, Checkouts(mock_checkout, mock_checkout), paths, now
        ) == (1, {"c.ftl"}, set(), False)
        section = Section.objects.get(resource=res["c"])
        assert {
            (
                *ent.key,
                1 if ent.section == section else -1 if ent.section is None else 0,
                ent.obsolete,
            )
            for ent in Entity.objects.filter(resource=res["c"])
        } == {
            ("key-c-1", -1, True),
            ("key-c-2", 1, False),
            ("key-c-3", -1, True),
            ("key-c-4", 1, False),
        }

        # Test stats
        update_stats(project)
        project.refresh_from_db()
        assert (project.total_strings, project.approved_strings) == (8, 7)


@pytest.mark.django_db
def test_change_entities():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-change",
            locales=[locale],
            repositories=[repo],
            visibility="public",
        )
        res = ResourceFactory.create(
            project=project, path="res.ftl", format="fluent", total_strings=3
        )
        section = SectionFactory(resource=res, key=[])
        for i in (1, 2, 3):
            entity = EntityFactory.create(
                resource=res,
                section=section,
                key=[f"key-{i}"],
                string=f"key-{i} = Message {i}\n",
            )
            TranslationFactory.create(
                entity=entity,
                locale=locale,
                string=f"key-{i} = Translation {i}\n",
                active=True,
                approved=True,
            )

        # Filesystem setup
        res_ftl = dedent(
            """
            key-4 = New message 4
            key-5 = New message 5
            key-2 = Fixed message 2
            # New comment
            key-3 = Message 3
            key-1 = Message 1
            """
        )
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"res.ftl": res_ftl},
                "fr-Test": {"res.ftl": ""},
            },
        )

        # Paths setup
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=[join("en-US", "res.ftl")],
            removed=[],
            renamed=[],
        )
        paths = find_paths(project, Checkouts(mock_checkout, mock_checkout))

        # Test sync
        assert sync_resources_from_repo(
            project, locale_map, Checkouts(mock_checkout, mock_checkout), paths, now
        ) == (2, {"res.ftl"}, set(), False)
        assert {
            tuple(ent.key): (ent.order, ent.value, ent.section, ent.comment)
            for ent in Entity.objects.filter(resource=res)
        } == {
            ("key-4",): (0, ["New message 4"], section, ""),
            ("key-5",): (1, ["New message 5"], section, ""),
            ("key-2",): (2, ["Fixed message 2"], section, ""),
            ("key-3",): (3, ["Message 3"], section, "New comment"),
            ("key-1",): (4, ["Message 1"], section, ""),
        }

        # Test stats
        update_stats(project)
        project.refresh_from_db()
        assert (project.total_strings, project.approved_strings) == (5, 3)


@pytest.mark.django_db
def test_fluent_group_comment_change():
    with TemporaryDirectory() as root:
        # Database setup
        settings.MEDIA_ROOT = root
        locale = LocaleFactory.create(code="fr-Test")
        locale_map = {locale.code: locale}
        repo = RepositoryFactory(url="http://example.com/repo")
        project = ProjectFactory.create(
            name="test-gc", locales=[locale], repositories=[repo], visibility="public"
        )
        res = ResourceFactory.create(project=project, path="file.ftl", format="fluent")
        old_section = SectionFactory(resource=res, key=[], comment="Old comment")
        EntityFactory.create(
            resource=res,
            section=old_section,
            key=["key-1"],
            order=13,
            string="key-1 = Message 1\n",
        )
        EntityFactory.create(
            resource=res,
            section=old_section,
            key=["key-2"],
            string="key-2 = Message 2\n",
        )

        # Filesystem setup
        file_ftl = dedent(
            """
            ## New comment

            key-2 = Message 2
            key-3 = Message 3
            """
        )
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"file.ftl": file_ftl},
                "fr-Test": {"file.ftl": ""},
            },
        )

        # Paths setup
        mock_checkout = Mock(
            Checkout,
            path=repo.checkout_path,
            changed=[join("en-US", "file.ftl")],
            removed=[],
            renamed=[],
        )
        paths = find_paths(project, Checkouts(mock_checkout, mock_checkout))

        # Test sync
        assert sync_resources_from_repo(
            project, locale_map, Checkouts(mock_checkout, mock_checkout), paths, now
        ) == (1, {"file.ftl"}, set(), True)
        sections = Section.objects.filter(resource=res)
        assert len(sections) == 1
        assert sections[0].comment == "New comment"
        assert {
            tuple(ent.key): (
                ent.order,
                ent.section.comment if ent.section is not None else None,
                ent.obsolete,
            )
            for ent in Entity.objects.filter(resource=res)
        } == {
            ("key-1",): (13, None, True),
            ("key-2",): (0, "New comment", False),
            ("key-3",): (1, "New comment", False),
        }
