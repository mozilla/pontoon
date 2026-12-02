import logging
import re

from contextlib import contextmanager
from os import makedirs, remove
from os.path import isfile, join
from tempfile import TemporaryDirectory
from textwrap import dedent
from typing import cast
from unittest.mock import patch

import pytest

from django.conf import settings

from pontoon.base.models import (
    ChangedEntityLocale,
    Comment,
    Entity,
    Locale,
    ProjectLocale,
    Repository,
    TranslatedResource,
    Translation,
)
from pontoon.sync.models import Sync
from pontoon.sync.tasks import sync_project_task
from pontoon.sync.tests.test_checkouts import MockVersionControl
from pontoon.sync.tests.utils import build_file_tree
from pontoon.test.factories import (
    EntityFactory,
    LocaleFactory,
    ProjectFactory,
    ProjectLocaleFactory,
    RepositoryFactory,
    ResourceFactory,
    SectionFactory,
    TranslatedResourceFactory,
    TranslationFactory,
    UserFactory,
)


@contextmanager
def mock_setup(mock_vcs=None):
    if mock_vcs is None:
        mock_vcs = MockVersionControl()
    with (
        TemporaryDirectory() as root,
        patch("pontoon.sync.core.checkout.get_repo", return_value=mock_vcs),
        patch("pontoon.sync.core.translations_to_repo.get_repo", return_value=mock_vcs),
    ):
        settings.MEDIA_ROOT = root
        repo = cast(Repository, RepositoryFactory.create(url="http://example.com/repo"))
        locale = cast(Locale, LocaleFactory.create(code="de-Test", name="Test German"))
        yield repo, locale


@pytest.mark.django_db
def test_kitchen_sink():
    mock_vcs = MockVersionControl(changed=[join("en-US", "c.ftl")])
    with mock_setup(mock_vcs) as (_, locale_de):
        # Database setup
        locale_fr = LocaleFactory.create(code="fr-Test", name="Test French")
        repo_src = RepositoryFactory(
            url="http://example.com/src-repo", source_repo=True
        )
        repo_tgt = RepositoryFactory(url="http://example.com/tgt-repo")
        project = ProjectFactory.create(
            name="test-project",
            locales=[locale_de, locale_fr],
            repositories=[repo_src, repo_tgt],
        )
        ResourceFactory.create(project=project, path="a.ftl", format="fluent")
        ResourceFactory.create(project=project, path="b.po", format="gettext")
        res_c = ResourceFactory.create(project=project, path="c.ftl", format="fluent")
        section = SectionFactory.create(resource=res_c, key=[])
        for i in range(3):
            entity = EntityFactory.create(
                resource=res_c,
                section=section,
                key=[f"key-{i}"],
                value=[f"Message {i}"],
            )
            for locale in [locale_de, locale_fr]:
                TranslationFactory.create(
                    entity=entity,
                    locale=locale,
                    value=[f"New translation {locale.code[:2]} {i}"],
                    active=True,
                    approved=True,
                )

        # Filesystem setup
        src_root = repo_src.checkout_path
        c_ftl_src = dedent(
            """\
            key-0 = Message 0
            # New entry comment
            key-2 = Message 2
            key-3 = Message 3
                .attr = Attribute
            """
        )
        makedirs(src_root)
        build_file_tree(
            src_root,
            {"en-US": {"a.ftl": "", "b.pot": "", "c.ftl": c_ftl_src}},
        )

        tgt_root = repo_tgt.checkout_path
        c_ftl_de = dedent(
            """\
            key-0 = Translation de 0
            key-1 = Translation de 1
            key-2 = Translation de 2
            """
        )
        c_ftl_fr = dedent(
            """\
            key-0 = Translation fr 0
            key-1 = Translation fr 1
            """
        )
        makedirs(tgt_root)
        build_file_tree(
            tgt_root,
            {
                "de-Test": {"a.ftl": "", "b.po": "", "c.ftl": c_ftl_de},
                "fr-Test": {"a.ftl": "", "b.po": "", "c.ftl": c_ftl_fr},
            },
        )

        # Test
        assert len(ChangedEntityLocale.objects.filter(entity__resource=res_c)) == 6
        sync_project_task(project.pk)
        assert {
            tuple(e.key): (e.value, e.properties)
            for e in Entity.objects.filter(obsolete=False, resource__project=project)
        } == {
            ("key-0",): (["Message 0"], None),
            ("key-2",): (["Message 2"], None),
            ("key-3",): (["Message 3"], {"attr": ["Attribute"]}),
        }
        assert len(ChangedEntityLocale.objects.filter(entity__resource=res_c)) == 0
        with open(join(repo_tgt.checkout_path, "de-Test", "c.ftl")) as file:
            assert (
                file.read()
                == "key-0 = New translation de 0\n# New entry comment\nkey-2 = New translation de 2\n"
            )
        with open(join(repo_tgt.checkout_path, "fr-Test", "c.ftl")) as file:
            assert (
                file.read()
                == "key-0 = New translation fr 0\n# New entry comment\nkey-2 = New translation fr 2\n"
            )
        commit_msg: str = mock_vcs._calls[4][1][1]
        assert mock_vcs._calls == [
            ("update", ("http://example.com/src-repo", src_root, "", False)),
            ("revision", (src_root,)),
            ("update", ("http://example.com/tgt-repo", tgt_root, "", False)),
            ("revision", (tgt_root,)),
            (
                "commit",
                (
                    tgt_root,
                    commit_msg,
                    f"{settings.VCS_SYNC_NAME} <{settings.VCS_SYNC_EMAIL}>",
                    "",
                    "http://example.com/tgt-repo",
                ),
            ),
            ("revision", (tgt_root,)),
        ]
        assert re.fullmatch(
            dedent(
                r"""
                Pontoon/test-project: Update Test (German|French) \((de|fr)-Test\), Test (German|French) \((de|fr)-Test\)

                Co-authored-by: user\d+ \((de|fr)-Test\) <user\d+@example.com>
                Co-authored-by: user\d+ \((de|fr)-Test\) <user\d+@example.com>
                Co-authored-by: user\d+ \((de|fr)-Test\) <user\d+@example.com>
                Co-authored-by: user\d+ \((de|fr)-Test\) <user\d+@example.com>
                """
            ).strip(),
            commit_msg,
        )
        assert TranslatedResource.objects.filter(resource__project=project).count() == 6
        assert Sync.objects.get(project=project).status == Sync.Status.DONE


@pytest.mark.django_db
def test_add_resources():
    with mock_setup() as (repo, locale):
        # Database setup
        project = ProjectFactory.create(
            name="add-resources", locales=[locale], repositories=[repo]
        )

        # Filesystem setup
        makedirs(repo.checkout_path)
        file_pot = dedent("""
            #
            msgid ""
            msgstr ""

            msgid "source"
            msgstr "source"
        """)
        file_xliff = dedent("""\
            <xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
              <file original="file.txt" source-language="en-US" target-language="en-US" datatype="plaintext">
                <body>
                  <trans-unit id="key">
                    <source>source</source>
                    <target>source</target>
                  </trans-unit>
                </body>
              </file>
            </xliff>
        """)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {
                    "file.ftl": "key = Message\n",
                    "file.pot": file_pot,
                    "file.xliff": file_xliff,
                },
                "de-Test": {},
            },
        )

        # Sync with no translations
        sync_project_task(project.pk)

        # Test that entities are generated, translations are not, and FTL & XLIFF are localizable
        assert {
            (ent.resource.path, *ent.key)
            for ent in Entity.objects.filter(resource__project=project)
        } == {
            ("file.ftl", "key"),
            ("file.po", "source"),
            ("file.xliff", "file.txt", "key"),
        }
        assert (
            Translation.objects.filter(entity__resource__project=project).count() == 0
        )
        assert {
            (tr.resource.path, tr.locale.code)
            for tr in TranslatedResource.objects.filter(resource__project=project)
        } == {
            ("file.ftl", "de-Test"),
            ("file.po", "de-Test"),
            ("file.xliff", "de-Test"),
        }

        # Add an XLIFF translation
        TranslationFactory.create(
            entity=Entity.objects.get(
                resource__project=project, resource__path="file.xliff"
            ),
            locale=locale,
            value=["xliff translation"],
            active=True,
            approved=True,
        )
        sync_project_task(project.pk)

        # Test that gettext is not written, while XLIFF is
        tgt_po_path = join(repo.checkout_path, "de-Test", "file.po")
        tgt_xliff_path = join(repo.checkout_path, "de-Test", "file.xliff")
        assert not isfile(tgt_po_path)
        with open(tgt_xliff_path) as file:
            assert file.read() == dedent("""\
                <?xml version="1.0" encoding="utf-8"?>
                <xliff xmlns="urn:oasis:names:tc:xliff:document:1.2" version="1.2">
                  <file original="file.txt" source-language="en-US" target-language="de-Test" datatype="plaintext">
                    <body>
                      <trans-unit id="key">
                        <source>source</source>
                        <target>xliff translation</target>
                      </trans-unit>
                    </body>
                  </file>
                </xliff>
            """)

        # Add an empty target gettext file
        with open(tgt_po_path, "x") as file:
            file.write("\n")
        sync_project_task(project.pk)

        # Test that the gettext file is now localizable
        assert {
            (tr.resource.path, tr.locale.code)
            for tr in TranslatedResource.objects.filter(resource__project=project)
        } == {
            ("file.ftl", "de-Test"),
            ("file.po", "de-Test"),
            ("file.xliff", "de-Test"),
        }
        with open(tgt_po_path) as file:
            assert file.read() == dedent("""\
                #
                msgid ""
                msgstr ""
                "Language: de_Test\\n"
                "Plural-Forms: nplurals=1; plural=0;\\n"
                "Generated-By: Pontoon\\n"

                msgid "source"
                msgstr ""
            """)


@pytest.mark.django_db
def test_xliff_html_translation():
    with mock_setup() as (repo, locale):
        project = ProjectFactory.create(
            name="xliff-html", locales=[locale], repositories=[repo]
        )

        makedirs(repo.checkout_path)
        file_xliff = dedent("""\
            <xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
              <file original="file.txt" source-language="en" datatype="plaintext">
                <body>
                  <trans-unit id="key">
                    <source>Hello &lt;b&gt;world&lt;/b&gt;!</source>
                    <target>Hello &lt;b&gt;world&lt;/b&gt;!</target>
                  </trans-unit>
                </body>
              </file>
            </xliff>
        """)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"file.xliff": file_xliff},
                "de-Test": {},
            },
        )

        # Sync to generate entities.
        sync_project_task(project.pk)

        # Add a translation for each resource.
        TranslationFactory.create(
            entity=Entity.objects.get(resource__project=project),
            locale=locale,
            value=["translation: Hello <b>world</b>!"],
            active=True,
            approved=True,
        )
        sync_project_task(project.pk)

        with open(join(repo.checkout_path, "de-Test", "file.xliff")) as file:
            assert file.read() == dedent("""\
                <?xml version="1.0" encoding="utf-8"?>
                <xliff xmlns="urn:oasis:names:tc:xliff:document:1.2" version="1.2">
                  <file original="file.txt" source-language="en" datatype="plaintext" target-language="de-Test">
                    <body>
                      <trans-unit id="key">
                        <source>Hello &lt;b&gt;world&lt;/b&gt;!</source>
                        <target>translation: Hello &lt;b&gt;world&lt;/b&gt;!</target>
                      </trans-unit>
                    </body>
                  </file>
                </xliff>
                """)


@pytest.mark.django_db
def test_xliff_target_language():
    """The iOS locale remapping (e.g. sv-SE -> sv) must only be applied to
    Xcode XLIFF projects, not to other XLIFF projects like the Mozilla VPN
    client. See https://github.com/mozilla/pontoon/issues/4237.
    """
    with mock_setup() as (repo, _):
        # Database setup: a locale that is part of `ios_locale_map`.
        locale, _ = Locale.objects.get_or_create(
            code="sv-SE", defaults={"name": "Swedish"}
        )
        project = ProjectFactory.create(
            name="xliff-target-language", locales=[locale], repositories=[repo]
        )

        # Filesystem setup: a plain XLIFF file and an Xcode-generated one.
        makedirs(repo.checkout_path)
        plain_xliff = dedent("""\
            <xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
              <file original="file.txt" source-language="en" target-language="en" datatype="plaintext">
                <body>
                  <trans-unit id="key">
                    <source>source</source>
                    <target>source</target>
                  </trans-unit>
                </body>
              </file>
            </xliff>
        """)
        xcode_xliff = dedent("""\
            <xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
              <file original="file.txt" source-language="en" target-language="en" datatype="plaintext">
                <header>
                  <tool tool-id="com.apple.dt.xcode" tool-name="Xcode"/>
                </header>
                <body>
                  <trans-unit id="key">
                    <source>source</source>
                    <target>source</target>
                  </trans-unit>
                </body>
              </file>
            </xliff>
        """)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {
                    "plain.xliff": plain_xliff,
                    "xcode.xliff": xcode_xliff,
                },
                "sv-SE": {},
            },
        )

        # Sync to generate entities.
        sync_project_task(project.pk)

        # Add a translation for each resource.
        for path in ("plain.xliff", "xcode.xliff"):
            TranslationFactory.create(
                entity=Entity.objects.get(
                    resource__project=project, resource__path=path
                ),
                locale=locale,
                value=["translation"],
                active=True,
                approved=True,
            )
        sync_project_task(project.pk)

        # The plain XLIFF keeps the locale code as-is.
        with open(join(repo.checkout_path, "sv-SE", "plain.xliff")) as file:
            assert 'target-language="sv-SE"' in file.read()

        # The Xcode XLIFF gets the iOS remapping (sv-SE -> sv).
        with open(join(repo.checkout_path, "sv-SE", "xcode.xliff")) as file:
            assert 'target-language="sv"' in file.read()


@pytest.mark.django_db
def test_translation_before_source():
    mock_vcs = MockVersionControl(changed=[join("de-Test", "a.ftl")])
    with mock_setup(mock_vcs) as (repo, locale):
        # Database setup
        project = ProjectFactory.create(
            name="trans-before-source", locales=[locale], repositories=[repo]
        )
        res_a = ResourceFactory.create(project=project, path="a.ftl", format="fluent")
        TranslationFactory.create(
            entity=EntityFactory.create(
                resource=res_a, key=["a0"], value=["Message 0"]
            ),
            locale=locale,
            value=["Translation 0"],
            active=True,
            approved=True,
        )

        res_b = ResourceFactory.create(project=project, path="b.ftl", format="fluent")
        TranslationFactory.create(
            entity=EntityFactory.create(
                resource=res_b, key=["b0"], value=["Message 0"]
            ),
            locale=locale,
            value=["Translation 0"],
            active=True,
            approved=True,
        )

        ChangedEntityLocale.objects.filter(entity__resource__project=project).delete()

        # Filesystem setup
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {
                    "a.ftl": "a0 = Message 0\n",
                    "b.ftl": "b0 = Message 0\n",
                },
                "de-Test": {
                    "a.ftl": ("a0 = New translation 0\na1 = New translation 1\n"),
                    "b.ftl": "b0 = Translation 0\n",
                },
            },
        )

        sync_project_task(project.pk)

        # Test -- New a0 translation is picked up, added a1 is dropped
        with open(join(repo.checkout_path, "de-Test", "a.ftl")) as file:
            assert file.read() == "a0 = New translation 0\n"


@pytest.mark.django_db
def test_android():
    with mock_setup() as (repo, locale):
        # Database setup
        project = ProjectFactory.create(
            name="test-android", locales=[locale], repositories=[repo]
        )
        res = ResourceFactory.create(
            project=project, path="strings.xml", format="android"
        )

        entity = EntityFactory.create(
            resource=res, key=["quotes"], value=["Prev quotes"]
        )
        TranslationFactory.create(
            entity=entity,
            locale=locale,
            value=["'Hello' \"translation\""],
            active=True,
            approved=True,
        )

        entity = EntityFactory.create(
            resource=res, key=["newline"], value=["Prev newline"]
        )
        TranslationFactory.create(
            entity=entity,
            locale=locale,
            value=["translated escaped \n newlines"],
            active=True,
            approved=True,
        )

        # Filesystem setup
        src_xml = """<?xml version="1.0" ?>
            <resources xmlns:xliff="urn:oasis:names:tc:xliff:document:1.2">
                <string name="quotes">\\'Hello\\' \\"source\\"</string>
                <string name="newline">literal \n escaped \\n newlines</string>
            </resources>"""
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {"en-US": {"strings.xml": src_xml}, "de-Test": {}},
        )

        # Test
        sync_project_task(project.pk)
        assert {ent.string for ent in Entity.objects.filter(resource=res)} == {
            "'Hello' \"source\"",
            "literal escaped \n newlines",
        }
        with open(join(repo.checkout_path, "de-Test", "strings.xml")) as file:
            assert file.read() == dedent("""\
                <?xml version="1.0" encoding="utf-8"?>
                <resources>
                  <string name="quotes">\\'Hello\\' \\"translation\\"</string>
                  <string name="newline">translated escaped \\n newlines</string>
                </resources>
                """)


@pytest.mark.django_db
def test_gettext_fuzzy():
    mock_vcs = MockVersionControl(
        changed=[join("en-US", "res.pot"), join("de-test", "res.po")]
    )
    with mock_setup(mock_vcs) as (repo, locale):
        # Database setup
        project = ProjectFactory.create(
            name="test-write-fuzzy", locales=[locale], repositories=[repo]
        )
        res = ResourceFactory.create(project=project, path="res.po", format="gettext")
        TranslatedResourceFactory.create(locale=locale, resource=res)
        for i in range(5):
            string = f"Message {i}\n"
            fuzzy = i < 3
            entity = EntityFactory.create(
                resource=res, key=[f"key-{i}"], value=[string]
            )
            TranslationFactory.create(
                entity=entity,
                locale=locale,
                value=[string.replace("Message", "Fuzzy" if fuzzy else "Translation")],
                active=True,
                approved=not fuzzy,
                fuzzy=fuzzy,
            )
        ChangedEntityLocale.objects.filter(entity__resource__project=project).delete()

        # Filesystem setup
        res_src = dedent(
            """
            #, fuzzy
            msgid "key-0"
            msgstr ""

            #, fuzzy
            msgid "key-1"
            msgstr ""

            msgid "key-2"
            msgstr ""

            msgid "key-3"
            msgstr ""

            #, fuzzy
            msgid "key-4"
            msgstr ""
            """
        )
        res_tgt = dedent(
            """
            #, fuzzy
            msgid "key-0"
            msgstr "Fuzzy 0"

            #, fuzzy
            msgid "key-1"
            msgstr "Fuzzy Changed 1"

            msgid "key-2"
            msgstr "Not Fuzzy 2"

            msgid "key-3"
            msgstr "Translation 3"

            #, fuzzy
            msgid "key-4"
            msgstr "Made Fuzzy 4"
            """
        )
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {"en-US": {"res.pot": res_src}, "de-Test": {"res.po": res_tgt}},
        )

        sync_project_task(project.pk)

        # Test
        trans = Translation.objects.filter(
            entity__resource=res, locale=locale, active=True
        ).values_list("string", flat=True)
        assert set(trans) == {
            "Fuzzy 0",
            "Fuzzy Changed 1",
            "Not Fuzzy 2",
            "Translation 3",
            "Made Fuzzy 4",
        }
        assert set(trans.filter(fuzzy=True)) == {
            "Fuzzy 0",
            "Fuzzy Changed 1",
            "Made Fuzzy 4",
        }
        assert set(trans.filter(approved=True)) == {
            "Not Fuzzy 2",
            "Translation 3",
        }
        with open(join(repo.checkout_path, "de-Test", "res.po")) as file:
            assert re.sub(r'^".*"\n', "", file.read(), flags=re.MULTILINE) == dedent(
                """\
                #
                msgid ""
                msgstr ""

                #, fuzzy
                msgid "key-0"
                msgstr "Fuzzy 0"

                #, fuzzy
                msgid "key-1"
                msgstr "Fuzzy Changed 1"

                msgid "key-2"
                msgstr "Not Fuzzy 2"

                msgid "key-3"
                msgstr "Translation 3"

                #, fuzzy
                msgid "key-4"
                msgstr "Made Fuzzy 4"
                """
            )


@pytest.mark.django_db
def test_plain_json(caplog):
    with mock_setup() as (repo, locale):
        # Database setup
        project = ProjectFactory.create(
            name="test-plain-json", locales=[locale], repositories=[repo]
        )
        res = ResourceFactory.create(
            project=project, path="old-file.json", format="plain_json"
        )
        section = SectionFactory.create(resource=res, key=[])
        entity = EntityFactory.create(
            resource=res, section=section, key=["o1"], value=["Entity 1"]
        )
        TranslationFactory.create(
            entity=entity,
            locale=locale,
            value=["Translation 1"],
            active=True,
            approved=True,
        )

        # Filesystem setup
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {
                    "bad-file.json": '{ "b1": "Entity 1", "b2": "Entity 2", }',  # trailing comma
                    "new-file.json": '{ "n1": "Entity 1", "n2": "Entity 2" }',
                    "old-file.json": '{ "o1": "Entity 1", "o2": "Entity 2" }',
                },
                "de-Test": {
                    "new-file.json": '{ "n1": "Entity 1", "n2": "Entity 2" }',
                    "old-file.json": "{}",
                },
            },
        )

        # Test
        with caplog.at_level(logging.ERROR, logger="pontoon.sync.core.entities"):
            sync_project_task(project.pk)
        assert "Resource format detection failed" in caplog.text
        with open(join(repo.checkout_path, "de-Test", "old-file.json")) as file:
            assert file.read() == dedent("""\
            {
              "o1": "Translation 1"
            }
            """)
        assert {
            (ent.resource.path, ent.resource.format, *ent.key)
            for ent in Entity.objects.filter(resource__project=project)
        } == {
            ("new-file.json", "plain_json", "n1"),
            ("new-file.json", "plain_json", "n2"),
            ("old-file.json", "plain_json", "o1"),
            ("old-file.json", "plain_json", "o2"),
        }


@pytest.mark.django_db
def test_unsupported_formats(caplog):
    with mock_setup() as (repo, locale):
        project = ProjectFactory.create(
            name="test-unsupported-formats", locales=[locale], repositories=[repo]
        )

        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {
                    "file.inc": "#define inc unsupported\n",
                    "file.json": '{ "json": "valid src" }',
                    "file.lang": "",
                },
                "de-Test": {},
            },
        )

        with caplog.at_level(logging.ERROR, logger="pontoon.sync.core.entities"):
            sync_project_task(project.pk)
        log_lines = caplog.text.strip().split("\n")
        bad_inc_error = next(msg for msg in log_lines if ":file.inc]" in msg)
        assert "Skipping resource with unsupported format: inc" in bad_inc_error
        bad_lang_error = next(msg for msg in log_lines if ":file.lang]" in msg)
        assert "Resource format detection failed" in bad_lang_error
        assert len(log_lines) == 2
        assert {
            (ent.resource.path, ent.resource.format, *ent.key)
            for ent in Entity.objects.filter(resource__project=project)
        } == {("file.json", "plain_json", "json")}


@pytest.mark.django_db
def test_webext():
    with mock_setup() as (repo, locale):
        # Database setup
        project = ProjectFactory.create(
            name="test-webext",
            locales=[locale],
            repositories=[repo],
        )
        res = ResourceFactory.create(
            project=project, path="messages.json", format="android"
        )

        entity = EntityFactory.create(resource=res, key=["plain"], value=["Entity"])
        TranslationFactory.create(
            entity=entity,
            locale=locale,
            value=["Translation"],
            active=True,
            approved=True,
        )

        entity = EntityFactory.create(
            resource=res,
            key=["number"],
            value=["Entity for ", {"$": "arg1", "attr": {"source": "$1"}}],
        )
        TranslationFactory.create(
            entity=entity,
            locale=locale,
            value=["Translation for ", {"$": "arg1", "attr": {"source": "$1"}}],
            active=True,
            approved=True,
        )

        entity = EntityFactory.create(
            resource=res,
            key=["name"],
            value={
                "decl": {
                    "ORIGIN": {
                        "$": "arg1",
                        "attr": {"source": "$1", "example": "developer.mozilla.org"},
                    }
                },
                "msg": ["Entity for ", {"$": "ORIGIN", "attr": {"source": "ORIGIN"}}],
            },
        )
        TranslationFactory.create(
            entity=entity,
            locale=locale,
            value={
                "decl": {
                    "ORIGIN": {
                        "$": "arg1",
                        "attr": {"source": "$1", "example": "developer.mozilla.org"},
                    }
                },
                "msg": [
                    "Translation for ",
                    {"$": "ORIGIN", "attr": {"source": "ORIGIN"}},
                ],
            },
            active=True,
            approved=True,
        )

        # Filesystem setup
        src_messages_json = dedent("""\
          {
            "plain": { "message": "Entity" },
            "number": { "message": "Entity for $1" },
            "name": {
              "message": "Entity for $ORIGIN$",
              "placeholders": {
                "origin": {
                  "content": "$1",
                  "example": "developer.mozilla.org"
                }
              }
            }
          }""")
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"messages.json": src_messages_json},
                "de-Test": {"messages.json": "{}"},
            },
        )

        # Test
        sync_project_task(project.pk)
        with open(join(repo.checkout_path, "de-Test", "messages.json")) as file:
            assert file.read() == dedent("""\
            {
              "plain": {
                "message": "Translation"
              },
              "number": {
                "message": "Translation for $1"
              },
              "name": {
                "message": "Translation for $ORIGIN$",
                "placeholders": {
                  "ORIGIN": {
                    "content": "$1",
                    "example": "developer.mozilla.org"
                  }
                }
              }
            }
            """)


@pytest.mark.django_db
def test_add_project_locale():
    mock_vcs = MockVersionControl(changed=[])
    with mock_setup(mock_vcs) as (repo, locale_de):
        # Database setup
        project = ProjectFactory.create(
            name="test-mod-locale",
            locales=[locale_de],
            repositories=[repo],
            system_project=False,
        )

        # Filesystem setup
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"messages.json": '{ "key": { "message": "Entity" } }'},
                "de-Test": {"messages.json": "{}"},
            },
        )

        # First sync...
        sync_project_task(project.pk)

        # Then add a project-locale...
        locale_fr = LocaleFactory.create(code="fr-Test", name="Test French")
        ProjectLocaleFactory.create(project=project, locale=locale_fr)

        # After which the next sync should update the new locale's translated resources.
        sync_project_task(project.pk)

        assert {
            tr.locale.code: tr.total_strings
            for tr in TranslatedResource.objects.filter(resource__project=project)
        } == {"fr-Test": 1, "de-Test": 1}


@pytest.mark.django_db
def test_locales_from_repo():
    mock_vcs = MockVersionControl(changed=[])
    with mock_setup(mock_vcs) as (repo, _):
        LocaleFactory.create(code="fr-Test", name="Test French")

        # Database setup
        project = ProjectFactory.create(
            name="test-repo-locales",
            locales=[],
            repositories=[repo],
            set_locales_from_repo=True,
            system_project=False,
        )

        # Filesystem setup
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en-US": {"messages.json": '{ "key": { "message": "Entity" } }'},
                "de-Test": {"messages.json": "{}"},
                "fr-Test": {"messages.json": "{}"},
            },
        )

        sync_project_task(project.pk)

        assert {
            pl.locale.code for pl in ProjectLocale.objects.filter(project=project)
        } == {"de-Test", "fr-Test"}
        assert {
            tr.locale.code: tr.total_strings
            for tr in TranslatedResource.objects.filter(resource__project=project)
        } == {"fr-Test": 1, "de-Test": 1}


@pytest.mark.django_db
def test_locales_from_config():
    mock_vcs = MockVersionControl(changed=[])
    with mock_setup(mock_vcs) as (repo, _):
        LocaleFactory.create(code="fr-Test", name="Test French")

        # Database setup
        project = ProjectFactory.create(
            name="test-config-locales",
            configuration_file="l10n.toml",
            locales=[],
            repositories=[repo],
            set_locales_from_repo=True,
            system_project=False,
        )

        # Filesystem setup
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "foo": {"en": {"messages.json": '{ "key": { "message": "Entity" } }'}},
                "l10n.toml": dedent("""\
                    locales = ["de-Test", "fr-Test"]
                    [[paths]]
                        reference = "foo/en/**"
                        l10n = "foo/{locale}/**"
                    """),
            },
        )

        sync_project_task(project.pk)

        assert {
            pl.locale.code for pl in ProjectLocale.objects.filter(project=project)
        } == {"de-Test", "fr-Test"}
        assert {
            tr.locale.code: tr.total_strings
            for tr in TranslatedResource.objects.filter(resource__project=project)
        } == {"fr-Test": 1, "de-Test": 1}


@pytest.mark.django_db
def test_config_changes(caplog):
    mock_vcs = MockVersionControl(changed=["l10n.toml"])
    with mock_setup(mock_vcs) as (repo, locale):
        # Database setup
        project = ProjectFactory.create(
            name="test-config-changes",
            configuration_file="l10n.toml",
            locales=[locale],
            repositories=[repo],
            system_project=False,
        )

        # Filesystem setup
        config_a = '[[paths]]\nreference = "en/a.ftl"\nl10n = "{locale}/a.ftl"\n'
        config_all = '[[paths]]\nreference = "en/*.ftl"\nl10n = "{locale}/*.ftl"\n'
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en": {"a.ftl": "a = A\n", "b.ftl": "b = B\n"},
                "de-Test": {"a.ftl": "a = A de\n", "b.ftl": "b = B de\n"},
                "l10n.toml": config_a,
            },
        )

        def sync_with_config(config: str) -> dict[str, int]:
            config_path = join(repo.checkout_path, "l10n.toml")
            with open(config_path) as file:
                mock_vcs.files_at_last_sync["l10n.toml"] = file.read()
            with open(config_path, "w") as file:
                file.write(config)
            sync_project_task(project.pk)
            return {
                tr.resource.path: tr.approved_strings
                for tr in TranslatedResource.objects.filter(resource__project=project)
            }

        assert sync_with_config(config_a) == {"en/a.ftl": 1}

        # Adding en/b.ftl imports it with its translation
        assert sync_with_config(config_all) == {"en/a.ftl": 1, "en/b.ftl": 1}

        # Removing en/b.ftl from configuration obsoletes it
        assert sync_with_config(config_a) == {"en/a.ftl": 1}
        entity_b = Entity.objects.get(
            resource__project=project, resource__path="en/b.ftl"
        )
        assert entity_b.obsolete and entity_b.resource.obsolete
        assert "Invalid resource path" not in caplog.text
        assert Sync.objects.filter(project=project).latest("pk").status == (
            Sync.Status.DONE
        )

        # Adding it back restores it
        assert sync_with_config(config_all) == {"en/a.ftl": 1, "en/b.ftl": 1}
        with open(join(repo.checkout_path, "de-Test", "b.ftl")) as file:
            assert file.read() == "b = B de\n"

        build_file_tree(
            repo.checkout_path,
            {"l10n": {"de-Test": {"a.ftl": "a = A de v2\n", "b.ftl": "b = B de\n"}}},
        )
        config_moved = config_all.replace('"{locale}/', '"l10n/{locale}/')
        assert sync_with_config(config_moved) == {"en/a.ftl": 1, "en/b.ftl": 1}
        translation_a = Translation.objects.get(
            entity__resource__project=project, entity__key=["a"], active=True
        )
        assert translation_a.string == "a = A de v2\n"

        sync_with_config(config_all.replace('"en/*.ftl"', '"en/*.flt"'))
        assert not project.resources.filter(obsolete=True).exists()
        assert "Not removing 2 of 2 source files" in caplog.text


@pytest.mark.django_db
def test_config_adds_path_locales():
    mock_vcs = MockVersionControl(changed=["l10n.toml"])
    with mock_setup(mock_vcs) as (repo, locale_de):
        locale_fr = LocaleFactory.create(code="fr-Test", name="Test French")
        locale_es = LocaleFactory.create(code="es-Test", name="Test Spanish")

        # Database setup
        project = ProjectFactory.create(
            name="test-config-path-locales",
            configuration_file="l10n.toml",
            locales=[locale_de, locale_fr, locale_es],
            repositories=[repo],
            system_project=False,
        )

        # Filesystem setup
        config_de = dedent("""\
            [[paths]]
                reference = "en/a.ftl"
                l10n = "{locale}/a.ftl"
                locales = ["de-Test"]
            """)
        config_all = config_de.replace(
            '["de-Test"]', '["de-Test", "es-Test", "fr-Test"]'
        )
        makedirs(repo.checkout_path)
        build_file_tree(
            repo.checkout_path,
            {
                "en": {"a.ftl": "a = A\n"},
                "de-Test": {"a.ftl": "a = A de\n"},
                "fr-Test": {"a.ftl": "a = A fr\n"},
                "l10n.toml": config_de,
            },
        )

        def sync_with_config(config: str) -> dict[str, tuple[int, int]]:
            config_path = join(repo.checkout_path, "l10n.toml")
            with open(config_path) as file:
                mock_vcs.files_at_last_sync["l10n.toml"] = file.read()
            with open(config_path, "w") as file:
                file.write(config)
            sync_project_task(project.pk)
            return {
                tr.locale.code: (tr.total_strings, tr.approved_strings)
                for tr in TranslatedResource.objects.filter(resource__project=project)
            }

        assert sync_with_config(config_de) == {"de-Test": (1, 1)}
        # Files for locales not configured for a path are still read when changed,
        # so fr-Test's translation is imported here (the initial sync reads all files).
        assert Translation.objects.filter(
            entity__resource__project=project, locale=locale_fr, approved=True
        ).exists()

        # Adding locales to an existing path in the configuration only adds
        # translated resources, which still need their stats calculated.
        assert sync_with_config(config_all) == {
            "de-Test": (1, 1),
            "es-Test": (1, 0),
            "fr-Test": (1, 1),
        }


@pytest.mark.parametrize("removal", ["config", "repo", "strings"])
@pytest.mark.django_db
def test_restore_entities(removal):
    mock_vcs = MockVersionControl(changed=[])
    with mock_setup(mock_vcs) as (repo, locale):
        # Database setup
        project = ProjectFactory.create(
            name=f"test-restore-{removal}",
            configuration_file="l10n.toml",
            locales=[locale],
            repositories=[repo],
            system_project=False,
        )

        # Filesystem setup
        root = repo.checkout_path
        config_a = '[[paths]]\nreference = "en/a.ftl"\nl10n = "{locale}/a.ftl"\n'
        config_ab = (
            config_a + '[[paths]]\nreference = "en/b.ftl"\nl10n = "{locale}/b.ftl"\n'
        )
        makedirs(root)
        build_file_tree(
            root,
            {
                "en": {"a.ftl": "a = A\n", "b.ftl": "b = B\nc = C\n"},
                "de-Test": {"a.ftl": "a = A de\n", "b.ftl": "b = B de\n"},
                "l10n.toml": config_ab,
            },
        )
        sync_project_task(project.pk)

        translator = UserFactory.create()
        entity_b = Entity.objects.get(resource__project=project, key=["b"])
        entity_c = Entity.objects.get(resource__project=project, key=["c"])
        Translation.objects.filter(entity=entity_b).update(user=translator)
        suggestion = TranslationFactory.create(
            entity=entity_b, locale=locale, user=translator, string="b = Suggestion\n"
        )
        comment = Comment.objects.create(
            author=translator, entity=entity_b, locale=locale, content="Note"
        )

        # Remove en/b.ftl, or only its strings
        if removal == "config":
            mock_vcs.files_at_last_sync["l10n.toml"] = config_ab
            with open(join(root, "l10n.toml"), "w") as file:
                file.write(config_a)
            mock_vcs.set_changes(changed=["l10n.toml"])
        elif removal == "repo":
            remove(join(root, "en", "b.ftl"))
            mock_vcs.set_changes(removed=[join("en", "b.ftl")])
        else:
            with open(join(root, "en", "b.ftl"), "w") as file:
                file.write("")
            mock_vcs.set_changes(changed=[join("en", "b.ftl")])
        sync_project_task(project.pk)
        entity_b.refresh_from_db()
        assert entity_b.obsolete
        res_b = project.resources.get(path="en/b.ftl")
        assert res_b.obsolete == (removal != "strings")

        de_b_ftl = join(root, "de-Test", "b.ftl")
        if removal == "repo":
            assert not isfile(de_b_ftl)
        else:
            with open(de_b_ftl) as file:
                assert file.read() == ("b = B de\n" if removal == "config" else "")

        # Bring en/b.ftl back
        if removal == "config":
            mock_vcs.files_at_last_sync["l10n.toml"] = config_a
            with open(join(root, "l10n.toml"), "w") as file:
                file.write(config_ab)
            changed = ["l10n.toml"]
        else:
            changed = [join("en", "b.ftl")]
        with open(join(root, "en", "b.ftl"), "w") as file:
            file.write("b = B\nc = C\nd = D\n")
        mock_vcs.set_changes(changed=changed)
        sync_project_task(project.pk)

        # Check that d is new
        assert sorted(
            (ent.key[0], ent.pk in (entity_b.pk, entity_c.pk))
            for ent in Entity.objects.filter(
                resource__project=project, resource__path="en/b.ftl", obsolete=False
            )
        ) == [("b", True), ("c", True), ("d", False)]
        approved_b = Translation.objects.get(entity=entity_b, approved=True)
        assert approved_b.user == translator
        suggestion.refresh_from_db()
        assert not suggestion.rejected
        comment.refresh_from_db()
        assert comment.entity_id == entity_b.pk

        tr_b = TranslatedResource.objects.get(resource__path="en/b.ftl")
        assert (tr_b.total_strings, tr_b.approved_strings) == (3, 1)
        assert list(translator.notifications.values_list("verb", flat=True)) == [
            "updated with 1 new string"
        ]

        with open(join(root, "de-Test", "b.ftl")) as file:
            assert file.read() == "b = B de\n"
