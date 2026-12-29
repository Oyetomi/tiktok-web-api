import { useCallback, useState } from "react";

/** The width of an element, kept up to date. Put the first value in its `ref`. */
export function useWidth<T extends HTMLElement>(): [(el: T | null) => void | (() => void), number] {
  const [width, setWidth] = useState(0);
  const ref = useCallback((el: T | null) => {
    if (!el) return;
    const watch = new ResizeObserver(() => setWidth(Math.floor(el.clientWidth)));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  return [ref, width];
}
