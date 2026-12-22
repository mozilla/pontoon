import { Localized } from '@fluent/react';
import classNames from 'classnames';
import React, { useCallback, useContext, useState } from 'react';

import type { Entity as EntityType } from '~/api/entity';
import { EntitiesList } from '~/context/EntitiesList';
import { Locale } from '~/context/Locale';
import type { Location } from '~/context/Location';
import { useTranslationStatus } from '~/modules/entities/useTranslationStatus';
import { Translation } from '~/modules/translation';
import { useTranslator } from '~/hooks/useTranslator';
import {
  messageEntryFromEntity,
  messageEntryFromEntityTranslation,
} from '~/utils/message/fromEntity';

import './Entity.css';

/**
 * The entity's part in saving translations:
 *   - "saving": its translation is being saved or approved
 *   - "just-saved": its translation was saved a moment ago
 *   - "saved": its translation was saved last, before moving on to the next string
 */
export type SaveState = 'saving' | 'just-saved' | 'saved' | null;

type Props = {
  checkedForBatchEditing: boolean;
  toggleForBatchEditing: (entityPK: number, shiftPressed: boolean) => void;
  entity: EntityType;
  isReadOnlyEditor: boolean;
  selected: boolean;
  saveState: SaveState;
  selectEntity: (entity: EntityType) => void;
  getSiblingEntities: (entityPK: number) => void;
  parameters: Location;
};

/**
 * Displays a single Entity as a list element.
 *
 * The format of this element is: "[Status] Source (Translation)"
 *
 * "Status" is the current status of the translation. Can be:
 *   - "errors": one of the plural forms has errors and is approved, pretranslated or fuzzy
 *   - "warnings": one of the plural forms has warnings and is approved, pretranslated or fuzzy
 *   - "approved": all plural forms are approved and don't have errors or warnings
 *   - "pretranslated": all plural forms are pretranslated and don't have errors or warnings
 *   - "missing": none of the plural forms have an approved or pretranslated translation
 *
 * "Source" is the original string from the project. Usually it's the en-US string.
 *
 * "Translation" is the current "best" translation. It shows either the approved,
 * pretranslated or fuzzy translation, or the last suggested translation.
 */
export function Entity({
  checkedForBatchEditing,
  entity,
  getSiblingEntities,
  isReadOnlyEditor,
  parameters,
  saveState,
  selected,
  selectEntity,
  toggleForBatchEditing,
}: Props): React.ReactElement<'li'> {
  const isTranslator = useTranslator(entity);
  const [areSiblingsActive, setSiblingsActive] = useState(false);
  const entitiesList = useContext(EntitiesList);

  const handleSelectEntity = useCallback(
    (ev: React.MouseEvent) => {
      if (
        !(
          ev.target instanceof HTMLElement &&
          ev.target.classList.contains('status')
        )
      ) {
        selectEntity(entity);
        entitiesList.show(false);
      }
    },
    [entity, selectEntity],
  );

  const showSiblingEntities = useCallback(
    (ev: React.MouseEvent) => {
      ev.stopPropagation();
      getSiblingEntities(entity.pk);
      setSiblingsActive(true);
    },
    [getSiblingEntities, entity.pk],
  );

  const handleForBatchEditing = useCallback(
    (ev: React.MouseEvent) => {
      if (isTranslator && !isReadOnlyEditor) {
        ev.stopPropagation();
        toggleForBatchEditing(entity.pk, ev.shiftKey);
      }
    },
    [entity, isReadOnlyEditor, isTranslator, toggleForBatchEditing],
  );

  const showSiblingEntitiesButton = () => {
    const { search, status, extra, tag, time, created_time, author } =
      parameters;
    return (
      search ||
      status != null ||
      extra != null ||
      tag != null ||
      time != null ||
      created_time != null ||
      author != null
    );
  };

  const { code, direction, script } = useContext(Locale);

  const status = useTranslationStatus(entity);
  const cn = classNames(
    'entity',
    status,
    selected && 'selected',
    isTranslator && !isReadOnlyEditor && 'batch-editable',
    checkedForBatchEditing && 'checked',
    entity.isSibling && 'sibling',
    saveState,
  );

  return (
    <Localized
      id='entitieslist-Entity--listitem-label'
      attrs={{ 'aria-label': true }}
      vars={{ original: entity.original }}
    >
      <li className={cn} role='button' onClick={handleSelectEntity}>
        <span
          className='status fas'
          role='checkbox'
          aria-selected={checkedForBatchEditing}
          onClick={handleForBatchEditing}
        />
        {selected && !entity.isSibling ? (
          <div>
            {!areSiblingsActive && showSiblingEntitiesButton() && (
              <Localized id='entitieslist-Entity--sibling-strings-title'>
                <i
                  className={'sibling-entities-icon fas fa-expand-arrows-alt'}
                  title='Click to reveal sibling strings'
                  onClick={showSiblingEntities}
                ></i>
              </Localized>
            )}
          </div>
        ) : null}
        <div>
          <p className='source-string'>
            <Translation
              entry={messageEntryFromEntity(entity)}
              search={
                parameters.search_exclude_source_strings
                  ? null
                  : parameters.search
              }
            />
          </p>
          <p
            className='translation-string'
            dir={direction}
            lang={code}
            data-script={script}
          >
            <Translation
              entry={messageEntryFromEntityTranslation(entity)}
              search={parameters.search}
            />
          </p>
          <div className='indicator fas fa-chevron-right'></div>
        </div>
      </li>
    </Localized>
  );
}
