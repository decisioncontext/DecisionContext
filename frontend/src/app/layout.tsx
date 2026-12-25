import type { Metadata } from "next";
import "./fonts/fonts.css";
import "./globals.css";

export const metadata: Metadata = {
  title: "DecisionContext",
  description:
    "A self-hosted living spec and decision graph for your team and its AI coding agents.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="font-sans antialiased bg-surface-0 text-zinc-900 dark:text-zinc-100 selection:bg-brand-500/20">
        {children}
      </body>
    </html>
  );
}
