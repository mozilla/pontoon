import { Localized } from '@fluent/react';
import React, { useContext } from 'react';
import useInfiniteScroll from 'react-infinite-scroll-hook';
import { MachineryTranslations } from '~/context/MachineryTranslations';
import { SearchData } from '~/context/SearchData';

import { MachinerySkeletonLoader } from '~/modules/loaders/';
import './Machinery.css';
import {
  ComposedTranslationComponent,
  MachineryTranslationComponent,
} from './MachineryTranslation';

/**
 * Show translations from machines.
 *
 * Shows a sorted list of translations for the same original string, or similar
 * strings, coming from various sources like Translation Memory or
 * third-party Machine Translation.
 */
export function Machinery(): React.ReactElement<'section'> {
  const {
    fetching: machineryFetching,
    source,
    composed,
    translations,
  } = useContext(MachineryTranslations);
  const { fetching, hasMore, input, query, results, setInput, getResults } =
    useContext(SearchData);
  const isConcordanceSearchActive = query.trim().length > 0;

  const [sentryRef, { rootRef }] = useInfiniteScroll({
    loading: fetching,
    hasNextPage: hasMore,
    onLoadMore: getResults,
    rootMargin: '0px 0px 400px 0px',
  });

  return (
    <section className='machinery'>
      <div className='search-wrapper clearfix'>
        {/* Magnifier on the left like other search fields, submitting while
            the input differs from the query; clearing sits on the right */}
        <label htmlFor='machinery-search'>
          {input && input !== query ? (
            <button className='fas fa-search' onClick={getResults}></button>
          ) : (
            <div className='fas fa-search'></div>
          )}
        </label>
        {query && !(input && input !== query) ? (
          <button
            className='clear fas fa-times'
            onClick={() => {
              setInput('');
              getResults();
            }}
          ></button>
        ) : null}
        <form
          onSubmit={(ev) => {
            ev.preventDefault();
            getResults();
          }}
        >
          <Localized
            id='machinery-Machinery--search-placeholder'
            attrs={{ placeholder: true }}
          >
            <input
              autoComplete='off'
              id='machinery-search'
              onChange={(ev) => setInput(ev.target.value)}
              placeholder='Concordance Search'
              type='search'
              value={input}
            />
          </Localized>
        </form>
      </div>
      <div className='list-wrapper' ref={rootRef}>
        {isConcordanceSearchActive ? (
          <ul>
            {results.map((result, index) => (
              <MachineryTranslationComponent
                index={index}
                sourceString={query}
                translation={result}
                key={index}
              />
            ))}
          </ul>
        ) : (
          // Composed suggestions render first, ahead of the per-leaf matches;
          // the selection index runs across both lists as one.
          <ul>
            {composed.map((translation, index) => (
              <ComposedTranslationComponent
                index={index}
                translation={translation}
                key={`composed-${index}`}
              />
            ))}
            {translations.map((translation, index) => (
              <MachineryTranslationComponent
                index={composed.length + index}
                sourceString={source}
                translation={translation}
                key={index}
              />
            ))}
          </ul>
        )}
        {machineryFetching && <MachinerySkeletonLoader items={[]} />}
        {(fetching || hasMore) && (
          <MachinerySkeletonLoader items={results} sentryRef={sentryRef} />
        )}
      </div>
    </section>
  );
}
