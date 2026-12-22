import NProgress from 'nprogress';
import { useContext } from 'react';

import { ChangeOperation, setTranslationStatus } from '~/api/translation';
import { EditorActions } from '~/context/Editor';
import { EntityView } from '~/context/EntityView';
import { FailedChecksData } from '~/context/FailedChecksData';
import { HistoryData } from '~/context/HistoryData';
import { Location } from '~/context/Location';
import { ShowNotification } from '~/context/Notification';
import { SavedEntityActions } from '~/context/SavedEntity';
import { ShowBadgeTooltip } from '~/context/BadgeTooltip';
import { updateEntityTranslation } from '~/modules/entities/actions';
import { usePushNextTranslatable } from '~/modules/entities/hooks';
import {
  TRANSLATION_APPROVED,
  TRANSLATION_REJECTED,
  TRANSLATION_UNAPPROVED,
  TRANSLATION_UNREJECTED,
  UNABLE_TO_APPROVE_TRANSLATION,
  UNABLE_TO_REJECT_TRANSLATION,
  UNABLE_TO_UNAPPROVE_TRANSLATION,
  UNABLE_TO_UNREJECT_TRANSLATION,
} from '~/modules/notification/messages';
import { updateResource } from '~/modules/resource/actions';
import { updateStats } from '~/modules/stats/actions';
import { useAppDispatch } from '~/hooks';
import { useWindowWidth } from '~/hooks/useWindowWidth';

/**
 * Return a function to update the status (approved, rejected... ) of a translation.
 */
export function useUpdateTranslationStatus(
  showButtonStatus = true,
): (
  translationId: number,
  change: ChangeOperation,
  ignoreWarnings: boolean,
) => void {
  const dispatch = useAppDispatch();

  const { resource } = useContext(Location);
  const showNotification = useContext(ShowNotification);
  const showBadgeTooltip = useContext(ShowBadgeTooltip);
  const { entity } = useContext(EntityView);
  const pushNextTranslatable = usePushNextTranslatable();
  const { updateHistory } = useContext(HistoryData);
  const { setFailedChecks } = useContext(FailedChecksData);
  const { setEditorBusy, setEditorFromHistory } = useContext(EditorActions);
  const { startSaving, endSaving } = useContext(SavedEntityActions);
  const windowWidth = useWindowWidth();

  return async (
    translationId: number,
    change: ChangeOperation,
    ignoreWarnings: boolean,
  ) => {
    if (entity.pk === 0) {
      return;
    }

    if (showButtonStatus) {
      setEditorBusy(true);
    }
    NProgress.start();

    const approve = change === 'approve';
    if (approve) {
      startSaving(entity.pk);
    }

    let results: Awaited<ReturnType<typeof setTranslationStatus>> | null = null;
    try {
      results = await setTranslationStatus(
        change,
        translationId,
        resource,
        ignoreWarnings,
      );
    } catch (error) {
      console.error(error);
    }

    if (approve) {
      endSaving(entity.pk, !!results?.status);
    }

    // Update the UI based on the response.
    if (results?.failedChecks) {
      const { failedChecks } = results;
      // Setting the editor value will update the editor result,
      // which also resets failed checks.
      // So to actually set failed checks,
      // we need to do so in the next event cycle with `setTimeout()`.
      setEditorFromHistory(results.string);
      setTimeout(() => setFailedChecks(failedChecks, translationId));
    } else if (!results?.status) {
      // The change failed, so the translation and stats on the server are
      // unchanged: keep them as they are, rather than clearing them with the
      // missing data of a failed response.
      showNotification(getNotification(change, false));
      updateHistory();
    } else {
      // Narrow screens hide the string list, which otherwise shows approvals.
      if (!approve || windowWidth === 'narrow') {
        showNotification(getNotification(change, true));
      }

      if (results.translation && change === 'approve') {
        // The change did work, we want to move on to the next Entity.
        pushNextTranslatable();
      } else {
        updateHistory();
      }

      if (results.stats) {
        // Update stats in the progress chart and the filter panel.
        dispatch(updateStats(results.stats));

        // Check for update in badge level
        const badgeLevel = results.badge_update?.level;
        const badgeName = results.badge_update?.name;
        if (badgeName && badgeLevel) {
          showBadgeTooltip({
            badgeName: badgeName,
            badgeLevel: badgeLevel,
          });
        }

        // Update stats in the resource menu.
        dispatch(
          updateResource(
            entity.path,
            results.stats.approved,
            results.stats.pretranslated,
            results.stats.warnings,
          ),
        );
      }

      // Update entity translation data now that it has changed on the server.
      dispatch(
        updateEntityTranslation(entity.pk, results.translation ?? undefined),
      );
    }

    NProgress.done();
    setEditorBusy(false);
  };
}

function getNotification(change: ChangeOperation, success: boolean) {
  if (success) {
    switch (change) {
      case 'approve':
        return TRANSLATION_APPROVED;
      case 'unapprove':
        return TRANSLATION_UNAPPROVED;
      case 'reject':
        return TRANSLATION_REJECTED;
      case 'unreject':
        return TRANSLATION_UNREJECTED;
      default:
        throw new Error('Unexpected translation status change: ' + change);
    }
  } else {
    switch (change) {
      case 'approve':
        return UNABLE_TO_APPROVE_TRANSLATION;
      case 'unapprove':
        return UNABLE_TO_UNAPPROVE_TRANSLATION;
      case 'reject':
        return UNABLE_TO_REJECT_TRANSLATION;
      case 'unreject':
        return UNABLE_TO_UNREJECT_TRANSLATION;
      default:
        throw new Error('Unexpected translation status change: ' + change);
    }
  }
}
