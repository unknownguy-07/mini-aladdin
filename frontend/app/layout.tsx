import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = { title: "Mini Aladdin", description: "Open-source portfolio & risk platform" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
