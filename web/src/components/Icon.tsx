import type { ReactNode, SVGProps } from "react";

export type IconName =
  | "search"
  | "materials"
  | "research"
  | "compare"
  | "runs"
  | "demo"
  | "chevronDown"
  | "chevronRight"
  | "chevronLeft"
  | "filter"
  | "plus"
  | "folder"
  | "bookmark"
  | "link"
  | "more"
  | "x"
  | "settings"
  | "help"
  | "external"
  | "check"
  | "alert"
  | "trash"
  | "upload"
  | "download"
  | "menu"
  | "arrowLeft"
  | "arrowRight"
  | "copy"
  | "spaces"
  | "book"
  | "file"
  | "refresh"
  | "shield"
  | "clock";

const PATHS: Record<IconName, ReactNode> = {
  search: (
    <>
      <circle cx="11" cy="11" r="6.5" />
      <path d="m16 16 4.5 4.5" />
    </>
  ),
  materials: (
    <>
      <path d="M6.5 3.5h7l4 4v11a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2Z" />
      <path d="M13 3.5v4.5h4.5" />
    </>
  ),
  research: (
    <>
      <path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H11v15H5.5A1.5 1.5 0 0 1 4 17.5Z" />
      <path d="M20 5.5A1.5 1.5 0 0 0 18.5 4H13v15h5.5a1.5 1.5 0 0 0 1.5-1.5Z" />
    </>
  ),
  compare: (
    <>
      <path d="M4 6h7v12H4zM13 6h7v12h-7z" />
      <path d="M10 12h3" />
    </>
  ),
  runs: (
    <>
      <path d="M7 4.5 19 12 7 19.5Z" />
    </>
  ),
  demo: (
    <>
      <rect x="3.5" y="4.5" width="17" height="13" rx="1.5" />
      <path d="M3.5 9h17M8 4.5v4.5M16 4.5v4.5" />
    </>
  ),
  chevronDown: <path d="m6 9 6 6 6-6" />,
  chevronRight: <path d="m9 6 6 6-6 6" />,
  chevronLeft: <path d="m15 6-6 6 6 6" />,
  filter: <path d="M4 5.5h16l-6 7v5.5l-4 1.5v-7Z" />,
  plus: <path d="M12 5v14M5 12h14" />,
  folder: <path d="M3.5 7a1.5 1.5 0 0 1 1.5-1.5h4.5l2 2H19a1.5 1.5 0 0 1 1.5 1.5v8A1.5 1.5 0 0 1 19 18.5H5A1.5 1.5 0 0 1 3.5 17Z" />,
  bookmark: <path d="M6.5 4h11v16l-5.5-3.5L6.5 20Z" />,
  link: (
    <>
      <path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1.2 1.2" />
      <path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1.2-1.2" />
    </>
  ),
  more: (
    <>
      <circle cx="5.5" cy="12" r="1" fill="currentColor" stroke="none" />
      <circle cx="12" cy="12" r="1" fill="currentColor" stroke="none" />
      <circle cx="18.5" cy="12" r="1" fill="currentColor" stroke="none" />
    </>
  ),
  x: <path d="m5 5 14 14M19 5 5 19" />,
  settings: (
    <>
      <circle cx="12" cy="12" r="3" />
      <path d="M12 3.5v2.2M12 18.3v2.2M3.5 12h2.2M18.3 12h2.2M6 6l1.6 1.6M16.4 16.4 18 18M18 6l-1.6 1.6M7.6 16.4 6 18" />
    </>
  ),
  help: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M9.7 9.4a2.4 2.4 0 1 1 3.6 2.1c-.8.5-1.3 1-1.3 1.9M12 16.7v.2" />
    </>
  ),
  external: <path d="M8 16 16 8M9 8h7v7" />,
  check: <path d="m5 12.5 4.5 4.5L19 7.5" />,
  alert: (
    <>
      <path d="M12 4 21 19.5H3Z" />
      <path d="M12 9.5v4.5M12 16.7v.2" />
    </>
  ),
  trash: (
    <>
      <path d="M4.5 7h15M9 7V4.5h6V7M6.5 7l1 12.5h9L17.5 7" />
      <path d="M10 10.5v6M14 10.5v6" />
    </>
  ),
  upload: <path d="M12 16V5M7.5 9.5 12 5l4.5 4.5M4.5 19.5h15" />,
  download: <path d="M12 4.5V15M7.5 10.5 12 15l4.5-4.5M4.5 19.5h15" />,
  menu: <path d="M4 6.5h16M4 12h16M4 17.5h16" />,
  arrowLeft: <path d="M19 12H5M10.5 6.5 5 12l5.5 5.5" />,
  arrowRight: <path d="M5 12h14M13.5 6.5 19 12l-5.5 5.5" />,
  copy: (
    <>
      <rect x="8.5" y="8.5" width="11" height="11" rx="1.5" />
      <path d="M5.5 15.5h-1v-11h11v1" />
    </>
  ),
  spaces: (
    <>
      <path d="M4 7.5 12 4l8 3.5-8 3.5Z" />
      <path d="M4 12l8 3.5 8-3.5M4 16.5 12 20l8-3.5" />
    </>
  ),
  book: (
    <>
      <path d="M5 4.5h9a2 2 0 0 1 2 2v13H7a2 2 0 0 1-2-2Z" />
      <path d="M16 6.5h3v11h-3" />
    </>
  ),
  file: (
    <>
      <path d="M7 3.5h6.5l4 4v13H7Z" />
      <path d="M13.5 3.5V8h4" />
    </>
  ),
  refresh: (
    <>
      <path d="M19 8a8 8 0 1 0 .5 6" />
      <path d="M19 3.5V8h-4.5" />
    </>
  ),
  shield: <path d="M12 3.5 19 6v5.5c0 4.2-2.8 7.3-7 9-4.2-1.7-7-4.8-7-9V6Z" />,
  clock: (
    <>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 2" />
    </>
  ),
};

export function Icon({
  name,
  size = 16,
  strokeWidth = 1.5,
  ...rest
}: { name: IconName; size?: number; strokeWidth?: number } & Omit<SVGProps<SVGSVGElement>, "name">) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      {...rest}
    >
      {PATHS[name]}
    </svg>
  );
}

export function BrandMark({ size = 20 }: { size?: number }) {
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} aria-hidden="true" focusable="false">
      <path d="M12 1.5 20.5 12 12 22.5 3.5 12Z" fill="#8b7cf6" />
      <path d="M12 1.5 12 22.5 3.5 12Z" fill="#b6a8ff" />
      <path d="M12 1.5 12 22.5" stroke="#6f63c9" strokeWidth="1" fill="none" />
    </svg>
  );
}

export function SourceMark({ variant, color, size = 26 }: { variant: number; color: string; size?: number }) {
  const shapes = [
    <g key="peaks"><path d="M3 20 10 8l5 8 2.5-4L21 20Z" fill={color} /><path d="M10 8l2.5 4L10 16l-2.5-4Z" fill="#161616" opacity=".35" /></g>,
    <g key="bars"><rect x="4" y="5" width="5" height="15" rx="1" fill={color} /><rect x="11" y="8" width="5" height="12" rx="1" fill={color} opacity=".75" /><rect x="18" y="11" width="3" height="9" rx="1" fill={color} opacity=".55" /></g>,
    <g key="grid"><rect x="4" y="4" width="7" height="7" fill={color} /><rect x="14" y="4" width="6" height="7" fill={color} opacity=".6" /><rect x="4" y="14" width="7" height="6" fill={color} opacity=".6" /><rect x="14" y="14" width="6" height="6" fill={color} /></g>,
    <g key="tri"><path d="M12 3 21 19H3Z" fill={color} /><path d="M12 10 16.5 19h-9Z" fill="#161616" opacity=".38" /></g>,
    <g key="leaf"><path d="M4 19C4 9 11 5 20 5c0 9-4 15-13 15-1 0-2 0-3-1Z" fill={color} /><path d="M4 19 14 9" stroke="#161616" strokeWidth="1.4" opacity=".45" /></g>,
    <g key="wave"><path d="M3 8c3-4 6 4 9 0s6 4 9 0v4c-3 4-6-4-9 0s-6-4-9 0Z" fill={color} /><path d="M3 15c3-4 6 4 9 0s6 4 9 0v4c-3 0-6-4-9 0s-6 0-9 0Z" fill={color} opacity=".65" /></g>,
    <g key="dot"><circle cx="12" cy="12" r="8.5" fill={color} /><circle cx="12" cy="12" r="3.5" fill="#161616" /><circle cx="12" cy="12" r="6.6" fill="none" stroke="#161616" strokeWidth="1.2" opacity=".35" /></g>,
    <g key="squares"><rect x="4" y="4" width="7" height="7" fill={color} /><rect x="12" y="12" width="8" height="8" fill={color} opacity=".7" /><path d="M14 5h5v5" fill="none" stroke={color} strokeWidth="2" /></g>,
  ];
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} aria-hidden="true" focusable="false">
      {shapes[variant % shapes.length]}
    </svg>
  );
}
