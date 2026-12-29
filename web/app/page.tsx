import { Suspense } from "react";
import { CreatorScreen } from "@/components/creator/screen";

export default function Page() {
  return (
    <Suspense>
      <CreatorScreen />
    </Suspense>
  );
}
