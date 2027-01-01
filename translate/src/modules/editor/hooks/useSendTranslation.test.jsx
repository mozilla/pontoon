import { createMemoryHistory } from 'history';
import React, { useEffect } from 'react';
import { vi } from 'vitest';

import * as TranslationAPI from '~/api/translation';
import { EditorActions, EditorData, EditorResult } from '~/context/Editor';
import { EntityView } from '~/context/EntityView';
import { FailedChecksData } from '~/context/FailedChecksData';
import { ShowNotification } from '~/context/Notification';
import { SavedEntityActions } from '~/context/SavedEntity';
import {
  TRANSLATION_SAVED,
  UNABLE_TO_SAVE_TRANSLATION,
} from '~/modules/notification/messages';
import { createReduxStore, mountComponentWithStore } from '~/test/store';

import { useSendTranslation } from './useSendTranslation';

const ENTITY = {
  pk: 42,
  path: 'path',
  original: 'le test',
  project: { contact: '' },
  comment: '',
};

function Wrapper() {
  const sendTranslation = useSendTranslation();
  useEffect(() => {
    sendTranslation();
  }, []);
  return null;
}

function mountWrapper() {
  const history = createMemoryHistory({
    initialEntries: ['/kg/pro/all/?string=42'],
  });
  const store = createReduxStore({
    user: { settings: {}, username: 'Franck' },
  });
  const savedEntityActions = { startSaving: vi.fn(), endSaving: vi.fn() };
  const setEditorBusy = vi.fn();
  const showNotification = vi.fn();
  mountComponentWithStore(
    () => (
      <ShowNotification.Provider value={showNotification}>
        <EntityView.Provider value={{ entity: ENTITY }}>
          <EditorData.Provider value={{ busy: false, machinery: null }}>
            <EditorResult.Provider value={{ id: 'msg', value: ['test'] }}>
              <EditorActions.Provider value={{ setEditorBusy }}>
                <FailedChecksData.Provider value={{ setFailedChecks: vi.fn() }}>
                  <SavedEntityActions.Provider value={savedEntityActions}>
                    <Wrapper />
                  </SavedEntityActions.Provider>
                </FailedChecksData.Provider>
              </EditorActions.Provider>
            </EditorResult.Provider>
          </EditorData.Provider>
        </EntityView.Provider>
      </ShowNotification.Provider>
    ),
    store,
    {},
    history,
  );
  return { savedEntityActions, setEditorBusy, showNotification };
}

const SAVED = {
  status: true,
  translation: { pk: 1, status: 'approved', errors: [], warnings: [] },
  stats: {},
};

describe('useSendTranslation', () => {
  beforeAll(() => {
    vi.spyOn(TranslationAPI, 'createTranslation');
  });

  afterAll(() => {
    TranslationAPI.createTranslation.mockRestore();
  });

  it('shows the translation being saved, then saved, in the string list', async () => {
    vi.mocked(TranslationAPI.createTranslation).mockResolvedValue(SAVED);

    const { savedEntityActions } = mountWrapper();
    await vi.waitFor(() =>
      expect(savedEntityActions.endSaving).toHaveBeenCalledWith(42, true),
    );

    const { startSaving, endSaving } = savedEntityActions;
    expect(startSaving).toHaveBeenCalledWith(42);
    expect(startSaving.mock.invocationCallOrder[0]).toBeLessThan(
      endSaving.mock.invocationCallOrder[0],
    );
  });

  it.each([
    ['the same translation', { status: false, same: true }],
    ['failed checks', { status: false, failedChecks: { pErrors: ['e'] } }],
    ['an empty response', {}],
  ])('ends saving in the string list on %s', async (_, response) => {
    vi.mocked(TranslationAPI.createTranslation).mockResolvedValue(response);

    const { savedEntityActions, setEditorBusy } = mountWrapper();
    await vi.waitFor(() =>
      expect(setEditorBusy).toHaveBeenLastCalledWith(false),
    );

    expect(savedEntityActions.startSaving).toHaveBeenCalledWith(42);
    expect(savedEntityActions.endSaving).toHaveBeenCalledWith(42, false);
    expect(savedEntityActions.endSaving).toHaveBeenCalledTimes(1);
  });

  it('ends saving and notifies of a failure on a rejected request', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.mocked(TranslationAPI.createTranslation).mockRejectedValue(
      new TypeError('Failed to fetch'),
    );

    const { savedEntityActions, setEditorBusy, showNotification } =
      mountWrapper();
    await vi.waitFor(() =>
      expect(setEditorBusy).toHaveBeenLastCalledWith(false),
    );

    expect(savedEntityActions.endSaving).toHaveBeenCalledWith(42, false);
    expect(showNotification).toHaveBeenCalledWith(UNABLE_TO_SAVE_TRANSLATION);
    console.error.mockRestore();
  });

  describe('notifications', () => {
    const { innerWidth } = window;

    afterEach(() => {
      window.innerWidth = innerWidth;
    });

    it('leaves a saved translation to the string list', async () => {
      vi.mocked(TranslationAPI.createTranslation).mockResolvedValue(SAVED);

      const { setEditorBusy, showNotification } = mountWrapper();
      await vi.waitFor(() =>
        expect(setEditorBusy).toHaveBeenLastCalledWith(false),
      );

      expect(showNotification).not.toHaveBeenCalled();
    });

    it('notifies of a saved translation on narrow screens, which hide the string list', async () => {
      window.innerWidth = 600;
      vi.mocked(TranslationAPI.createTranslation).mockResolvedValue(SAVED);

      const { showNotification } = mountWrapper();
      await vi.waitFor(() =>
        expect(showNotification).toHaveBeenCalledWith(TRANSLATION_SAVED),
      );
    });

    it('notifies of a failure', async () => {
      vi.mocked(TranslationAPI.createTranslation).mockResolvedValue({});

      const { showNotification } = mountWrapper();
      await vi.waitFor(() =>
        expect(showNotification).toHaveBeenCalledWith(
          UNABLE_TO_SAVE_TRANSLATION,
        ),
      );
    });
  });
});
