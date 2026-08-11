import type { Metadata } from "next";
import { Sarabun, IBM_Plex_Mono } from "next/font/google";
import "./globals.css";

// Sarabun — Thailand's official government typeface (Cabinet resolution 2010 mandates it for official documents)
const sarabun = Sarabun({
  variable: "--font-sarabun",
  subsets: ["thai", "latin"],
  weight: ["400", "500", "600", "700"],
});

const plexMono = IBM_Plex_Mono({
  variable: "--font-plex-mono",
  subsets: ["latin"],
  weight: ["400", "500"],
});

export const metadata: Metadata = {
  title: "Heat Survey Segmentation",
  description: "Automatic segmentation of walking-path heat exposure survey photos",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className={`${sarabun.variable} ${plexMono.variable} h-full`}>
      <body className="min-h-full font-body antialiased">
        <div className="letterhead-band" aria-hidden="true">
          <span className="bg-[#A51931]" />
          <span className="bg-[#F4F5F0]" />
          <span className="bg-[#2D2A4A]" />
        </div>
        {children}
      </body>
    </html>
  );
}
