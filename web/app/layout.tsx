import type { Metadata } from "next";
import { IBM_Plex_Mono, IBM_Plex_Sans } from "next/font/google";
import { Suspense } from "react";
import { DemoBar } from "@/components/demo-bar";
import { Providers } from "@/components/providers";
import { Sidebar } from "@/components/sidebar";
import { StatusBar } from "@/components/status-bar";
import { BASE, DEMO } from "@/lib/demo";
import "./app.css";

const sans = IBM_Plex_Sans({ subsets: ["latin"], weight: ["400", "500", "600"], variable: "--font-plex-sans", display: "swap" });
const mono = IBM_Plex_Mono({ subsets: ["latin"], weight: ["400"], variable: "--font-plex-mono", display: "swap" });

export const metadata: Metadata = {
  title: { default: "tiktokrapi", template: "%s · tiktokrapi" },
  description: DEMO ? "See which posts took off for a TikTok creator, and what they have in common. Try it with saved examples." : "Creator reports and LIVE, on your own computer.",
  ...(DEMO && { metadataBase: new URL("https://oyetomi.github.io"), openGraph: { title: "tiktokrapi: what works for a TikTok creator", images: [`${BASE}/examples/preview.jpg`] }, twitter: { card: "summary_large_image" } }),
  referrer: "no-referrer",
  icons: { icon: "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Ccircle cx='8' cy='8' r='5' fill='%23bd8a24'/%3E%3C/svg%3E" },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable}`} suppressHydrationWarning>
      <body className="overflow-hidden overscroll-none">
        <Providers>
          <div className="flex h-svh flex-col overflow-hidden">
            <DemoBar />
            <div className="flex min-h-0 flex-1 max-md:flex-col">
              <Suspense fallback={<aside className="w-56 shrink-0 border-r bg-sidebar max-md:h-11 max-md:w-full" />}>
                <Sidebar />
              </Suspense>
              <main className="flex min-h-0 min-w-0 flex-1 flex-col">{children}</main>
            </div>
            <StatusBar />
          </div>
        </Providers>
      </body>
    </html>
  );
}
