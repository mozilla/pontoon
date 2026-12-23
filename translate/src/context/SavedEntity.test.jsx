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
    expect(result.state).toEqual({ saving: null, saved: null });
  });

  it('tracks the entity whose translation is being saved', () => {
    const result = mountSpy();
    act(() => result.actions.startSaving(1));
    expect(result.state).toEqual({ saving: 1, saved: null });
  });

  it('marks the saved entity for a moment', () => {
    vi.useFakeTimers();
    const result = mountSpy();

    act(() => result.actions.startSaving(1));
    act(() => result.actions.endSaving(1, true));
    expect(result.state).toEqual({ saving: null, saved: 1 });

    act(() => vi.advanceTimersByTime(4000));
    expect(result.state).toEqual({ saving: null, saved: null });
  });

  it('does not mark an entity whose save failed', () => {
    const result = mountSpy();

    act(() => result.actions.startSaving(1));
    act(() => result.actions.endSaving(1, true));
    act(() => result.actions.startSaving(2));
    act(() => result.actions.endSaving(2, false));

    expect(result.state).toEqual({ saving: null, saved: 1 });
  });

  it('drops the mark of an entity that is being saved again', () => {
    const result = mountSpy();

    act(() => result.actions.startSaving(1));
    act(() => result.actions.endSaving(1, true));
    act(() => result.actions.startSaving(1));
    expect(result.state).toEqual({ saving: 1, saved: null });

    act(() => result.actions.endSaving(1, false));
    expect(result.state).toEqual({ saving: null, saved: null });
  });

  it('moves the mark to the next saved entity and restarts its animation', () => {
    vi.useFakeTimers();
    const result = mountSpy();

    act(() => result.actions.endSaving(1, true));
    act(() => vi.advanceTimersByTime(3000));
    act(() => result.actions.endSaving(2, true));
    expect(result.state).toEqual({ saving: null, saved: 2 });

    act(() => vi.advanceTimersByTime(3000));
    expect(result.state.saved).toBe(2);

    act(() => vi.advanceTimersByTime(1000));
    expect(result.state.saved).toBeNull();
  });

  it('does not stop tracking another entity that is being saved', () => {
    const result = mountSpy();

    act(() => result.actions.startSaving(2));
    act(() => result.actions.endSaving(1, false));

    expect(result.state.saving).toBe(2);
  });
});
