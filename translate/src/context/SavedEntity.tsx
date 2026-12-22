import React, {
  createContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

const JUST_SAVED_TIME = 2000;

export type SavedEntity = Readonly<{
  saving: number | null;
  saved: number | null;
  justSaved: boolean;
}>;

export type SavedEntityActions = Readonly<{
  startSaving(entity: number): void;
  endSaving(entity: number, saved: boolean): void;
}>;

const initSavedEntity: SavedEntity = {
  saving: null,
  saved: null,
  justSaved: false,
};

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
        setState((prev) => ({ ...prev, saving: entity })),

      endSaving(entity, saved) {
        if (saved) {
          window.clearTimeout(timeout.current);
          timeout.current = window.setTimeout(
            () => setState((prev) => ({ ...prev, justSaved: false })),
            JUST_SAVED_TIME,
          );
        }
        setState((prev) => ({
          saving: prev.saving === entity ? null : prev.saving,
          saved: saved ? entity : prev.saved,
          justSaved: saved || prev.justSaved,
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
