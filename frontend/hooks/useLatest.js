/**
 * Keep a stable ref pointing to the latest rendered value, synchronized inside
 * useLayoutEffect (with useEffect fallback for non-DOM SSR environments) rather
 * than mutating ref.current during render.
 *
 * Used by hooks so timers, effects, and async continuations always invoke the
 * most recent callback or read the latest state without destabilizing callback
 * identities or recreating intervals/controllers.
 */

import { useEffect, useLayoutEffect, useRef } from 'react';

const useIsomorphicLayoutEffect = typeof window !== 'undefined' ? useLayoutEffect : useEffect;

/**
 * Return a stable ref object whose `.current` property tracks `value` after each commit.
 *
 * @template T
 * @param {T} value - Latest prop, callback, or state snapshot.
 * @returns {{ current: T }}
 */
export function useLatest(value) {
  const ref = useRef(value);
  useIsomorphicLayoutEffect(() => {
    ref.current = value;
  });
  return ref;
}

export default useLatest;
