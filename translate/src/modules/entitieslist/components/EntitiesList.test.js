import { createMemoryHistory } from 'history';
import React from 'react';
// import { mockAllIsIntersecting } from 'react-intersection-observer/test-utils';

import { SavedEntity } from '~/context/SavedEntity';
import * as BatchActions from '~/modules/batchactions/actions';
import * as EntitiesActions from '~/modules/entities/actions';
import * as uxaction from '~/api/uxaction';

import {
  createDefaultUser,
  createReduxStore,
  mountComponentWithStore,
} from '~/test/store';

import { EntitiesList } from './EntitiesList';
import { expect, vi } from 'vitest';
import { act, fireEvent } from '@testing-library/react';

// Entities shared between tests
const ENTITIES = [
  { pk: 1, key: ['k1'], translation: { string: '', value: [] } },
  { pk: 2, key: ['k2'], translation: { string: '', value: [] } },
];

describe('<EntitiesList>', () => {
  let mockLogUXAction;

  beforeAll(() => {
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );
    vi.spyOn(BatchActions, 'resetSelection').mockReturnValue({
      type: 'whatever',
    });
    vi.spyOn(BatchActions, 'toggleSelection').mockReturnValue({
      type: 'whatever',
    });
    vi.spyOn(EntitiesActions, 'getEntities').mockReturnValue({
      type: 'whatever',
    });
    mockLogUXAction = vi
      .spyOn(uxaction, 'logUXAction')
      .mockImplementation(() => {});
  });

  beforeEach(() => {
    // Make sure tests do not pollute one another.
    BatchActions.resetSelection.mockClear();
    BatchActions.toggleSelection.mockClear();
    EntitiesActions.getEntities.mockClear();
    uxaction.logUXAction.mockClear();
    // mockAllIsIntersecting(true);
  });

  afterAll(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });
  // FIXME: https://github.com/mozilla/pontoon/issues/3883
  it.skip('shows a loading animation when there are more entities to load', () => {
    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: true,
    });
    const { getByTestId } = mountComponentWithStore(EntitiesList, store);
    getByTestId('skeleton-loader');
  });

  it("doesn't display a loading animation when there aren't entities to load", () => {
    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
    });
    const { queryByTestId } = mountComponentWithStore(EntitiesList, store);

    expect(queryByTestId('skeleton-loader')).not.toBeInTheDocument();
  });

  it('shows a loading animation above the entities if earlier pages are not loaded', () => {
    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
      page: 3,
    });
    const { container, getAllByTestId } = mountComponentWithStore(
      EntitiesList,
      store,
    );

    expect(getAllByTestId('skeleton-loader')).toHaveLength(1);
    expect(container.querySelector('.entities').firstElementChild).toBe(
      getAllByTestId('skeleton-loader')[0],
    );
  });

  it("doesn't display a loading animation above the first page", () => {
    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
      page: 1,
    });
    const { queryByTestId } = mountComponentWithStore(EntitiesList, store);

    expect(queryByTestId('skeleton-loader')).not.toBeInTheDocument();
  });

  // FIXME: https://github.com/mozilla/pontoon/issues/3883
  it.skip('shows a loading animation when entities are being fetched from the server', () => {
    const store = createReduxStore();
    store.dispatch({ type: EntitiesActions.REQUEST_ENTITIES });
    const { getByTestId } = mountComponentWithStore(EntitiesList, store);

    getByTestId('skeleton-loader');
  });

  it('shows the correct number of entities', () => {
    const history = createMemoryHistory({
      initialEntries: ['/kg/firefox/all-resources/?string=1'],
    });
    const testLabel = 'test-listitem';
    const resource = `entitieslist-Entity--listitem-label =
                      .aria-label = ${testLabel}`;

    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
    });
    const { getAllByRole } = mountComponentWithStore(
      EntitiesList,
      store,
      {},
      history,
      resource,
    );

    expect(getAllByRole('button', { name: testLabel })).toHaveLength(2);
  });

  // FIXME: https://github.com/mozilla/pontoon/issues/3883
  it.skip('when requesting new entities, load page 2', () => {
    vi.useFakeTimers();
    // mockAllIsIntersecting(false);

    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: true,
    });
    mountComponentWithStore(EntitiesList, store);

    // mockAllIsIntersecting(true);
    vi.advanceTimersByTime(100); // default value for react-infinite-scroll-hook delayInMs

    expect(EntitiesActions.getEntities.args[0][1]).toEqual(2);
  });

  it('redirects to the first entity when none is selected', () => {
    const history = createMemoryHistory({
      initialEntries: ['/kg/firefox/all-resources/'],
    });
    const spy = vi.fn();
    history.listen(spy);

    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
    });

    mountComponentWithStore(EntitiesList, store, {}, history);

    expect(spy.mock.calls).toMatchObject([
      [
        expect.objectContaining({
          pathname: '/kg/firefox/all-resources/',
          search: '?string=1',
          hash: '',
        }),
        'REPLACE',
      ],
    ]);
  });

  it('does not redirect to a stale entity when the entity list changes', () => {
    const history = createMemoryHistory({
      initialEntries: ['/kg/firefox/all-resources/?string=2'],
    });

    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
    });

    mountComponentWithStore(EntitiesList, store, {}, history);

    act(() => {
      history.push('/kg/firefox/all-resources/?status=missing');
    });

    expect(history.location.search).toBe('?status=missing');
  });

  it.each([
    [{ saving: 2, saved: null, justSaved: false }, [null, 'saving']],
    [{ saving: null, saved: 1, justSaved: true }, ['just-saved', null]],
    [{ saving: null, saved: 1, justSaved: false }, ['saved', null]],
    [{ saving: 1, saved: 1, justSaved: true }, ['saving', null]],
  ])('shows the save state %o of the entities', (savedEntity, expected) => {
    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
    });

    const { container } = mountComponentWithStore(
      () =>
        React.createElement(
          SavedEntity.Provider,
          { value: savedEntity },
          React.createElement(EntitiesList),
        ),
      store,
    );

    const rows = [...container.querySelectorAll('.entity')];
    const saveStates = rows.map(
      (row) =>
        ['saving', 'just-saved', 'saved']
          .filter((cn) => row.classList.contains(cn))
          .join(' ') || null,
    );
    expect(saveStates).toEqual(expected);
  });

  it('toggles entity for batch editing', () => {
    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
    });

    // HACK to get isTranslator === true in Entity
    createDefaultUser(store, { can_translate_locales: [''] });

    const { container } = mountComponentWithStore(EntitiesList, store);

    fireEvent.click(container.querySelector('.entity .status'));

    expect(BatchActions.toggleSelection).toHaveBeenCalledTimes(1);
  });

  it('does not log UX action when unauthenticated user loads page with search parameter', () => {
    const history = createMemoryHistory({
      initialEntries: [
        '/kg/firefox/all-resources/?string=1&search=test&search_identifiers=true',
      ],
    });

    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
    });

    createDefaultUser(store, { is_authenticated: false });

    mountComponentWithStore(EntitiesList, store, {}, history);

    // Verify that logUXAction was NOT called for unauthenticated user
    expect(mockLogUXAction).not.toHaveBeenCalled();
  });

  it('logs UX action when authenticated user loads page with search parameter', () => {
    const history = createMemoryHistory({
      initialEntries: [
        '/kg/firefox/all-resources/?string=1&search=test&search_identifiers=true',
      ],
    });

    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
    });

    createDefaultUser(store, { is_authenticated: true });

    mountComponentWithStore(EntitiesList, store, {}, history);

    // Verify that logUXAction was called when component mounted with search parameters
    expect(mockLogUXAction).toHaveBeenCalledWith(
      'Load: String list with search parameter',
      'Search Options Statistics',
      {
        search_exclude_source_strings: false,
        search_identifiers: true,
        search_match_case: false,
        search_match_whole_word: false,
        search_rejected_translations: false,
      },
    );
  });

  it('preserves search and list parameters when selecting an entity', () => {
    const history = createMemoryHistory({
      initialEntries: [
        '/kg/firefox/all-resources/?list=1,2&search=test&string=1',
      ],
    });

    const spy = vi.fn();
    history.listen(spy);

    const store = createReduxStore();
    store.dispatch({
      type: EntitiesActions.RECEIVE_ENTITIES,
      entities: ENTITIES,
      hasMore: false,
    });

    const { container } = mountComponentWithStore(
      EntitiesList,
      store,
      {},
      history,
    );

    fireEvent.click(container.querySelectorAll('.entity')[1]);

    expect(spy).toHaveBeenCalled();
    const lastCall = spy.mock.calls[spy.mock.calls.length - 1];
    expect(lastCall[0]).toMatchObject({
      pathname: '/kg/firefox/all-resources/',
      search: expect.stringContaining('list=1,2'),
    });

    expect(lastCall[0].search).toContain('search=test');
    expect(lastCall[0].search).toContain('string=2');
  });
});
