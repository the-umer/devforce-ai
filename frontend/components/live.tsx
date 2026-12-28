"use client";

import { createContext, type ReactNode, useContext, useEffect, useRef, useState } from "react";
import { useSWRConfig } from "swr";

const Live = createContext(false);
export const useLive = () => useContext(Live);

/** One event stream for the whole app. Every event makes the open views load fresh data from the server. */
export function LiveUpdates({ children }: { children: ReactNode }) {
  const { mutate } = useSWRConfig();
  const [connected, setConnected] = useState(false);
  const waiting = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    const source = new EventSource("/api/v1/events");
    const refresh = () => {
      waiting.current ??= setTimeout(() => {
        waiting.current = null;
        void mutate((key) => typeof key === "string" && key !== "/system");
      }, 400);
    };
    source.addEventListener("ready", () => { setConnected(true); refresh(); });
    source.onmessage = refresh;
    source.onerror = () => setConnected(false);
    return () => {
      source.close();
      if (waiting.current) clearTimeout(waiting.current);
    };
  }, [mutate]);

  return <Live.Provider value={connected}>{children}</Live.Provider>;
}
