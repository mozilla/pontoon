import React from 'react';

import { OtherLocales } from './OtherLocales';
import { render } from '@testing-library/react';
import { createReduxStore, mountComponentWithStore } from '../../../test/store';
import { MockLocalizationProvider } from '../../../test/utils';

describe('<OtherLocales>', () => {
  it('shows the correct number of translations', () => {
    const otherlocales = {
      translations: [
        {
          locale: {
            code: 'ar',
          },
        },
        {
          locale: {
            code: 'br',
          },
        },
        {
          locale: {
            code: 'cr',
          },
        },
      ],
    };
    const params = {
      locale: 'kg',
      project: 'tmo',
    };
    const user = {};
    const store = createReduxStore();
    const testTitle = 'test-title';
    const resources = `otherlocales-Translation--copy =
                        .title = ${testTitle}`;
    const { getAllByTitle } = mountComponentWithStore(
      OtherLocales,
      store,
      {
        entity: { format: '' },
        otherlocales: otherlocales,
        parameters: params,
        user,
      },
      undefined,
      resources,
    );

    expect(getAllByTitle(testTitle)).toHaveLength(3);
  });

  it('links to the page with translations in all locales', () => {
    const { getByRole } = mountComponentWithStore(
      OtherLocales,
      createReduxStore(),
      {
        entity: { pk: 42, format: '' },
        otherlocales: { translations: [{ locale: { code: 'ar' } }] },
        parameters: { locale: 'kg', project: 'tmo' },
      },
      undefined,
      'otherlocales-OtherLocales--all-translations = test-link',
    );

    const link = getByRole('link', { name: 'test-link' });
    expect(link).toHaveAttribute('href', '/entities/42/');
    expect(link).toHaveAttribute('target', '_blank');
  });

  it('returns null while otherlocales are loading', () => {
    const otherlocales = {
      fetching: true,
    };
    const user = {};
    const { container } = render(
      <OtherLocales otherlocales={otherlocales} user={user} />,
    );

    expect(container).toBeEmptyDOMElement();
  });

  it('renders a no results message if otherlocales is empty', () => {
    const message = 'test-message';
    const otherlocales = {
      fetching: false,
      translations: [],
    };
    const user = {};
    const { container, getByText } = render(
      <MockLocalizationProvider
        resources={[`history-History--no-translations = ${message}`]}
      >
        <OtherLocales otherlocales={otherlocales} user={user} />,
      </MockLocalizationProvider>,
    );
    getByText(message);
    expect(container.querySelector('header')).toBeNull();
  });
});
