import {
  Entity,
  EntitySiblings,
  fetchEntities,
  fetchSiblingEntities,
  RequestedEntityLocation,
} from '~/api/entity';
import { EntityTranslation } from '~/api/translation';
import { Location } from '~/context/Location';
import { updateStats } from '~/modules/stats/actions';
import type { AppDispatch } from '~/store';

export const RECEIVE_ENTITIES = 'entities/RECEIVE';
export const REQUEST_ENTITIES = 'entities/REQUEST';
export const RESET_ENTITIES = 'entities/RESET';
export const UPDATE_ENTITIES = 'entities/UPDATE';
export const RECEIVE_ENTITY_SIBLINGS = 'entities/RECEIVE_SIBLINGS';

/** Indicate that entities are currently being fetched.  */
type RequestAction = {
  type: typeof REQUEST_ENTITIES;
};

/** Add a page of entities to the list.  */
type ReceiveAction = {
  type: typeof RECEIVE_ENTITIES;
  entities: Entity[];
  hasMore: boolean;
  page: number;
  requestedEntityLocation: RequestedEntityLocation | null;
};

/** Update the siblings of an entity.  */
type ReceiveSiblingsAction = {
  type: typeof RECEIVE_ENTITY_SIBLINGS;
  siblings: EntitySiblings;
  entity: number;
};

type ResetAction = {
  type: typeof RESET_ENTITIES;
};

/** Update the active translation of an entity.  */
type UpdateAction = {
  type: typeof UPDATE_ENTITIES;
  entity: number;
  translation: EntityTranslation | undefined;
};

export type Action =
  | ReceiveAction
  | ReceiveSiblingsAction
  | RequestAction
  | ResetAction
  | UpdateAction;

let listRequests = new AbortController();

export const resetEntities = () => (dispatch: AppDispatch) => {
  listRequests.abort();
  listRequests = new AbortController();
  dispatch({ type: RESET_ENTITIES });
};

export const updateEntityTranslation = (
  entity: number,
  translation: EntityTranslation | undefined,
): UpdateAction => ({ type: UPDATE_ENTITIES, entity, translation });

/**
 * Fetch a page of entities and their translation.
 *
 * Without a `page`, fetch the page with the entity selected in `location`.
 */
export const getEntities =
  (location: Location, page?: number) => async (dispatch: AppDispatch) => {
    const { signal } = listRequests;
    dispatch({ type: REQUEST_ENTITIES });

    const content = await fetchEntities(location, page, signal);

    if (signal.aborted) {
      return;
    }

    if (content.entities) {
      dispatch({
        type: RECEIVE_ENTITIES,
        entities: content.entities,
        hasMore: content.has_next,
        page: content.page,
        requestedEntityLocation: content.requested_entity ?? null,
      });
      dispatch(updateStats(content.stats));
    }
  };

export const getSiblingEntities =
  (entity: number, locale: string) => async (dispatch: AppDispatch) => {
    const { signal } = listRequests;
    const siblings = await fetchSiblingEntities(entity, locale, signal);

    if (signal.aborted) {
      return;
    }

    if (siblings) {
      dispatch({ type: RECEIVE_ENTITY_SIBLINGS, siblings, entity });
    }
  };
