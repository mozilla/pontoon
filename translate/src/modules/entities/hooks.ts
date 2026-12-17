import { useContext } from 'react';

import type { Entity, RequestedEntityLocation } from '~/api/entity';
import { EntityView } from '~/context/EntityView';
import { HistoryData } from '~/context/HistoryData';
import { Location } from '~/context/Location';
import { useAppSelector } from '~/hooks';

import { ENTITIES } from './reducer';

export const useEntities = () => useAppSelector((state) => state[ENTITIES]);

export function useEntityNotFound(): RequestedEntityLocation | null {
  const { entity } = useContext(Location);
  const { requestedEntityLocation } = useEntities();

  return requestedEntityLocation?.pk === entity
    ? requestedEntityLocation
    : null;
}

/** Next entity, or `null` if no next entity is available */
export function useNextEntity(): Entity | null {
  const entities = useAppSelector((state) => state[ENTITIES].entities);
  const firstPage = useAppSelector((state) => state[ENTITIES].firstPage);
  const { entity } = useContext(EntityView);

  const curr = entities.indexOf(entity);
  if (curr === -1 || entities.length < 2) {
    return null;
  }

  if (curr === entities.length - 1 && firstPage > 1) {
    return null;
  }

  const next = (curr + 1) % entities.length;
  return entities[next];
}

/** Previous entity, or `null` if no previous entity is available */
export function usePreviousEntity(): Entity | null {
  const entities = useAppSelector((state) => state[ENTITIES].entities);
  const firstPage = useAppSelector((state) => state[ENTITIES].firstPage);
  const { entity } = useContext(EntityView);

  const curr = entities.indexOf(entity);
  if (curr === -1 || entities.length < 2) {
    return null;
  }

  if (curr === 0 && firstPage > 1) {
    return null;
  }

  const prev = (curr - 1 + entities.length) % entities.length;
  return entities[prev];
}

export function usePushNextTranslatable() {
  const { push } = useContext(Location);
  const { updateHistory } = useContext(HistoryData);
  const nextEntity = useNextEntity();
  const { entity } = useContext(EntityView);

  return () => {
    if (nextEntity && nextEntity.pk !== entity.pk) {
      push({ entity: nextEntity.pk });
    } else {
      // No next string, so staying with current one -> history needs a refresh
      updateHistory();
    }
  };
}
