/* global global */

import { createMemoryHistory } from 'history';
import React, { useEffect } from 'react';

import * as TranslationAPI from '~/api/translation';
import { EditorActions } from '~/context/Editor';
import { EntityView } from '~/context/EntityView';
import { FailedChecksData } from '~/context/FailedChecksData';
import * as EntitiesActions from '~/modules/entities/actions';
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

function mountWrapper({ setFailedChecks, setEditorBusy = vi.fn(), ...props }) {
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
      <EntityView.Provider value={{ entity: ENTITY }}>
        <EditorActions.Provider
          value={{ setEditorBusy, setEditorFromHistory: vi.fn() }}
        >
          <FailedChecksData.Provider value={{ setFailedChecks }}>
            <Wrapper {...props} />
          </FailedChecksData.Provider>
        </EditorActions.Provider>
      </EntityView.Provider>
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
});
