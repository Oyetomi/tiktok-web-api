import type { Metadata } from "next";
import { Suspense } from "react";
import { LiveScreen } from "@/components/live/screen";

export const metadata: Metadata = { title: "LIVE" };

export default function Page() {
  return (
    <Suspense>
      <LiveScreen />
    </Suspense>
  );
}
