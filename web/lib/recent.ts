"use client";

import { useSyncExternalStore } from "react";
import { DEMO, EXAMPLES } from "@/lib/demo";

export interface Recent {
  username: string;
  followers: number;
}

const KEY = "tiktokrapi-recent";
const NONE: Recent[] = [];
const listeners = new Set<() => void>();
let raw: string | null = null;
let list: Recent[] = NONE;

function read(): Recent[] {
  if (DEMO) return EXAMPLES;
  const now = localStorage.getItem(KEY);
  if (now !== raw) {
    raw = now;
    try {
      const saved = JSON.parse(now ?? "[]");
      list = Array.isArray(saved) ? saved.filter((r) => typeof r?.username === "string" && typeof r?.followers === "number") : NONE;
    } catch {
      list = NONE;
    }
  }
  return list;
}

function save(next: Recent[]) {
  if (DEMO) return;
  localStorage.setItem(KEY, JSON.stringify(next));
  listeners.forEach((l) => l());
}

export const remember = (r: Recent) => save([r, ...read().filter((x) => x.username !== r.username)].slice(0, 12));
export const forget = (username: string) => save(read().filter((x) => x.username !== username));

/** The creators you opened last, kept in this browser only. */
export function useRecent(): Recent[] {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      window.addEventListener("storage", l);
      return () => {
        listeners.delete(l);
        window.removeEventListener("storage", l);
      };
    },
    read,
    () => (DEMO ? EXAMPLES : NONE),
  );
}
