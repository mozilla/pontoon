import { Localized } from '@fluent/react';
import type { Pattern } from '@mozilla/l10n';
import parse from 'html-react-parser';
import React, { Fragment, useContext, useLayoutEffect } from 'react';
// @ts-expect-error Working types are unavailable for react-linkify 0.2.2
import Linkify from 'react-linkify';

import type { Entity } from '~/api/entity';
import { Locale } from '~/context/Locale';
import type { TeamCommentState } from '~/modules/teamcomments';
import { type MessageEntry, parseEntry } from '~/utils/message';

import { FluentAttribute } from './FluentAttribute';
import { Property } from './Property';

import './Metadata.css';

type Props = {
  entity: Entity;
  teamComments: TeamCommentState;
  navigateToPath: (path: string) => void;
};

const Datum = ({
  children,
  className,
  id,
  title,
}: {
  children: React.ReactNode;
  className?: string;
  id: string;
  title: string;
}) =>
  children ? (
    <Localized id={'entitydetails-Metadata--' + id} attrs={{ title: true }}>
      <Property title={title} className={className ?? 'comment'}>
        <Linkify properties={{ target: '_blank', rel: 'noopener noreferrer' }}>
          {children}
        </Linkify>
      </Property>
    </Localized>
  ) : null;

function PinnedComments({ teamComments }: { teamComments: TeamCommentState }) {
  /* We can safely use parse with pinned comment content as it is
   * sanitized when coming from the DB. See:
   *   - pontoon.base.forms.AddCommentForm(}
   *   - pontoon.base.forms.HtmlField()
   */
  return (
    <>
      {teamComments?.comments
        .filter((comment) => comment.pinned)
        .map(({ content, id }) => (
          <Datum id='pinned-comment' key={id} title='PINNED COMMENT'>
            {parse(content)}
          </Datum>
        ))}
    </>
  );
}

function EntityComment({ comment }: { comment: string }) {
  // Remove any max length instructions
  return (
    <Datum id='comment' title='COMMENT'>
      {comment?.replace(/^MAX_LENGTH.*\n?/, '')}
    </Datum>
  );
}

function GroupComment({ comment }: { comment: string | undefined }) {
  return !comment ? null : (
    <Datum id='group-comment' title='GROUP COMMENT'>
      {comment}
    </Datum>
  );
}

function EntityCreatedDate({ dateCreated }: { dateCreated: string }) {
  // Create date and time formatters
  const dateFormatter = new Intl.DateTimeFormat('en-US', {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
  });
  const timeFormatter = new Intl.DateTimeFormat('en-US', {
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  });

  // Create a Date object from the dateCreated string
  const date = new Date(dateCreated);

  // Format the date and time
  const formattedDate = dateFormatter.format(date);
  const formattedTime = timeFormatter.format(date);

  // Combine the formatted date and time into one string
  const formattedDateTime = `${formattedDate} ${formattedTime}`;

  return (
    <Datum id='entity-created-date' title='CREATED'>
      {formattedDateTime}
    </Datum>
  );
}

function ResourceComment({ comment }: { comment: string | undefined }) {
  const ref = React.useRef<HTMLDivElement>(null);
  const [overflow, setOverflow] = React.useState(false);
  const [expand, setExpand] = React.useState(false);

  useLayoutEffect(() => {
    const body = ref.current?.querySelector<HTMLDivElement>('.comment');
    if (body && body.scrollWidth > body.offsetWidth) {
      setOverflow(true);
    }
  }, []);

  return !comment ? null : (
    <div className='resource-comment' ref={ref}>
      <Datum
        className={expand ? 'comment expanded' : 'comment'}
        id='resource-comment'
        title='RESOURCE COMMENT'
      >
        {comment}
      </Datum>
      {overflow && !expand && (
        <Localized id='entitydetails-Metadata--see-more'>
          <button onClick={() => setExpand(true)}>See More</button>
        </Localized>
      )}
    </div>
  );
}

function SourceReferences({ meta }: { meta: Entity['meta'] }) {
  if (!meta) {
    return null;
  }
  const refs = meta
    .filter((m) => m[0] === 'reference')
    .map((m) => (
      <li key={m[1]}>
        <span className='title'>#:</span>
        {m[1]}
      </li>
    ));
  return refs.length > 0 ? <ul>{refs}</ul> : null;
}

function SourceExamples({ entry }: { readonly entry: MessageEntry | null }) {
  const msg = entry?.value;
  if (!msg || Array.isArray(msg)) {
    return null;
  }

  const sources = new Map<string, string>();
  const add = (pattern: Pattern): void => {
    for (const ph of pattern) {
      if (typeof ph !== 'string' && ph.$) {
        const source = ph.attr?.source;
        if (source && typeof source === 'string') {
          sources.set(ph.$, source);
        }
      }
    }
  };

  if (msg.msg) {
    add(msg.msg);
  } else {
    for (const v of msg.alt) {
      add(v.pat);
    }
  }
  if (!sources.size) {
    return null;
  }

  const examples: string[] = [];
  for (const [name, exp] of Object.entries(msg.decl)) {
    const example = exp.attr?.example;
    const source = sources.get(name);
    if (typeof example === 'string' && source) {
      examples.push(`${source}: ${example}`);
    }
  }

  return examples.length ? (
    <Datum
      className='placeholder'
      id='placeholder'
      title='PLACEHOLDER EXAMPLES'
    >
      {examples.join(', ')}
    </Datum>
  ) : null;
}

const EntityContext = ({
  entity: { format, key, path, project, pk },
  localeCode,
  navigateToPath,
}: {
  entity: Entity;
  localeCode: string;
  navigateToPath: (path: string) => void;
}) => {
  // The first key part of gettext entities is the source string
  const keyParts = key
    .filter((_, i) => i !== 0 || format !== 'gettext')
    .toReversed();

  return (
    <Localized id='entitydetails-Metadata--context' attrs={{ title: true }}>
      <Property title='CONTEXT' className='context'>
        {keyParts.length > 0 && (
          <>
            <a
              href={`/entities/${pk}/`}
              target='_blank'
              rel='noopener noreferrer'
              className='entity-key'
            >
              {keyParts.map((k, i) => (
                <Fragment key={i}>
                  {i > 0 && <span className='divider'>&bull;</span>}
                  {k}
                </Fragment>
              ))}
            </a>
            <span className='divider'>&bull;</span>
          </>
        )}
        <a
          href={`/${localeCode}/${project.slug}/${path}/?string=${pk}`}
          onClick={(ev) => {
            ev.preventDefault();
            const { pathname, search } = ev.currentTarget;
            navigateToPath(pathname + search);
          }}
          className='resource-path'
        >
          {path}
        </a>
        <span className='divider'>&bull;</span>
        <a href={`/${localeCode}/${project.slug}/`}>{project.name}</a>
      </Property>
    </Localized>
  );
};

/**
 * Component showing metadata of an entity.
 *
 * Shows:
 *  - the original string
 *  - a comment (if any)
 *  - a group comment (if any)
 *  - a resource comment (if any)
 *  - a context (if any)
 *  - a list of source files (if any)
 *  - a link to the resource
 *  - a link to the project
 */
export function Metadata({
  entity,
  navigateToPath,
  teamComments,
}: Props): React.ReactElement {
  const { code } = useContext(Locale);
  const entry = parseEntry(entity.format, entity.original);

  return (
    <div className='metadata'>
      <PinnedComments teamComments={teamComments} />
      <EntityComment comment={entity.comment} />
      <GroupComment comment={entity.group_comment} />
      <ResourceComment comment={entity.resource_comment} key={entity.pk} />
      <FluentAttribute entry={entry} />
      <SourceReferences meta={entity.meta} />
      <SourceExamples entry={entry} />
      <EntityContext
        entity={entity}
        localeCode={code}
        navigateToPath={navigateToPath}
      />
      <EntityCreatedDate dateCreated={entity.date_created} />
    </div>
  );
}
