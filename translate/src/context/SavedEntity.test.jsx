import React, { useContext } from 'react';
import { act, render } from '@testing-library/react';
import { vi } from 'vitest';

import {
  SavedEntity,
  SavedEntityActions,
  SavedEntityProvider,
} from './SavedEntity';

function mountSpy() {
  const result = {};
  const Spy = () => {
    result.state = useContext(SavedEntity);
    result.actions = useContext(SavedEntityActions);
    return null;
  };
  render(
    <SavedEntityProvider>
      <Spy />
    </SavedEntityProvider>,
  );
  return result;
}

describe('<SavedEntityProvider>', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('starts with no entity being saved or saved', () => {
    const result = mountSpy();
    expect(result.state).toEqual({
      saving: null,
      saved: null,
      justSaved: false,
    });
  });

  it('tracks the entity whose translation is being saved', () => {
    const result = mountSpy();
    act(() => result.actions.startSaving(1));
    expect(result.state).toEqual({ saving: 1, saved: null, justSaved: false });
  });

  it('marks the saved entity, and ends its animation after a moment', () => {
    vi.useFakeTimers();
    const result = mountSpy();

    act(() => result.actions.startSaving(1));
    act(() => result.actions.endSaving(1, true));
    expect(result.state).toEqual({ saving: null, saved: 1, justSaved: true });

    act(() => vi.advanceTimersByTime(2000));
    expect(result.state).toEqual({ saving: null, saved: 1, justSaved: false });
  });

  it('keeps the last saved entity when saving another one fails', () => {
    const result = mountSpy();

    act(() => result.actions.startSaving(1));
    act(() => result.actions.endSaving(1, true));
    act(() => result.actions.startSaving(2));
    act(() => result.actions.endSaving(2, false));

    expect(result.state).toMatchObject({ saving: null, saved: 1 });
  });

  it('moves the mark to the next saved entity and restarts its animation', () => {
    vi.useFakeTimers();
    const result = mountSpy();

    act(() => result.actions.endSaving(1, true));
    act(() => vi.advanceTimersByTime(1500));
    act(() => result.actions.endSaving(2, true));
    expect(result.state).toEqual({ saving: null, saved: 2, justSaved: true });

    act(() => vi.advanceTimersByTime(1500));
    expect(result.state.justSaved).toBe(true);

    act(() => vi.advanceTimersByTime(500));
    expect(result.state.justSaved).toBe(false);
  });

  it('does not stop tracking another entity that is being saved', () => {
    const result = mountSpy();

    act(() => result.actions.startSaving(2));
    act(() => result.actions.endSaving(1, false));

    expect(result.state.saving).toBe(2);
  });
});
