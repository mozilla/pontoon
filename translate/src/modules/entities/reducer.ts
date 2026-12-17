import type {
  Entity,
  EntitySiblings,
  RequestedEntityLocation,
} from '~/api/entity';
import type { EntityTranslation } from '~/api/translation';

import {
  Action,
  RECEIVE_ENTITIES,
  REQUEST_ENTITIES,
  RESET_ENTITIES,
  UPDATE_ENTITIES,
  RECEIVE_ENTITY_SIBLINGS,
} from './actions';

// Name of this module.
// Used as the key to store this module's reducer.
export const ENTITIES = 'entities';

type EntitiesState = {
  readonly entities: Entity[];
  readonly fetching: boolean;
  readonly fetchCount: number;
  readonly hasMore: boolean;
  readonly firstPage: number;
  readonly lastPage: number;
  readonly requestedEntityLocation: RequestedEntityLocation | null;
};

function addPage(
  entities: Entity[],
  page: Entity[],
  before: boolean,
): Entity[] {
  const known = new Set(entities.map((entity) => entity.pk));
  const added = page.filter((entity) => !known.has(entity.pk));
  return before ? [...added, ...entities] : [...entities, ...added];
}

function updateEntityTranslation(
  state: EntitiesState,
  entity: number,
  translation: EntityTranslation | undefined,
): Entity[] {
  return state.entities.map((item) => {
    if (item.pk !== entity) {
      return item;
    }

    return { ...item, translation };
  });
}

function injectSiblingEntities(
  entities: Entity[],
  siblings: EntitySiblings,
  entity: number,
): Entity[] {
  const index = entities.findIndex((item) => item.pk === entity);
  const currentPKs = entities.map((e) => e.pk);
  let newEntitiesState = entities.slice();

  // filtering out parent entities already present in the list
  const precedingSiblings = siblings.preceding.filter(
    (sibling) => !currentPKs.includes(sibling.pk),
  );

  const succeedingSiblings = siblings.succeeding.filter(
    (sibling) => !currentPKs.includes(sibling.pk),
  );

  newEntitiesState.splice(
    index,
    1,
    ...precedingSiblings,
    entities[index],
    ...succeedingSiblings,
  );

  // This block removes duplicated siblings
  newEntitiesState = newEntitiesState.filter(
    (currentValue, index, array) =>
      array.findIndex((e) => e.pk === currentValue.pk) === index,
  );
  return newEntitiesState;
}

const initial: EntitiesState = {
  entities: [],
  fetching: false,
  fetchCount: 0,
  hasMore: true,
  firstPage: 0,
  lastPage: 0,
  requestedEntityLocation: null,
};

export function reducer(
  state: EntitiesState = initial,
  action: Action,
): EntitiesState {
  switch (action.type) {
    case RECEIVE_ENTITIES: {
      const before = action.page < state.firstPage;
      return {
        ...state,
        entities: addPage(state.entities, action.entities, before),
        fetching: false,
        fetchCount: state.fetchCount + 1,
        ...(before
          ? { firstPage: action.page }
          : {
              firstPage: state.firstPage || action.page,
              lastPage: action.page,
              hasMore: action.hasMore,
            }),
        requestedEntityLocation:
          action.requestedEntityLocation ?? state.requestedEntityLocation,
      };
    }
    case REQUEST_ENTITIES:
      return {
        ...state,
        fetching: true,
      };
    case RESET_ENTITIES:
      return {
        ...state,
        entities: [],
        fetching: false,
        hasMore: true,
        firstPage: 0,
        lastPage: 0,
        requestedEntityLocation: null,
      };
    case UPDATE_ENTITIES:
      return {
        ...state,
        entities: updateEntityTranslation(
          state,
          action.entity,
          action.translation,
        ),
      };
    case RECEIVE_ENTITY_SIBLINGS:
      return {
        ...state,
        entities: injectSiblingEntities(
          state.entities,
          action.siblings,
          action.entity,
        ),
      };
    default:
      return state;
  }
}
