import React, {
  createContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

const SAVED_DURATION = 4000;

export type SavedEntity = Readonly<{
  saving: number | null;
  saved: number | null;
}>;

export type SavedEntityActions = Readonly<{
  startSaving(entity: number): void;
  endSaving(entity: number, saved: boolean): void;
}>;

const initSavedEntity: SavedEntity = { saving: null, saved: null };

export const SavedEntity = createContext(initSavedEntity);

export const SavedEntityActions = createContext<SavedEntityActions>({
  startSaving: () => {},
  endSaving: () => {},
});

export function SavedEntityProvider({
  children,
}: {
  children: React.ReactElement;
}) {
  const [state, setState] = useState(initSavedEntity);
  const timeout = useRef(0);

  const actions = useMemo<SavedEntityActions>(
    () => ({
      startSaving: (entity) =>
        setState((prev) => ({
          saving: entity,
          saved: prev.saved === entity ? null : prev.saved,
        })),

      endSaving(entity, saved) {
        if (saved) {
          window.clearTimeout(timeout.current);
          timeout.current = window.setTimeout(
            () => setState((prev) => ({ ...prev, saved: null })),
            SAVED_DURATION,
          );
        }
        setState((prev) => ({
          saving: prev.saving === entity ? null : prev.saving,
          saved: saved ? entity : prev.saved,
        }));
      },
    }),
    [],
  );

  useEffect(() => () => window.clearTimeout(timeout.current), []);

  return (
    <SavedEntityActions.Provider value={actions}>
      <SavedEntity.Provider value={state}>{children}</SavedEntity.Provider>
    </SavedEntityActions.Provider>
  );
}
