// Small filled icons (24px grid), drawn for this dashboard.
const P: Record<string, string> = {
  overview: "M3 3h8v8H3V3Zm10 0h8v5h-8V3ZM3 13h8v8H3v-8Zm10-3h8v11h-8V10Z",
  scans: "M3 4h18v6H3V4Zm2 2v2h2V6H5Zm-2 8h18v6H3v-6Zm2 2v2h2v-2H5Z",
  policy: "M12 2 4 5v6c0 5 3.4 9.4 8 11 4.6-1.6 8-6 8-11V5l-8-3Zm-1 13-3.5-3.5 1.4-1.4 2.1 2.1 4.6-4.6 1.4 1.4L11 15Z",
  approvals: "M12 2a6 6 0 0 0-6 6v4l-2 3v2h16v-2l-2-3V8a6 6 0 0 0-6-6Zm-2 17a2 2 0 0 0 4 0h-4Z",
  decisions: "M3 13h4l2-6 4 12 3-9 1.5 3H21v2h-4.7L15.5 13 13 20.5 9 9l-.6 2H3v2Z",
  audit: "M6 2h9l5 5v15H6V2Zm8 1.5V8h4.5L14 3.5ZM8 11v2h10v-2H8Zm0 4v2h10v-2H8Z",
  people: "M9 4a4 4 0 1 1 0 8 4 4 0 0 1 0-8Zm7.5 1a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7ZM2 19c0-3.3 3.1-6 7-6s7 2.7 7 6v1H2v-1Zm16 1v-1c0-1.9-.7-3.6-1.9-4.9 3.2.2 5.9 2.4 5.9 4.9v1h-4Z",
  plus: "M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6V5Z",
  chevron: "M7 9.5 8.4 8l3.6 3.6L15.6 8 17 9.5l-5 5-5-5Z",
  power: "M11 3h2v9h-2V3Zm-4.2 2.6 1.4 1.4A6 6 0 1 0 15.8 7l1.4-1.4A8 8 0 1 1 6.8 5.6Z",
  refresh: "M17.7 6.3A8 8 0 1 0 20 12h-2a6 6 0 1 1-1.8-4.2L13 11h7V4l-2.3 2.3Z",
  download: "M11 3h2v9.2l3.3-3.3 1.4 1.4-5.7 5.7-5.7-5.7 1.4-1.4L11 12.2V3ZM4 19h16v2H4v-2Z",
};

export type IconName = keyof typeof P;

export function Icon({ name, className = "size-5" }: { name: IconName; className?: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className={className}>
      <path d={P[name]} fillRule="evenodd" />
    </svg>
  );
}
