import { reducer } from './reducer';
import {
  RECEIVE_ENTITIES,
  RECEIVE_ENTITY_SIBLINGS,
  REQUEST_ENTITIES,
  RESET_ENTITIES,
} from './actions';

const receive = (page, pks, hasMore = true) => ({
  type: RECEIVE_ENTITIES,
  entities: pks.map((pk) => ({ pk })),
  hasMore,
  page,
  requestedEntityLocation: null,
});

const pks = (state) => state.entities.map((entity) => entity.pk);

describe('reducer', () => {
  it('starts with no pages loaded', () => {
    const state = reducer(undefined, {});
    expect(state.firstPage).toBe(0);
    expect(state.lastPage).toBe(0);
    expect(state.hasMore).toBe(true);
  });

  it('loads the first page it receives, whichever it is', () => {
    const state = reducer(undefined, receive(3, [5, 6]));
    expect(pks(state)).toEqual([5, 6]);
    expect(state.firstPage).toBe(3);
    expect(state.lastPage).toBe(3);
  });

  it('adds the next page after the loaded ones', () => {
    let state = reducer(undefined, receive(3, [5, 6]));
    state = reducer(state, receive(4, [7, 8], false));
    expect(pks(state)).toEqual([5, 6, 7, 8]);
    expect(state.firstPage).toBe(3);
    expect(state.lastPage).toBe(4);
    expect(state.hasMore).toBe(false);
  });

  it('adds the previous page before the loaded ones', () => {
    let state = reducer(undefined, receive(3, [5, 6], false));
    state = reducer(state, receive(2, [3, 4]));
    expect(pks(state)).toEqual([3, 4, 5, 6]);
    expect(state.firstPage).toBe(2);
    expect(state.lastPage).toBe(3);
    expect(state.hasMore).toBe(false);
  });

  it('does not add entities that are already in the list', () => {
    let state = reducer(undefined, receive(2, [3, 4]));
    state = reducer(state, {
      type: RECEIVE_ENTITY_SIBLINGS,
      entity: 3,
      siblings: { preceding: [{ pk: 2 }], succeeding: [] },
    });
    state = reducer(state, receive(1, [1, 2]));
    expect(pks(state)).toEqual([1, 2, 3, 4]);
  });

  it('keeps hasMore while fetching', () => {
    let state = reducer(undefined, receive(2, [3, 4]));
    state = reducer(state, { type: REQUEST_ENTITIES });
    expect(state.fetching).toBe(true);
    expect(state.hasMore).toBe(true);
  });

  it('forgets the loaded pages on reset', () => {
    let state = reducer(undefined, receive(2, [3, 4]));
    state = reducer(state, { type: RESET_ENTITIES });
    expect(state.entities).toEqual([]);
    expect(state.firstPage).toBe(0);
    expect(state.lastPage).toBe(0);
    expect(state.hasMore).toBe(true);
  });
});
