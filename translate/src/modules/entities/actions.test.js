import { afterEach, beforeEach, expect, vi } from 'vitest';

import { createReduxStore } from '~/test/store';
import { STATS } from '~/modules/stats/reducer';

import {
  getEntities,
  getSiblingEntities,
  RECEIVE_ENTITIES,
  resetEntities,
} from './actions';
import { ENTITIES } from './reducer';

const LOCATION = {
  locale: 'kg',
  project: 'firefox',
  resource: 'all-resources',
  entity: 0,
};

const STATS_RESPONSE = {
  approved: 1,
  pretranslated: 0,
  warnings: 0,
  errors: 0,
  unreviewed: 0,
  total: 2,
};

const page = (number, pks) => ({
  entities: pks.map((pk) => ({ pk })),
  has_next: true,
  page: number,
  stats: STATS_RESPONSE,
});

const pks = (store) => store.getState()[ENTITIES].entities.map(({ pk }) => pk);

/**
 * Make `fetch` wait for `respond()`. It ignores aborts on purpose.
 * The tests check that the action drops stale responses itself.
 */
function respondLater() {
  let respond;
  const response = new Promise((resolve) => {
    respond = (body) => resolve({ ok: true, json: async () => body });
  });
  const fetch = vi.fn(() => response);
  vi.stubGlobal('fetch', fetch);
  return { fetch, respond };
}

describe('getEntities', () => {
  let store;

  beforeEach(() => {
    store = createReduxStore();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('adds the page it receives', async () => {
    const { respond } = respondLater();

    const done = store.dispatch(getEntities(LOCATION, 3));
    respond(page(3, [5, 6]));
    await done;

    expect(pks(store)).toEqual([5, 6]);
    expect(store.getState()[ENTITIES].lastPage).toBe(3);
    expect(store.getState()[STATS].total).toBe(2);
  });

  it('aborts the request when the list is reset', () => {
    const { fetch } = respondLater();

    store.dispatch(getEntities(LOCATION, 3));
    const { signal } = fetch.mock.calls[0][1];
    expect(signal.aborted).toBe(false);

    store.dispatch(resetEntities());
    expect(signal.aborted).toBe(true);
  });

  it('drops a page that arrives after the list is reset', async () => {
    const { respond } = respondLater();

    const done = store.dispatch(getEntities(LOCATION, 3));
    store.dispatch(resetEntities());
    respond(page(3, [5, 6]));
    await done;

    const state = store.getState()[ENTITIES];
    expect(state.entities).toEqual([]);
    expect(state.firstPage).toBe(0);
    expect(state.lastPage).toBe(0);
    expect(state.fetching).toBe(false);
    expect(store.getState()[STATS].total).toBe(0);
  });

  it('adds the pages requested after a reset', async () => {
    store.dispatch(resetEntities());
    const { fetch, respond } = respondLater();

    const done = store.dispatch(getEntities(LOCATION));
    respond(page(1, [1, 2]));
    await done;

    expect(fetch.mock.calls[0][1].signal.aborted).toBe(false);
    expect(pks(store)).toEqual([1, 2]);
  });
});

describe('getSiblingEntities', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('drops siblings that arrive after the list is reset', async () => {
    const store = createReduxStore();
    store.dispatch({
      type: RECEIVE_ENTITIES,
      entities: [{ pk: 1 }, { pk: 2 }],
      hasMore: false,
      page: 1,
      requestedEntityLocation: null,
    });
    const { fetch, respond } = respondLater();

    const done = store.dispatch(getSiblingEntities(2, 'kg'));
    store.dispatch(resetEntities());
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
    store.dispatch({
      type: RECEIVE_ENTITIES,
      entities: [{ pk: 3 }, { pk: 4 }],
      hasMore: false,
      page: 1,
      requestedEntityLocation: null,
    });
    respond({ preceding: [{ pk: 9 }], succeeding: [] });
    await done;

    expect(pks(store)).toEqual([3, 4]);
  });
});
