"use client";

import { ThemeProvider } from "next-themes";
import { TooltipProvider } from "@/components/ui/tooltip";

export function Providers({ children }: { children: React.ReactNode }) {
  return (
    <ThemeProvider attribute="class" storageKey="tiktokrapi-theme" defaultTheme="dark" enableSystem={false} disableTransitionOnChange>
      <TooltipProvider delay={300}>{children}</TooltipProvider>
    </ThemeProvider>
  );
}
