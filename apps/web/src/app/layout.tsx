import type { Metadata } from "next";
import Link from "next/link";
import { Geist, Geist_Mono } from "next/font/google";
import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

export const metadata: Metadata = {
  title: "VBinge",
  description: "A private, evidence-grounded must-watch list for Indian OTT services.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}>
      <body className="flex min-h-full flex-col">
        <a href="#main" className="sr-only focus:not-sr-only focus:p-2">Skip to content</a>
        <nav aria-label="Main" className="flex flex-wrap gap-4 border-b border-neutral-300 p-3 text-sm dark:border-neutral-700">
          <Link href="/" className="font-semibold">VBinge</Link>
          <Link href="/search">Search</Link>
          <Link href="/watchlist">Watchlist</Link>
          <Link href="/taste">Taste</Link>
          <Link href="/profile">Profile</Link>
          <Link href="/settings">Settings</Link>
          <Link href="/admin">Admin</Link>
        </nav>
        <div id="main" className="flex-1">{children}</div>
        <footer className="border-t border-neutral-300 p-3 text-xs text-neutral-600 dark:border-neutral-700 dark:text-neutral-400">
          {/* TMDB requires its logo next to this notice; the logo file must be added from TMDB's brand page. */}
          This product uses the TMDB API but is not endorsed or certified by TMDB. Streaming availability data
          is provided by JustWatch via TMDB.
        </footer>
      </body>
    </html>
  );
}
