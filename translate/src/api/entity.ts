import { Location } from '~/context/Location';
import { SEARCH_OPTION_KEYS } from '~/modules/search/constants';

import { GET, POST } from './utils/base';
import { getCSRFToken } from './utils/csrfToken';
import { keysToCamelCase } from './utils/keysToCamelCase';
import type {
  APIStats,
  EntityTranslation,
  HistoryTranslation,
} from './translation';
import type { BatchBadgeUpdate } from '../modules/batchactions/actions';
import { Message } from '@mozilla/l10n';

/**
 * String that needs to be translated, along with its current metadata,
 * and its currently accepted translations.
 */
export type Entity = {
  readonly pk: number;
  readonly key: string[];
  readonly format: string;
  readonly date_created: string;
  readonly path: string;
  readonly project: Record<string, any>;
  readonly comment: string;
  readonly original: string;
  readonly value: Message;
  readonly properties?: Record<string, Message>;
  readonly group_comment?: string;
  readonly resource_comment?: string;
  readonly meta?: Array<[key: string, value: string]>;
  readonly readonly?: boolean;
  readonly isSibling?: boolean;
  readonly machinery_value?: Message;
  readonly machinery_properties?: Record<string, Message>;
  readonly translation?: EntityTranslation;
};

/**
 * Lists of preceding and succeeding entities
 */
export type EntitySiblings = {
  readonly preceding: Array<Entity>;
  readonly succeeding: Array<Entity>;
};

type BatchEditResponse =
  | {
      count: number;
      invalid_translation_count?: number;
      badge_update?: BatchBadgeUpdate;
    }
  | { status: 'started' }
  | { error: true };

export type PretranslateStatus = {
  in_progress: boolean;
  result:
    | { count: number; invalid_translation_count: number }
    | { error: true }
    | null;
};

export async function fetchPretranslateStatus(
  locale: string,
): Promise<PretranslateStatus> {
  const search = new URLSearchParams({ locale });
  return GET('/batch-pretranslate-status/', search);
}

export async function batchEditEntities(
  action:
    | 'approve'
    | 'reject'
    | 'replace'
    | 'copy_from_locale'
    | 'pretranslate',
  locale: string,
  entityIds: number[],
  find: string | undefined,
  replace: string | undefined,
  otherLocale?: string,
): Promise<BatchEditResponse> {
  const csrfToken = getCSRFToken();
  const payload = new FormData();
  payload.append('csrfmiddlewaretoken', csrfToken);
  payload.append('action', action);
  payload.append('locale', locale);
  payload.append('entities', entityIds.join(','));
  if (find) {
    payload.append('find', find);
  }
  if (replace) {
    payload.append('replace', replace);
  }

  payload.append('other_locale', otherLocale ?? '');

  return await POST('/batch-edit-translations/', payload);
}

/** Where a requested string lives, when it isn't part of the results. */
export type RequestedEntityLocation = {
  readonly pk: number;
  readonly project: string;
  readonly project_name: string;
  readonly resource: string;
  readonly filters: readonly string[];
};

type EntitiesResponse =
  | {
      entities: Entity[];
      has_next?: boolean;
      page: number;
      stats: APIStats;
      requested_entity?: RequestedEntityLocation;
    }
  | { entities?: never; has_next: false; stats: object };

/**
 * Return a list of entities for a project and locale.
 *
 * Pass in a `resource` to restrict the list to a specific path.
 *
 * Without a `page`, the response has the page with the `location.entity`,
 * or the first page if that entity is not in the list.
 */
export async function fetchEntities(
  location: Location & { list: number[] },
): Promise<{ entities: Entity[]; stats: APIStats }>;
export async function fetchEntities(
  location: Location,
  page?: number,
  signal?: AbortSignal,
): Promise<EntitiesResponse>;
export async function fetchEntities(
  location: Location,
  page?: number,
  signal?: AbortSignal,
): Promise<EntitiesResponse | { entities: Entity[]; stats: APIStats }> {
  const payload = buildFetchPayload(location);
  if (page) {
    payload.append('page', String(page));
  }
  return await POST('/get-entities/', payload, { signal });
}

export async function fetchEntityIds(location: Location): Promise<number[]> {
  const payload = buildFetchPayload(location);
  payload.append('pk_only', 'true');
  const { entity_pks } = await POST('/get-entities/', payload);
  return Array.isArray(entity_pks) ? entity_pks : [];
}

function buildFetchPayload(
  location: Pick<Location, 'locale' | 'project' | 'resource'> &
    Partial<Location>,
): FormData {
  const { locale, project, resource, entity, list } = location;

  const payload = new FormData();
  payload.append('locale', locale);
  payload.append('project', project);
  if (resource !== 'all-resources') {
    payload.append('paths[]', resource);
  }

  if (list) {
    payload.append('entity_ids', list.join(','));
  }
  if (entity) {
    payload.append('entity', String(entity));
  }
  // Explicit values (true or false) are sent as-is; undefined (not provided in
  // the URL) are not sent so the backend can apply the default.
  for (const key of SEARCH_OPTION_KEYS) {
    const value = location[key];
    if (value !== undefined) {
      payload.append(key, String(value));
    }
  }
  for (const key of [
    'search',
    'status',
    'extra',
    'tag',
    'author',
    'time',
    'created_time',
    'reviewer',
    'review_time',
  ] as const) {
    const value = location[key];
    if (value) {
      payload.append(key, String(value));
    }
  }

  return payload;
}

export async function fetchSiblingEntities(
  entity: number,
  locale: string,
  signal?: AbortSignal,
): Promise<EntitySiblings> {
  const search = new URLSearchParams({ entity: String(entity), locale });
  return GET('/get-sibling-entities/', search, { signal });
}

export async function fetchEntityHistory(
  entity: number,
  locale: string,
): Promise<HistoryTranslation[]> {
  const search = new URLSearchParams({ entity: String(entity), locale });
  const results = await GET('/get-history/', search, { singleton: true });
  return Array.isArray(results) ? keysToCamelCase(results) : [];
}
