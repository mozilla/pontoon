import pytest

from pontoon.base.models import Translation
from pontoon.base.services import send_add_comment_notifications
from pontoon.test.factories import UserFactory


@pytest.mark.django_db
def test_add_comment_notifications_queries(translation_a, django_assert_num_queries):
    """
    Collecting the author and reviewers of a translation reads their IDs from the
    translation, instead of loading each user.
    """
    reviewers = UserFactory.create_batch(4)
    Translation.objects.filter(pk=translation_a.pk).update(
        approved_user=reviewers[0],
        unapproved_user=reviewers[1],
        rejected_user=reviewers[2],
        unrejected_user=reviewers[3],
    )
    # Recipients who opted out are not notified, which keeps the notification
    # queries out of the count.
    for user in [translation_a.user, *reviewers]:
        user.profile.comment_notifications = False
        user.profile.save()

    commenter = UserFactory.create()
    translation = Translation.objects.select_related(
        "entity__resource__project", "locale"
    ).get(pk=translation_a.pk)

    # One query for the authors of other comments, one for the recipients.
    with django_assert_num_queries(2):
        send_add_comment_notifications(
            commenter,
            "<p>A comment</p>",
            translation.entity,
            translation.locale,
            translation,
            notify_team=False,
        )
