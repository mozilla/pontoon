from datetime import UTC

import pytest

from django.utils import timezone

from pontoon.base.get_entities import get_entities_for_project_locale
from pontoon.base.models import (
    Entity,
    Resource,
    TranslatedResource,
    Translation,
)
from pontoon.test.factories import (
    EntityFactory,
    ErrorFactory,
    ResourceFactory,
    TranslatedResourceFactory,
    TranslationFactory,
    WarningFactory,
)


@pytest.fixture
def entity_test_search(admin, resource_a, locale_a):
    """This fixture provides:

    - 7 translated entities
    - A lambda for searching for entities using get_entities_for_project_locale
    """
    TranslatedResourceFactory.create(
        locale=locale_a,
        resource=resource_a,
    )

    entity_args = [
        {
            "string": "First entity string",
            "comment": "random notes",
        },
        {
            "string": "Second entity string",
            "comment": "random",
        },
        {
            "string": "Third entity string with some twist: ZAŻÓŁĆ GĘŚLĄ",
            "comment": "even more random notes",
        },
        {
            "string": "Entity with first string",
            "comment": "random notes",
        },
        {
            "string": "First Entity",
            "comment": "random notes",
        },
        {
            "string": "First Entity with string",
            "comment": "random notes",
        },
        {
            "string": 'Entity with quoted "string"',
            "comment": "random notes",
        },
    ]
    entities = [
        EntityFactory(
            resource=resource_a,
            string=x["string"],
            comment=x["comment"],
            order=i,
        )
        for i, x in enumerate(entity_args)
    ]

    translation_args = [
        {"string": "First translation", "entity": entities[0]},
        {"string": "Second translation", "entity": entities[1]},
        {"string": "Third translation", "entity": entities[2]},
        {"string": "Fourth translation", "entity": entities[3]},
        {"string": "Fifth translation", "entity": entities[4]},
        {"string": "Sixth translation", "entity": entities[5]},
        {"string": "Seventh translation", "entity": entities[6]},
    ]
    for x in translation_args:
        TranslationFactory.create(
            locale=locale_a,
            string=x["string"],
            entity=x["entity"],
        )

    return (
        entities,
        lambda q: list(
            get_entities_for_project_locale(
                admin,
                resource_a.project,
                locale_a,
                search=q,
            )
        ),
    )


@pytest.mark.django_db
def test_mgr_entity_filter_translated(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(resource=resource_a, string=f"testentity{i}")
        for i in range(0, 3)
    ]
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        approved=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=False,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        approved=True,
    )
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            status="translated",
        )
    ) == {entities[0], entities[2]}


@pytest.mark.django_db
def test_mgr_entity_filter_errors(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(resource=resource_a, string=f"testentity{i}")
        for i in range(0, 3)
    ]

    translations = [
        TranslationFactory.create(
            locale=locale_a,
            entity=entities[i],
            approved=True,
        )
        for i in range(0, 3)
    ]

    ErrorFactory.create(translation=translations[0])
    ErrorFactory.create(translation=translations[2])

    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            status="errors",
        )
    ) == {
        entities[0],
        entities[2],
    }


@pytest.mark.django_db
def test_mgr_entity_filter_warnings(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(resource=resource_a, string=f"testentity{i}")
        for i in range(0, 3)
    ]

    translations = [
        TranslationFactory.create(
            locale=locale_a,
            entity=entities[i],
            fuzzy=True,
        )
        for i in range(0, 3)
    ]

    WarningFactory.create(translation=translations[1])
    WarningFactory.create(translation=translations[2])
    TranslatedResource.objects.get(
        resource=translations[2].entity.resource,
        locale=translations[2].locale,
    ).calculate_stats()

    translations[2].fuzzy = False
    translations[2].save()

    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            status="warnings",
        )
    ) == {entities[1]}


@pytest.mark.django_db
def test_mgr_entity_filter_fuzzy(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"testentity{i}",
        )
        for i in range(0, 3)
    ]
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        fuzzy=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        fuzzy=True,
    )
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            extra="fuzzy",
        )
    ) == {
        entities[0],
        entities[2],
    }


@pytest.mark.django_db
def test_mgr_entity_filter_empty(admin, resource_a, locale_a):
    # Fluent entries are stored serialized with their key, so an empty Fluent
    # translation is matched on its parsed value rather than an empty string.
    ftl_resource = ResourceFactory.create(
        project=resource_a.project,
        path="resource_a.ftl",
        format=Resource.Format.FLUENT,
    )

    po_entity = EntityFactory.create(resource=resource_a, string="po entity")
    ftl_empty = EntityFactory.create(resource=ftl_resource, string="key-a = Source")
    ftl_empty_expr = EntityFactory.create(
        resource=ftl_resource, string="key-b = Source"
    )
    ftl_translated = EntityFactory.create(
        resource=ftl_resource, string="key-c = Source"
    )
    ftl_empty_with_attr = EntityFactory.create(
        resource=ftl_resource, string="key-d = Source\n    .attr = Attr"
    )
    ftl_emptied_attr = EntityFactory.create(
        resource=ftl_resource, string="key-e = Source\n    .attr = Attr"
    )
    ftl_emptied_and_filled_attr = EntityFactory.create(
        resource=ftl_resource, string="key-f = Source\n    .attr = Attr\n    .b = B"
    )

    # Plain format: an empty translation is stored as an empty string
    TranslationFactory.create(locale=locale_a, entity=po_entity, string="", value=[])
    # Fluent: an empty pattern is serialized with the message key
    TranslationFactory.create(
        locale=locale_a, entity=ftl_empty, string='key-a = { "" }\n', value=[]
    )
    # An empty pattern may also be stored as the `{ "" }` expression
    TranslationFactory.create(
        locale=locale_a,
        entity=ftl_empty_expr,
        string='key-b = { "" }\n',
        value=[{"_": ""}],
    )
    # Fluent entry with actual content
    TranslationFactory.create(
        locale=locale_a, entity=ftl_translated, string="key-c = Hi\n", value=["Hi"]
    )
    # Empty value, but the non-empty attribute means there is content
    TranslationFactory.create(
        locale=locale_a,
        entity=ftl_empty_with_attr,
        string="key-d =\n    .attr = Hi\n",
        value=[],
        properties={"attr": ["Hi"]},
    )
    # An emptied attribute still means the translation has no content
    TranslationFactory.create(
        locale=locale_a,
        entity=ftl_emptied_attr,
        string='key-e =\n    .attr = { "" }\n',
        value=[],
        properties={"attr": [{"_": ""}]},
    )
    # An emptied attribute next to a translated one keeps the content
    TranslationFactory.create(
        locale=locale_a,
        entity=ftl_emptied_and_filled_attr,
        string='key-f =\n    .attr = { "" }\n    .b = Hi\n',
        value=[],
        properties={"attr": [{"_": ""}], "b": ["Hi"]},
    )

    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            extra="empty",
        )
    ) == {
        po_entity,
        ftl_empty,
        ftl_empty_expr,
        ftl_emptied_attr,
    }


@pytest.mark.django_db
def test_mgr_entity_filter_pretranslated(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"testentity{i}",
        )
        for i in range(0, 3)
    ]
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        pretranslated=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        pretranslated=True,
    )
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            status="pretranslated",
        )
    ) == {
        entities[0],
        entities[2],
    }


@pytest.mark.django_db
def test_mgr_entity_filter_missing(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"testentity{i}",
        )
        for i in range(0, 3)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        approved=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        pretranslated=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
    )
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            status="missing",
        )
    ) == {entities[1]}


@pytest.mark.django_db
def test_mgr_entity_filter_unreviewed(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"testentity{i}",
        )
        for i in range(0, 3)
    ]
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        approved=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        fuzzy=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        string="translation for 1",
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        pretranslated=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        string="translation for 2",
    )
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            status="unreviewed",
        )
    ) == {
        entities[1],
        entities[2],
    }


@pytest.mark.django_db
def test_mgr_entity_filter_unchanged(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string="Unchanged string",
        )
        for i in range(0, 4)
    ]
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        active=True,
        approved=True,
        string="Unchanged string",
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        active=False,
        approved=True,
        string="Unchanged string",
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        active=True,
        fuzzy=True,
        string="Unchanged string",
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[3],
        active=True,
        pretranslated=True,
        string="Unchanged string",
    )
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            extra="unchanged",
        )
    ) == {
        entities[0],
        entities[2],
        entities[3],
    }


@pytest.mark.django_db
def test_mgr_entity_filter_rejected(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"testentity{i}",
        )
        for i in range(0, 3)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        approved=False,
        fuzzy=False,
        rejected=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        approved=True,
        fuzzy=False,
        rejected=False,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=True,
        fuzzy=False,
        rejected=False,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=False,
        fuzzy=False,
        rejected=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        approved=False,
        fuzzy=False,
        rejected=False,
    )
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            extra="rejected",
        )
    ) == {
        entities[0],
        entities[1],
    }


@pytest.mark.django_db
def test_mgr_entity_filter_missing_without_unreviewed(admin, resource_a, locale_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"testentity{i}",
        )
        for i in range(0, 5)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        approved=False,
        fuzzy=False,
        rejected=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        approved=False,
        fuzzy=False,
        rejected=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        approved=True,
        fuzzy=False,
        rejected=False,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[3],
        approved=False,
        fuzzy=True,
        rejected=False,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=False,
        fuzzy=False,
        rejected=True,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=False,
        fuzzy=False,
        rejected=False,
    )

    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            extra="missing-without-unreviewed",
        )
    ) == {entities[0], entities[4]}


@pytest.mark.django_db
def test_mgr_entity_filter_self_approved(admin, resource_a, locale_a, user_a, user_b):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"testentity{i}",
        )
        for i in range(0, 6)
    ]
    now = timezone.now()

    # Approved by its own author: a self-approval.
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        user=user_a,
        approved=True,
        approved_user=user_a,
        approved_date=now,
    )
    # Rejected by its own author: not self-approved.
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        user=user_a,
        rejected=True,
        rejected_user=user_a,
    )
    # Approved by someone else: a peer review.
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        user=user_a,
        approved=True,
        approved_user=user_b,
        approved_date=now,
    )
    # Rejected by someone else: a peer review.
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[3],
        user=user_a,
        rejected=True,
        rejected_user=user_b,
    )
    # Not reviewed at all.
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[4],
        user=user_a,
    )
    # Self-approved, then unapproved (unapprove() leaves approved_user set).
    unapproved = TranslationFactory.create(
        locale=locale_a,
        entity=entities[5],
        user=user_a,
        approved=True,
        approved_user=user_a,
        approved_date=now,
    )
    unapproved.unapprove(user_b)
    assert not unapproved.approved
    assert unapproved.approved_user == user_a

    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            extra="self-approved",
        )
    ) == {entities[0]}


@pytest.mark.django_db
def test_mgr_entity_filter_self_approved_with_author(
    admin, resource_a, locale_a, user_a, user_b
):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"testselfapprovedauthor{i}",
        )
        for i in range(0, 3)
    ]
    now = timezone.now()

    # Entity 0: user_a self-approved.
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        user=user_a,
        approved=True,
        approved_user=user_a,
        approved_date=now,
    )
    # Entity 1: user_a's suggestion was rejected, while user_b self-approved theirs.
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        user=user_a,
        rejected=True,
        rejected_user=user_b,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        user=user_b,
        approved=True,
        approved_user=user_b,
        approved_date=now,
    )
    # Entity 2: imported translation (no author) approved by user_a.
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[2],
        user=None,
        approved=True,
        approved_user=user_a,
        approved_date=now,
    )

    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            author=user_a.email,
            extra="self-approved",
        )
    ) == {entities[0]}
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            author=user_b.email,
            extra="self-approved",
        )
    ) == {entities[1]}
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            author=f"{user_a.email},{user_b.email}",
            extra="self-approved",
        )
    ) == {entities[0], entities[1]}
    assert (
        list(
            get_entities_for_project_locale(
                admin,
                resource_a.project,
                locale_a,
                author="imported",
                extra="self-approved",
            )
        )
        == []
    )
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            author="not-an-email",
            extra="self-approved",
        )
    ) == {entities[0], entities[1]}


@pytest.mark.django_db
def test_mgr_entity_filter_combined(admin, resource_a, locale_a, user_a):
    """
    All filters should be joined by AND instead of OR.
    Tests filters against bug introduced by bug 1243115.
    """
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"testentity{i}",
        )
        for i in range(0, 2)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        approved=True,
        user=user_a,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        fuzzy=True,
        user=user_a,
    )
    assert (
        list(
            get_entities_for_project_locale(
                admin,
                resource_a.project,
                locale_a,
                status="unreviewed",
                author=user_a.email,
            )
        )
        == []
    )
    assert (
        list(
            get_entities_for_project_locale(
                admin,
                resource_a.project,
                locale_a,
                status="unreviewed",
                time="201001010100-205001010100",
            )
        )
        == []
    )


@pytest.mark.django_db
def test_mgr_entity_option_match_case(admin, resource_a, locale_a, user_a):
    entities = [
        EntityFactory.create(
            key=[f"key {i}"],
            resource=resource_a,
            string=f"TestEntity{i}",
        )
        for i in range(0, 2)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        rejected=True,
        user=user_a,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=True,
        user=user_a,
    )

    args = [admin, resource_a.project, locale_a]
    kwargs = {"search": "testentity", "author": user_a.email}

    # Base case
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [
        entities[i] for i in range(0, 2)
    ]

    # Test search_match_case
    kwargs["search_match_case"] = True
    assert list(get_entities_for_project_locale(*args, **kwargs)) == []


@pytest.mark.django_db
def test_mgr_entity_option_match_whole_word(admin, resource_a, locale_a, user_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"TestEntity{i}",
        )
        for i in range(0, 2)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        rejected=True,
        user=user_a,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=True,
        user=user_a,
    )

    args = [admin, resource_a.project, locale_a]
    kwargs = {"search": "TestEntity", "author": user_a.email}

    # Base case
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [
        entities[i] for i in range(0, 2)
    ]

    kwargs["search_match_whole_word"] = True
    # Test search_match_whole_word
    assert (
        list(
            get_entities_for_project_locale(
                admin,
                resource_a.project,
                locale_a,
                search="TestEntity",
                search_match_whole_word=True,
                author=user_a.email,
            )
        )
        == []
    )


@pytest.mark.django_db
def test_mgr_entity_option_identifiers(admin, resource_a, locale_a, user_a):
    entities = [
        EntityFactory.create(
            key=[f"key {i}"],
            resource=resource_a,
            string=f"TestEntity{i}",
        )
        for i in range(0, 2)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        rejected=True,
        user=user_a,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=True,
        user=user_a,
    )

    args = [admin, resource_a.project, locale_a]
    kwargs = {"search": "key", "author": user_a.email}

    # Base case
    assert list(get_entities_for_project_locale(*args, **kwargs)) == []

    kwargs["search_identifiers"] = True
    # Test search_identifiers
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [
        entities[i] for i in range(0, 2)
    ]


@pytest.mark.django_db
def test_mgr_entity_option_rejected_translations(admin, resource_a, locale_a, user_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"TestEntity{i}",
        )
        for i in range(0, 2)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        rejected=True,
        string="TestString",
        user=user_a,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=True,
        string="TestString",
        user=user_a,
    )

    args = [admin, resource_a.project, locale_a]
    kwargs = {"search": "TestString", "author": user_a.email}

    # Base case
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [entities[1]]

    kwargs["search_rejected_translations"] = True
    # Test search_rejected_translations
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [
        entities[i] for i in range(0, 2)
    ]


@pytest.mark.django_db
def test_mgr_entity_option_exclude_source_strings(admin, resource_a, locale_a, user_a):
    entities = [
        EntityFactory.create(
            resource=resource_a,
            string=f"TestEntity{i}",
        )
        for i in range(0, 2)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        rejected=True,
        user=user_a,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=True,
        user=user_a,
    )

    args = [admin, resource_a.project, locale_a]
    kwargs = {"search": "TestEntity", "author": user_a.email}

    # Base case
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [
        entities[i] for i in range(0, 2)
    ]

    kwargs["search_exclude_source_strings"] = True
    # Test search_exclude_source_strings
    assert list(get_entities_for_project_locale(*args, **kwargs)) == []


@pytest.mark.django_db
def test_mgr_entity_option_combined(admin, resource_a, locale_a, user_a):
    """
    Test combinations of filters
    """

    entities = [
        EntityFactory.create(
            key=[f"key {i}"],
            resource=resource_a,
            string=f"TestEntity{i}",
        )
        for i in range(0, 2)
    ]

    TranslationFactory.create(
        locale=locale_a,
        entity=entities[0],
        rejected=True,
        string="Translation 0",
        user=user_a,
    )
    TranslationFactory.create(
        locale=locale_a,
        entity=entities[1],
        approved=True,
        string="Translation 1",
        user=user_a,
    )

    args = [admin, resource_a.project, locale_a]
    kwargs = {}

    # Base case
    kwargs = {
        "search": "",
        "author": user_a.email,
    }
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [
        entities[i] for i in range(0, 2)
    ]

    # Test exclude_source_strings with identifiers
    kwargs = {
        "search": "key",
        "search_exclude_source_strings": True,
        "search_identifiers": True,
        "author": user_a.email,
    }
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [
        entities[i] for i in range(0, 2)
    ]

    # Test identifiers with match_whole_word
    kwargs = {
        "search": "key",
        "search_match_whole_word": True,
        "search_identifiers": True,
        "author": user_a.email,
    }
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [
        entities[i] for i in range(0, 2)
    ]

    # Test match_case with match_whole_word
    kwargs = {
        "search": "translation",
        "search_match_case": True,
        "search_match_whole_word": True,
        "author": user_a.email,
    }
    assert list(get_entities_for_project_locale(*args, **kwargs)) == []

    # Test all options at once
    kwargs = {
        "search": "Translation",
        "search_match_case": True,
        "search_match_whole_word": True,
        "search_identifiers": True,
        "search_rejected_translations": True,
        "search_exclude_source_strings": True,
        "author": user_a.email,
    }
    assert list(get_entities_for_project_locale(*args, **kwargs)) == [
        entities[i] for i in range(0, 2)
    ]


@pytest.mark.django_db
def test_mgr_entity_search_invalid_query(entity_test_search):
    """
    We shouldn't return any records if there aren't any matching rows.
    """
    entities, search = entity_test_search

    assert search("localization") == []
    assert search("testing search queries") == []
    assert search("Ń") == []


@pytest.mark.django_db
def test_mgr_entity_search_entities(entity_test_search):
    """
    Search via querystrings available in entities.
    """
    entities, search = entity_test_search

    # list of of (index, entity) used in this test
    #
    # 0, First entity string
    # 1, Second entity string
    # 2, Third entity string with some twist: ZAŻÓŁĆ GĘŚLĄ
    # 3, Entity with first string
    # 4, First Entity
    # 5, First Entity with string
    # 6, Entity with quoted "string"

    assert search("e") == entities
    assert search("entity string") == [entities[i] for i in [0, 1, 2, 3, 5, 6]]

    assert search("second entity") == [entities[1]]
    assert search("third entity") == [entities[2]]

    # Check if quoted queries use full string string and
    # unquoted use full text search
    assert search("first entity") == [entities[i] for i in [0, 3, 4, 5]]
    assert search('"first entity"') == [entities[i] for i in [0, 4, 5]]

    assert search("first entity string") == [entities[i] for i in [0, 3, 5]]
    assert search('"first entity" string') == [entities[0], entities[5]]
    assert search('"first entity string"') == [entities[0]]

    # Check if escaped quoted searches for quoted string
    assert search(r"entity \"string\"") == [entities[6]]

    # Check if we're able search by unicode characters.
    assert search("gęślą") == [entities[2]]


@pytest.mark.django_db
def test_mgr_entity_search_translation(entity_test_search):
    """
    Search entities by contents of their translations.
    """
    entities, search = entity_test_search

    assert search("translation") == entities
    assert search("first translation") == [entities[0]]
    assert search("second translation") == [entities[1]]
    assert search("third translation") == [entities[2]]


@pytest.mark.django_db
def test_lookup_collation(resource_a, locale_a):
    """
    Filter translations according to collation.
    """
    entity = EntityFactory.create(
        resource=resource_a,
        string="string",
    )
    entity_args = [
        {"string": "First string", "comment": "random Strıng"},
        {"string": "Second strİng", "comment": "random string"},
        {"string": "Third Strıng", "comment": "random strİng"},
    ]
    entities = [
        EntityFactory(
            resource=resource_a,
            string=x["string"],
            comment=x["comment"],
        )
        for x in entity_args
    ]

    translation_args = [
        "this is string",
        "this is STRİNG",
        "this is Strıng",
        "this is StrInG",
        "this is sTriNg",
    ]
    translations = [
        TranslationFactory(
            entity=entity,
            locale=locale_a,
            string=s,
        )
        for s in translation_args
    ]

    # Check if 'Iı' and 'İi' are appropriately distinguished and filtered
    # according to Turkish (tr) collation
    assert set(
        resource_a.entities.filter(string__icontains_collate=("string", "tr-x-icu"))
    ) == set([entities[n] for n in [0, 1]] + [entity])
    assert set(
        resource_a.entities.filter(comment__icontains_collate=("strİng", "tr-x-icu"))
    ) == {entities[n] for n in [1, 2]}
    assert set(
        Translation.objects.filter(string__icontains_collate=("string", "tr-x-icu"))
    ) == {translations[n] for n in [0, 1, 4]}
    assert set(
        Translation.objects.filter(string__icontains_collate=("string", "tr-x-icu"))
    ) == {translations[n] for n in [0, 1, 4]}
    assert set(
        Translation.objects.filter(string__icontains_collate=("strİng", "tr-x-icu"))
    ) == {translations[n] for n in [0, 1, 4]}
    assert set(
        Translation.objects.filter(string__icontains_collate=("strıng", "tr-x-icu"))
    ) == {translations[n] for n in [2, 3]}
    # Check if differentiation fails without any collation(C)
    assert set(
        Translation.objects.filter(string__icontains_collate=("string", "C"))
    ) == {translations[n] for n in [0, 3, 4]}
    # Compare the icontains_collate query with regular i_contains query
    assert set(Translation.objects.filter(string__icontains="string")) == {
        translations[n] for n in [0, 2, 3, 4]
    }


@pytest.mark.django_db
def test_mgr_entity_filter_created_time(admin, resource_a, locale_a):
    """
    created_time filters get_entities_for_project_locale by Entity.date_created,
    which is how the new-string notification link points to the exact
    batch of strings added in a single sync.
    """
    from datetime import datetime

    TranslatedResourceFactory.create(locale=locale_a, resource=resource_a)

    older = EntityFactory.create(resource=resource_a, string="older")
    newer_a = EntityFactory.create(resource=resource_a, string="newer a")
    newer_b = EntityFactory.create(resource=resource_a, string="newer b")

    # Two distinct bulk batches: 2026-05-22 12:48 (newer) and 2026-05-22 05:20 (older).
    Entity.objects.filter(pk=older.pk).update(
        date_created=datetime(2026, 5, 22, 5, 20, 8, 146586, tzinfo=UTC),
    )
    Entity.objects.filter(pk__in=[newer_a.pk, newer_b.pk]).update(
        date_created=datetime(2026, 5, 22, 12, 48, 35, 638056, tzinfo=UTC),
    )

    # created_time=202605221248-202605221248 matches the 12:48 batch only.
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            created_time="202605221248-202605221248",
        )
    ) == {newer_a, newer_b}

    # created_time=202605220520-202605220520 matches the 05:20 batch only.
    assert list(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            created_time="202605220520-202605220520",
        )
    ) == [older]

    # A malformed value is ignored (mirrors the existing `time` filter pattern).
    assert set(
        get_entities_for_project_locale(
            admin,
            resource_a.project,
            locale_a,
            created_time="not-a-range",
        )
    ) == {older, newer_a, newer_b}
