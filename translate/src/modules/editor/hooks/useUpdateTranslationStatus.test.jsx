/* global global */

import { createMemoryHistory } from 'history';
import React, { useEffect } from 'react';

import * as TranslationAPI from '~/api/translation';
import { EditorActions } from '~/context/Editor';
import { EntityView } from '~/context/EntityView';
import { FailedChecksData } from '~/context/FailedChecksData';
import { ShowNotification } from '~/context/Notification';
import { SavedEntityActions } from '~/context/SavedEntity';
import * as EntitiesActions from '~/modules/entities/actions';
import {
  TRANSLATION_APPROVED,
  TRANSLATION_REJECTED,
  TRANSLATION_UNAPPROVED,
  TRANSLATION_UNREJECTED,
} from '~/modules/notification/messages';
import * as StatsActions from '~/modules/stats/actions';
import { createReduxStore, mountComponentWithStore } from '~/test/store';

import { useUpdateTranslationStatus } from './useUpdateTranslationStatus';
import { vi } from 'vitest';

const ENTITY = {
  pk: 42,
  original: 'le test',
  translation: { string: 'test', errors: [], warnings: [] },
  project: { contact: '' },
  comment: '',
};

function Wrapper({ id, change }) {
  const update = useUpdateTranslationStatus();
  useEffect(() => {
    update(id, change);
  }, []);
  return null;
}

function mountWrapper({
  setFailedChecks,
  setEditorBusy = vi.fn(),
  savedEntityActions = { startSaving: vi.fn(), endSaving: vi.fn() },
  showNotification = vi.fn(),
  ...props
}) {
  const history = createMemoryHistory({
    initialEntries: ['/kg/pro/all/?string=42'],
  });
  const initialState = {
    otherlocales: { translations: [] },
    user: { settings: {}, username: 'Franck' },
  };
  const store = createReduxStore(initialState);
  const wrapper = mountComponentWithStore(
    () => (
      <ShowNotification.Provider value={showNotification}>
        <EntityView.Provider value={{ entity: ENTITY }}>
          <EditorActions.Provider
            value={{ setEditorBusy, setEditorFromHistory: vi.fn() }}
          >
            <FailedChecksData.Provider value={{ setFailedChecks }}>
              <SavedEntityActions.Provider value={savedEntityActions}>
                <Wrapper {...props} />
              </SavedEntityActions.Provider>
            </FailedChecksData.Provider>
          </EditorActions.Provider>
        </EntityView.Provider>
      </ShowNotification.Provider>
    ),
    store,
    {},
    history,
  );
  return { history, store, wrapper };
}

describe('useUpdateTranslationStatus', () => {
  beforeAll(() => {
    global.fetch = () => Promise.resolve({ json: () => Promise.resolve({}) });
    vi.spyOn(TranslationAPI, 'setTranslationStatus').mockImplementation(
      vi.fn(),
    );
  });

  afterEach(() => {
    TranslationAPI.setTranslationStatus.mockReset();
  });

  afterAll(() => {
    delete global.fetch;
    TranslationAPI.setTranslationStatus.mockRestore();
  });

  it('updates failed checks from response', async () => {
    vi.useFakeTimers();
    vi.mocked(TranslationAPI.setTranslationStatus).mockReturnValue({
      string: 'string',
      failedChecks: 'FC',
    });

    const setFailedChecks = vi.fn();
    mountWrapper({ id: 42, change: 'approve', setFailedChecks });

    // Let the async code in useUpdateTranslationStatus run
    await 1;
    vi.runAllTimers();

    expect(TranslationAPI.setTranslationStatus).toHaveBeenCalledWith(
      'approve',
      42,
      'all',
      undefined,
    );
    expect(setFailedChecks).toHaveBeenCalledWith('FC', 42);
  });

  describe('when the change fails', () => {
    beforeAll(() => {
      vi.useRealTimers();
      vi.spyOn(EntitiesActions, 'updateEntityTranslation');
      vi.spyOn(StatsActions, 'updateStats');
    });

    afterEach(() => {
      EntitiesActions.updateEntityTranslation.mockClear();
      StatsActions.updateStats.mockClear();
    });

    afterAll(() => {
      EntitiesActions.updateEntityTranslation.mockRestore();
      StatsActions.updateStats.mockRestore();
    });

    it.each([
      ['an unsuccessful response', () => ({ status: false })],
      // What wrapFetch() returns for a server error such as HTTP 500.
      ['an empty response', () => ({})],
      [
        'a rejected request',
        () => Promise.reject(new TypeError('Failed to fetch')),
      ],
    ])('keeps the translation and stats on %s', async (_, response) => {
      vi.spyOn(console, 'error').mockImplementation(() => {});
      vi.mocked(TranslationAPI.setTranslationStatus).mockImplementation(
        response,
      );

      const setEditorBusy = vi.fn();
      mountWrapper({
        id: 42,
        change: 'approve',
        setFailedChecks: vi.fn(),
        setEditorBusy,
      });
      await vi.waitFor(() =>
        expect(setEditorBusy).toHaveBeenLastCalledWith(false),
      );

      expect(EntitiesActions.updateEntityTranslation).not.toHaveBeenCalled();
      expect(StatsActions.updateStats).not.toHaveBeenCalled();
      console.error.mockRestore();
    });

    it.each([
      ['an unsuccessful response', () => ({ status: false })],
      ['failed checks', () => ({ string: 'string', failedChecks: 'FC' })],
      [
        'a rejected request',
        () => Promise.reject(new TypeError('Failed to fetch')),
      ],
    ])('ends saving in the string list on %s', async (_, response) => {
      vi.spyOn(console, 'error').mockImplementation(() => {});
      vi.mocked(TranslationAPI.setTranslationStatus).mockImplementation(
        response,
      );

      const savedEntityActions = { startSaving: vi.fn(), endSaving: vi.fn() };
      mountWrapper({
        id: 42,
        change: 'approve',
        setFailedChecks: vi.fn(),
        savedEntityActions,
      });
      await vi.waitFor(() =>
        expect(savedEntityActions.endSaving).toHaveBeenCalledWith(42, false),
      );

      expect(savedEntityActions.startSaving).toHaveBeenCalledWith(42);
      console.error.mockRestore();
    });

    it('still updates the translation when the change succeeds', async () => {
      const translation = { pk: 1, status: 'approved', errors: [] };
      vi.mocked(TranslationAPI.setTranslationStatus).mockResolvedValue({
        status: true,
        translation,
        stats: {},
      });

      mountWrapper({ id: 42, change: 'unapprove', setFailedChecks: vi.fn() });
      await vi.waitFor(() =>
        expect(EntitiesActions.updateEntityTranslation).toHaveBeenCalledWith(
          42,
          translation,
        ),
      );
    });
  });

  describe('in the string list', () => {
    const { innerWidth } = window;
    const APPROVED = {
      status: true,
      translation: { pk: 1, status: 'approved', errors: [] },
      stats: {},
    };

    beforeAll(() => {
      vi.useRealTimers();
    });

    afterEach(() => {
      window.innerWidth = innerWidth;
    });

    it('shows an approval being saved, then saved, without a notification', async () => {
      vi.mocked(TranslationAPI.setTranslationStatus).mockResolvedValue(
        APPROVED,
      );

      const savedEntityActions = { startSaving: vi.fn(), endSaving: vi.fn() };
      const setEditorBusy = vi.fn();
      const showNotification = vi.fn();
      mountWrapper({
        id: 1,
        change: 'approve',
        setFailedChecks: vi.fn(),
        setEditorBusy,
        savedEntityActions,
        showNotification,
      });
      await vi.waitFor(() =>
        expect(setEditorBusy).toHaveBeenLastCalledWith(false),
      );

      const { startSaving, endSaving } = savedEntityActions;
      expect(startSaving).toHaveBeenCalledWith(42);
      expect(endSaving).toHaveBeenCalledWith(42, true);
      expect(startSaving.mock.invocationCallOrder[0]).toBeLessThan(
        endSaving.mock.invocationCallOrder[0],
      );
      expect(showNotification).not.toHaveBeenCalled();
    });

    it('notifies of an approval on narrow screens, which hide the string list', async () => {
      window.innerWidth = 600;
      vi.mocked(TranslationAPI.setTranslationStatus).mockResolvedValue(
        APPROVED,
      );

      const showNotification = vi.fn();
      mountWrapper({
        id: 1,
        change: 'approve',
        setFailedChecks: vi.fn(),
        showNotification,
      });
      await vi.waitFor(() =>
        expect(showNotification).toHaveBeenCalledWith(TRANSLATION_APPROVED),
      );
    });

    it.each([
      ['unapprove', TRANSLATION_UNAPPROVED],
      ['reject', TRANSLATION_REJECTED],
      ['unreject', TRANSLATION_UNREJECTED],
    ])(
      'leaves the %s change, which stays on the same string, to a notification',
      async (change, notification) => {
        vi.mocked(TranslationAPI.setTranslationStatus).mockResolvedValue({
          status: true,
          translation: null,
          stats: {},
        });

        const savedEntityActions = {
          startSaving: vi.fn(),
          endSaving: vi.fn(),
        };
        const setEditorBusy = vi.fn();
        const showNotification = vi.fn();
        mountWrapper({
          id: 1,
          change,
          setFailedChecks: vi.fn(),
          setEditorBusy,
          savedEntityActions,
          showNotification,
        });
        await vi.waitFor(() =>
          expect(setEditorBusy).toHaveBeenLastCalledWith(false),
        );

        expect(savedEntityActions.startSaving).not.toHaveBeenCalled();
        expect(savedEntityActions.endSaving).not.toHaveBeenCalled();
        expect(showNotification).toHaveBeenCalledWith(notification);
      },
    );
  });
});
