import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = { title: "Mini Aladdin", description: "Open-source portfolio & risk platform" };

const themeInit = `(function(){try{var t=localStorage.getItem("ma-theme");if(!t){t=window.matchMedia&&window.matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light";}if(t==="dark"){document.documentElement.setAttribute("data-theme","dark");}}catch(e){}})();`;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeInit }} />
      </head>
      <body>{children}</body>
    </html>
  );
}
