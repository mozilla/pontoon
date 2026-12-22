import { Localized } from '@fluent/react';
import React, {
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useRef,
} from 'react';
import useInfiniteScroll from 'react-infinite-scroll-hook';

import type { Entity as EntityType } from '~/api/entity';
import { logUXAction } from '~/api/uxaction';
import { EntitiesList as EntitiesListContext } from '~/context/EntitiesList';
import { Locale } from '~/context/Locale';
import { Location } from '~/context/Location';
import { scrollIntoView } from '~/utils/scrollIntoView';
import {
  getEntities,
  getSiblingEntities,
  resetEntities,
} from '~/modules/entities/actions';
import { useEntities } from '~/modules/entities/hooks';
import { SkeletonLoader } from '~/modules/loaders';
import { ENTITY_NOT_FOUND } from '~/modules/notification/messages';
import { useAppDispatch, useAppSelector, useAppStore } from '~/hooks';
import { useWindowWidth } from '~/hooks/useWindowWidth';
import { usePrevious } from '~/hooks/usePrevious';
import {
  checkSelection,
  resetSelection,
  selectAll,
  toggleSelection,
  uncheckSelection,
} from '~/modules/batchactions/actions';
import { DEFAULT_SEARCH_OPTIONS } from '~/modules/search/constants';
import { useBatchactions } from '~/modules/batchactions/hooks';
import { SavedEntity } from '~/context/SavedEntity';
import { UnsavedActions } from '~/context/UnsavedChanges';

import './EntitiesList.css';
import { Entity, type SaveState } from './Entity';
import { USER } from '~/modules/user';
import { ShowNotification } from '~/context/Notification';

function getSaveState(
  entity: number,
  { saving, saved, justSaved }: SavedEntity,
): SaveState {
  if (entity === saving) {
    return 'saving';
  }
  if (entity === saved) {
    return justSaved ? 'just-saved' : 'saved';
  }
  return null;
}

const EntitiesToolbar = ({
  count,
  onEdit,
  onClear,
}: {
  count: number;
  onEdit: () => void;
  onClear: () => void;
}) => (
  <div className='toolbar clearfix'>
    <Localized
      id='entitieslist-EntitiesList--clear-selected'
      attrs={{ title: true }}
      elems={{
        glyph: <i className='fas fa-times fa-lg' />,
      }}
    >
      <button
        title='Uncheck selected strings'
        onClick={onClear}
        className='clear-selected'
      >
        {'<glyph></glyph> CLEAR'}
      </button>
    </Localized>
    <Localized
      id='entitieslist-EntitiesList--edit-selected'
      attrs={{ title: true }}
      elems={{
        glyph: <i className='fas fa-chevron-right fa-lg' />,
        stress: <span className='selected-count' />,
      }}
      vars={{ count }}
    >
      <button
        title='Edit Selected Strings'
        onClick={onEdit}
        className='edit-selected'
      >
        {'EDIT <stress>{ $count }</stress> STRINGS<glyph></glyph>'}
      </button>
    </Localized>
  </div>
);

/**
 * Displays a list of entities and their current translation.
 *
 * This component will fetch entities when loaded,
 * then display those entities.
 */
export function EntitiesList(): React.ReactElement<'div'> {
  const dispatch = useAppDispatch();
  const store = useAppStore();

  const showNotification = useContext(ShowNotification);
  const batchactions = useBatchactions();
  const {
    entities,
    fetchCount,
    fetching,
    hasMore,
    firstPage,
    lastPage,
    requestedEntityLocation,
  } = useEntities();
  const location = useContext(Location);
  const isAuthUser = useAppSelector((state) => state[USER].isAuthenticated);
  const { checkUnsavedChanges } = useContext(UnsavedActions);
  const savedEntity = useContext(SavedEntity);

  const mounted = useRef(false);
  const list = useRef<HTMLDivElement>(null);

  const selectedEntitiesCount = batchactions.entities.length;
  const windowWidth = useWindowWidth();
  const entitiesList = useContext(EntitiesListContext);
  const quitBatchActions = useCallback(() => dispatch(resetSelection()), []);
  const showBatchActions = useCallback(() => entitiesList.show(false), []);

  useEffect(() => {
    const handleShortcuts = (ev: KeyboardEvent) => {
      // On Ctrl + Shift + A, select all entities for batch editing.
      if (ev.keyCode === 65 && !ev.altKey && ev.ctrlKey && ev.shiftKey) {
        ev.preventDefault();
        dispatch(selectAll(location));
      }
    };
    document.addEventListener('keydown', handleShortcuts);
    return () => document.removeEventListener('keydown', handleShortcuts);
  }, [dispatch, location]);

  const selectEntity = useCallback(
    (entity: EntityType, replaceHistory?: boolean) => {
      // Do not re-select already selected entity
      if (entity.pk !== location.entity) {
        checkUnsavedChanges(() => {
          dispatch(resetSelection());
          const nextLocation = {
            entity: entity.pk,
            search: location.search,
            list: location.list,
          };
          if (replaceHistory) {
            location.replace(nextLocation);
          } else {
            location.push(nextLocation);
          }
        });
      }
    },
    [dispatch, location, store],
  );

  const listKey = [
    location.locale,
    location.project,
    location.resource,
    location.search,
    location.status,
    location.extra,
    location.tag,
    location.author,
    location.time,
  ].join('\n');
  const prevListKey = usePrevious(listKey);
  const entitiesAreStale = prevListKey !== undefined && prevListKey !== listKey;

  /*
   * If entity not provided through a URL parameter, or if provided entity
   * cannot be found, select the first entity in the list.
   *
   * Exception: a `string` that is valid and viewable but doesn't match the
   * current query is handled by the "string not found" page
   *
   * Skipped while the list is stale, i.e. the query params just changed and the
   * entities are about to be reset. Selecting from the previous result set
   * would write its first entity into the new URL. See #4371.
   */
  useEffect(() => {
    if (entitiesAreStale) {
      return;
    }

    const selectedEntity = location.entity;
    const firstEntity = entities[0];
    const isValid = entities.some(({ pk }) => pk === selectedEntity);

    const stringNotFound = requestedEntityLocation?.pk === selectedEntity;

    if ((!selectedEntity || !isValid) && firstEntity && !stringNotFound) {
      // Replace the last history item instead of pushing a new one.
      selectEntity(firstEntity, true);

      // Only do this the very first time entities are loaded.
      if (fetchCount === 1 && selectedEntity && !isValid) {
        showNotification(ENTITY_NOT_FOUND);
      }
    }
  });

  // Log UX action when authenticated user loads page with search parameters
  useEffect(() => {
    if (isAuthUser && location.search) {
      logUXAction(
        'Load: String list with search parameter',
        'Search Options Statistics',
        {
          search_exclude_source_strings:
            location.search_exclude_source_strings ??
            DEFAULT_SEARCH_OPTIONS.search_exclude_source_strings,
          search_identifiers:
            location.search_identifiers ??
            DEFAULT_SEARCH_OPTIONS.search_identifiers,
          search_match_case:
            location.search_match_case ??
            DEFAULT_SEARCH_OPTIONS.search_match_case,
          search_match_whole_word:
            location.search_match_whole_word ??
            DEFAULT_SEARCH_OPTIONS.search_match_whole_word,
          search_rejected_translations:
            location.search_rejected_translations ??
            DEFAULT_SEARCH_OPTIONS.search_rejected_translations,
        },
      );
    }
  }, [
    isAuthUser,
    location.search,
    location.search_exclude_source_strings,
    location.search_identifiers,
    location.search_match_case,
    location.search_match_whole_word,
    location.search_rejected_translations,
  ]);

  // Whenever the route changes, we want to verify that the user didn't
  // change locale, project, resource... If they did, then we'll have
  // to reset the current list of entities, in order to start a fresh
  // list and hide the previous entities.
  //
  // Notes:
  //  * It might seem to be an anti-pattern to change the state after the
  //    component has rendered, but that's actually the easiest way to
  //    implement that feature.
  //  * Other solutions might involve using `history.listen` to trigger
  //    an action on each location change.
  //  * I haven't been able to figure out how to test this feature. It
  //    is possible that going for another possible solutions will make
  //    testing easier, which would be very desirable.
  //
  // `listKey` covers the same location fields as the dependency list it
  // replaced, deliberately not the selected entity. It is unused in the body:
  // it is a dependency so that changing any of those fields triggers the reset.
  useEffect(() => {
    if (mounted.current) {
      dispatch(resetEntities());
    }
  }, [dispatch, listKey]);

  const scrollToSelected = useCallback(() => {
    if (!mounted.current) {
      return;
    }
    scrollIntoView(list.current?.querySelector('li.selected'));
  }, []);

  // Scroll to selected entity when entity changes
  useEffect(scrollToSelected, [location.entity]);

  // Jump to the selected entity instead of a smooth scroll
  // because the previous page loading can cut it.
  const prevEntityCount = usePrevious(entities.length);
  useLayoutEffect(() => {
    if (mounted.current && !prevEntityCount && entities.length > 0) {
      list.current
        ?.querySelector('li.selected')
        ?.scrollIntoView?.({ block: 'nearest' });
    }
  }, [entities.length]);

  // Need to keep the entities on screen in place.
  // Hence scroll as far as the formerly first entity moved.
  const entitiesRef = useRef<HTMLUListElement>(null);
  const firstEntity = useRef<{ page: number; pk: number; top: number } | null>(
    null,
  );
  useLayoutEffect(() => {
    const root = list.current;
    const rows = entitiesRef.current?.children;
    const prev = firstEntity.current;
    firstEntity.current = null;
    if (!root || !rows?.length) {
      return;
    }

    const top = (row: Element) =>
      row.getBoundingClientRect().top -
      root.getBoundingClientRect().top +
      root.scrollTop;

    if (prev && firstPage < prev.page) {
      const row = rows.item(entities.findIndex(({ pk }) => pk === prev.pk));
      if (row) {
        root.scrollTop += top(row) - prev.top;
      }
    }
    firstEntity.current = {
      page: firstPage,
      pk: entities[0].pk,
      top: top(rows[0]),
    };
  }, [entities, firstPage]);

  const { code } = useContext(Locale);
  const getSiblingEntities_ = useCallback(
    (entity: number) => dispatch(getSiblingEntities(entity, code)),
    [dispatch, code],
  );

  const toggleForBatchEditing = useCallback(
    (entity: number, shiftKeyPressed: boolean) => {
      checkUnsavedChanges(() => {
        // If holding Shift, check all entities in the entity list between the
        // lastCheckedEntity and the entity if entity not checked. If entity
        // checked, uncheck all entities in-between.
        if (shiftKeyPressed && batchactions.lastCheckedEntity) {
          const entityListIds = entities.map((e) => e.pk);
          const start = entityListIds.indexOf(entity);
          const end = entityListIds.indexOf(batchactions.lastCheckedEntity);

          const entitySelection = entityListIds.slice(
            Math.min(start, end),
            Math.max(start, end) + 1,
          );

          if (batchactions.entities.includes(entity)) {
            dispatch(uncheckSelection(entitySelection, entity));
          } else {
            dispatch(checkSelection(entitySelection, entity));
          }
        } else {
          dispatch(toggleSelection(entity));
        }
      });
    },
    [batchactions, dispatch, entities, store],
  );

  const getMoreEntities = useCallback(() => {
    if (!fetching) {
      dispatch(getEntities(location, lastPage ? lastPage + 1 : undefined));
    }
  }, [dispatch, fetching, location, lastPage]);

  const getPreviousEntities = useCallback(() => {
    if (!fetching) {
      dispatch(getEntities(location, firstPage - 1));
    }
  }, [dispatch, fetching, location, firstPage]);

  // Must be after other useEffect() calls, as they are run in order during mount
  useEffect(() => {
    mounted.current = true;
  }, []);

  const hasPrevious = firstPage > 1;

  const [sentryRef, { rootRef }] = useInfiniteScroll({
    loading: fetching,
    hasNextPage: hasMore,
    onLoadMore: getMoreEntities,
    rootMargin: '0px 0px 600px 0px',
  });
  const [previousSentryRef, { rootRef: previousRootRef }] = useInfiniteScroll({
    loading: fetching,
    hasNextPage: hasPrevious,
    onLoadMore: getPreviousEntities,
    rootMargin: '600px 0px 0px 0px',
  });
  useEffect(() => {
    rootRef(list.current);
    previousRootRef(list.current);
  }, [list.current]);

  if (entities.length === 0 && !hasMore) {
    // When there are no results for the current search.
    return (
      <div className='entities unselectable' ref={list}>
        <h3 className='no-results'>
          <div className='fas fa-exclamation-circle'></div>
          No results
        </h3>
      </div>
    );
  }

  return (
    <div className='entities unselectable' ref={list}>
      {hasPrevious && (
        <SkeletonLoader items={entities} sentryRef={previousSentryRef} />
      )}
      <ul ref={entitiesRef}>
        {entities.map((entity) => (
          <Entity
            key={entity.pk}
            checkedForBatchEditing={batchactions.entities.includes(entity.pk)}
            toggleForBatchEditing={toggleForBatchEditing}
            entity={entity}
            isReadOnlyEditor={entity.readonly || !isAuthUser}
            selected={!selectedEntitiesCount && entity.pk === location.entity}
            saveState={getSaveState(entity.pk, savedEntity)}
            selectEntity={selectEntity}
            getSiblingEntities={getSiblingEntities_}
            parameters={location}
          />
        ))}
      </ul>
      {hasMore && <SkeletonLoader items={entities} sentryRef={sentryRef} />}
      {selectedEntitiesCount === 0 || windowWidth !== 'narrow' ? null : (
        <EntitiesToolbar
          count={selectedEntitiesCount}
          onEdit={showBatchActions}
          onClear={quitBatchActions}
        />
      )}
    </div>
  );
}
