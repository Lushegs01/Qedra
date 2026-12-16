// The sign-in page's backdrop: large squares cut at 45 degrees, the geometry of the QEDRA mark, in graphite on
// ink. One of them carries the mark's band in lime. Pure SVG, so it is sharp at any size and costs no download.
const MARK = "M0 0H100V91.6L62.55 54.15L54.2 62.5L91.7 100H0Z";
const BAND = "M54.2 62.5L62.55 54.15L100 91.6V100H91.7Z";

type Shape = { x: number; y: number; s: number; fill: string; line?: boolean; band?: boolean };

const SHAPES: Shape[] = [
  { x: -180, y: -120, s: 520, fill: "#161615" },
  { x: 380, y: -60, s: 640, fill: "#1c1c1a", line: true },
  { x: -120, y: 430, s: 560, fill: "#121211", line: true },
  { x: 470, y: 600, s: 460, fill: "#191918" },
  { x: 520, y: 250, s: 300, fill: "#242422", line: true, band: true },
];

export default function Facets() {
  return (
    <svg aria-hidden="true" viewBox="0 0 900 1000" preserveAspectRatio="xMidYMid slice" className="absolute inset-0 size-full">
      <rect width="900" height="1000" fill="#0c0c0c" />
      {SHAPES.map((s, i) => (
        <g key={i} transform={`translate(${s.x} ${s.y}) scale(${s.s / 100})`}>
          <path d={MARK} fill={s.fill} stroke={s.line ? "#30302d" : "none"} strokeWidth={s.line ? 100 / s.s : 0} />
          {s.band && <path d={BAND} fill="#c8f366" />}
        </g>
      ))}
      {/* Hairlines at 45 degrees, continuing the cuts across the field. */}
      <g stroke="#2a2a27" strokeWidth="1">
        <line x1="-200" y1="100" x2="900" y2="1200" />
        <line x1="300" y1="-200" x2="1300" y2="800" />
      </g>
      {/* Darken the lower part so the headline always reads. */}
      <defs>
        <linearGradient id="fade" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0.45" stopColor="#0c0c0c" stopOpacity="0" />
          <stop offset="0.95" stopColor="#0c0c0c" stopOpacity="0.9" />
        </linearGradient>
      </defs>
      <rect width="900" height="1000" fill="url(#fade)" />
    </svg>
  );
}
