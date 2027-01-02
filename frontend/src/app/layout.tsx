import type { Metadata } from "next";
import "./fonts/fonts.css";
import "./globals.css";

const description =
  "A shared decision log and living spec for your team and its AI coding agents. Self-hosted, and connected over MCP.";

export const metadata: Metadata = {
  title: "DecisionContext",
  applicationName: "DecisionContext",
  description,
  openGraph: { type: "website", siteName: "DecisionContext", title: "DecisionContext", description },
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
