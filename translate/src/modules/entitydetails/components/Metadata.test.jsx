import React from 'react';
import { Provider } from 'react-redux';

import { Locale } from '~/context/Locale';
import { createReduxStore } from '~/test/store';
import { MockLocalizationProvider } from '~/test/utils';

import { Metadata } from './Metadata';
import { fireEvent, render } from '@testing-library/react';
import { vi } from 'vitest';

const SRC_LOC = 'file_source.rs:31';

const ENTITY = {
  pk: 42,
  key: [],
  original: 'le test',
  comment: 'my comment',
  path: 'path/to/RESOURCE',
  meta: [['reference', SRC_LOC]],
  translation: { string: 'the test' },
  project: {
    slug: 'callme',
    name: 'CallMe',
  },
  date_created: new Date().toISOString(),
};

const LOCALE = {
  code: 'kg',
  cldrPlurals: [1, 3, 5],
};

const TERMS = {
  fetching: false,
  entity: 0,
  terms: [],
};

const USER = {
  user: 'A_Ludgate',
};
const entityCommentTitle = 'COMMENT';

function createMetadata(entity = ENTITY, navigateToPath = () => {}) {
  const store = createReduxStore({ user: USER });
  return render(
    <Provider store={store}>
      <MockLocalizationProvider>
        <Locale.Provider value={LOCALE}>
          <Metadata
            entity={entity}
            terms={TERMS}
            user={USER}
            navigateToPath={navigateToPath}
          />
        </Locale.Provider>
      </MockLocalizationProvider>
    </Provider>,
  );
}

describe('<Metadata>', () => {
  it('renders correctly', () => {
    const { getByText } = createMetadata();

    getByText(SRC_LOC);
    getByText(entityCommentTitle);
    getByText(ENTITY.comment);
    getByText(ENTITY.path);
  });

  it('does not require a comment', () => {
    const { getByText, queryByText } = createMetadata({
      ...ENTITY,
      comment: '',
    });
    getByText(SRC_LOC);
    expect(queryByText(entityCommentTitle)).toBeNull();
  });

  it('does not require a source', () => {
    const { queryByText, getByText } = createMetadata({ ...ENTITY, meta: [] });
    expect(queryByText(SRC_LOC)).toBeNull();
    getByText(entityCommentTitle);
    getByText(ENTITY.comment);
  });

  it('retains the string id in the resource path link', () => {
    const navigateToPath = vi.fn();
    const { container } = createMetadata(ENTITY, navigateToPath);

    const link = container.querySelector('a.resource-path');
    const target = `/${LOCALE.code}/${ENTITY.project.slug}/${ENTITY.path}/?string=${ENTITY.pk}`;
    expect(link.getAttribute('href')).toBe(target);

    fireEvent.click(link);
    expect(navigateToPath).toHaveBeenCalledWith(target);
  });

  it('links the entity key to the page with all translations', () => {
    const { container } = createMetadata({
      ...ENTITY,
      format: 'ini',
      key: ['section', 'name'],
    });

    const link = container.querySelector('a.entity-key');
    expect(link.textContent).toBe('name•section');
    expect(link.getAttribute('href')).toBe(`/entities/${ENTITY.pk}/`);
    expect(link.getAttribute('target')).toBe('_blank');
  });

  it('links the context of gettext strings, without the source string', () => {
    const { container } = createMetadata({
      ...ENTITY,
      format: 'gettext',
      key: ['le test', 'my context'],
    });

    const link = container.querySelector('a.entity-key');
    expect(link.textContent).toBe('my context');
    expect(link.getAttribute('href')).toBe(`/entities/${ENTITY.pk}/`);
  });

  it('does not add an entity key link to gettext strings without context', () => {
    const { container } = createMetadata({
      ...ENTITY,
      format: 'gettext',
      key: ['le test'],
    });

    expect(container.querySelector('a.entity-key')).toBeNull();
    expect(container.querySelector('.context .content').textContent).toBe(
      `${ENTITY.path}•${ENTITY.project.name}`,
    );
  });

  it('finds examples for placeholders with source', () => {
    const { container } = createMetadata({
      ...ENTITY,
      format: 'webext',
      original: `
        .local $MAXIMUM = {$arg2 @source=|$2| @example=5}
        .local $REMAINING = {$arg1 @source=|$1| @example=1}
        {{{$REMAINING @source=|$REMAINING$|}/{$MAXIMUM @source=|$MAXIMUM$|} masks available.}}`,
    });

    expect(
      container.querySelector('div.placeholder .content').textContent,
    ).toBe('$MAXIMUM$: 5, $REMAINING$: 1');
  });

  it('only shows examples for placeholders with source and example', () => {
    const { container } = createMetadata({
      ...ENTITY,
      format: 'webext',
      original: `
        .local $MAXIMUM = {$arg2 @source=|$2|}
        .local $REMAINING = {$arg1 @source=|$1| @example=1}
        {{{$REMAINING}/{$MAXIMUM @source=|$MAXIMUM$|} masks available.}}`,
    });

    expect(container.querySelector('div.placeholder')).toBeNull();
  });
});
