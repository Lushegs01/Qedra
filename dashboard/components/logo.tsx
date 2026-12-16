// The QEDRA mark: a square with a 45-degree band cut from its lower-right corner (the tail of a Q).
// Geometry measured from the master artwork, on a 100-unit square. Drawn in currentColor, so it takes the
// text colour of where it sits: ink on paper, paper on ink.
export const MARK_PATH = "M0 0H100V91.6L62.55 54.15L54.2 62.5L91.7 100H0Z";

export function Mark({ className = "size-7", title }: { className?: string; title?: string }) {
  return (
    <svg viewBox="0 0 100 100" className={className} role={title ? "img" : undefined} aria-label={title} aria-hidden={title ? undefined : true}>
      <path d={MARK_PATH} fill="currentColor" />
    </svg>
  );
}

/** The mark beside the lowercase wordmark. */
export function Logo({ className = "" }: { className?: string }) {
  return (
    <span className={`inline-flex items-center gap-3 ${className}`} aria-label="QEDRA">
      <Mark className="size-7" />
      <span aria-hidden="true" className="text-[25px] font-semibold leading-none tracking-[-0.04em]">qedra</span>
    </span>
  );
}
