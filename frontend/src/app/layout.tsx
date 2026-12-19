import type { Metadata } from "next";
import Script from "next/script";
import "./globals.css";

export const metadata: Metadata = {
  title: "Pursuit — keep event commitments on track",
  description: "A plan can change. Pursuit helps people review the decisions affected by it.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return <html lang="en"><body><Script src="/auth-config.js" strategy="beforeInteractive" />{children}</body></html>;
}
