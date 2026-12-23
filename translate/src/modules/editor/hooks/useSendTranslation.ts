import NProgress from 'nprogress';
import { useContext } from 'react';

import { createTranslation } from '~/api/translation';
import { EditorActions, EditorData, EditorResult } from '~/context/Editor';
import { EntityView } from '~/context/EntityView';
import { FailedChecksData } from '~/context/FailedChecksData';
import { Locale } from '~/context/Locale';
import { Location } from '~/context/Location';
import { ShowNotification } from '~/context/Notification';
import { SavedEntityActions } from '~/context/SavedEntity';
import { UnsavedActions } from '~/context/UnsavedChanges';
import { updateEntityTranslation } from '~/modules/entities/actions';
import { usePushNextTranslatable } from '~/modules/entities/hooks';
import {
  SAME_TRANSLATION,
  SYNTAX_ERROR,
  TRANSLATION_SAVED,
  UNABLE_TO_SAVE_TRANSLATION,
} from '~/modules/notification/messages';
import { updateResource } from '~/modules/resource/actions';
import { updateStats } from '~/modules/stats/actions';
import { useAppDispatch, useAppSelector } from '~/hooks';
import { useWindowWidth } from '~/hooks/useWindowWidth';
import { getPlainMessage } from '~/utils/message';
import { ShowBadgeTooltip } from '~/context/BadgeTooltip';

/**
 * Return a function to send a translation to the server.
 */
export function useSendTranslation(): (ignoreWarnings?: boolean) => void {
  const dispatch = useAppDispatch();

  const location = useContext(Location);
  const locale = useContext(Locale);
  const showNotification = useContext(ShowNotification);
  const showBadgeTooltip = useContext(ShowBadgeTooltip);
  const forceSuggestions = useAppSelector(
    (state) => state.user.settings.forceSuggestions,
  );
  const { entity } = useContext(EntityView);
  const pushNextTranslatable = usePushNextTranslatable();
  const { resetUnsavedChanges } = useContext(UnsavedActions);
  const { setFailedChecks } = useContext(FailedChecksData);
  const { setEditorBusy } = useContext(EditorActions);
  const { busy, machinery } = useContext(EditorData);
  const entry = useContext(EditorResult);
  const { startSaving, endSaving } = useContext(SavedEntityActions);
  const windowWidth = useWindowWidth();

  return async (ignoreWarnings = false) => {
    if (busy || entity.pk === 0) {
      return;
    }

    if (!entry) {
      showNotification(SYNTAX_ERROR);
      return;
    }

    NProgress.start();
    setEditorBusy(true);
    startSaving(entity.pk);

    const allResources = location.resource == 'all-resources';
    const sources =
      machinery?.translation === getPlainMessage(entry)
        ? machinery.sources
        : [];
    let content: Awaited<ReturnType<typeof createTranslation>> | null = null;
    try {
      content = await createTranslation(
        entity.pk,
        entry,
        locale.code,
        forceSuggestions,
        allResources,
        ignoreWarnings,
        sources,
      );
    } catch (error) {
      console.error(error);
    }
    endSaving(entity.pk, !!content?.status);

    if (content?.status) {
      // Narrow screens hide the string list, which otherwise shows the save.
      if (windowWidth === 'narrow') {
        showNotification(TRANSLATION_SAVED);
      }

      // Ignore existing unsavedchanges because they are saved now.
      resetUnsavedChanges(true);

      dispatch(updateEntityTranslation(entity.pk, content.translation));

      const badgeLevel = content.badge_update?.level;
      const badgeName = content.badge_update?.name;
      if (badgeName && badgeLevel) {
        showBadgeTooltip({
          badgeName: badgeName,
          badgeLevel: badgeLevel,
        });
      }

      // Update stats in the filter panel and resource menu if possible.
      if (content.stats) {
        dispatch(updateStats(content.stats));
        dispatch(
          updateResource(
            entity.path,
            content.stats.approved,
            content.stats.pretranslated,
            content.stats.warnings,
          ),
        );
      }

      // The change did work, we want to move on to the next Entity.
      pushNextTranslatable();
    } else if (content?.failedChecks) {
      setFailedChecks(content.failedChecks, 'submitted');
    } else if (content?.same) {
      // The translation that was provided is the same as an existing
      // translation for that entity.
      showNotification(SAME_TRANSLATION);
    } else {
      showNotification(UNABLE_TO_SAVE_TRANSLATION);
    }

    setEditorBusy(false);
    NProgress.done();
  };
}
