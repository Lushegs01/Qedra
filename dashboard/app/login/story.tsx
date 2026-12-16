"use client";
import { useEffect, useState } from "react";

const SLIDES = [
  { title: "Prove it first. Then let it move money.", body: "Qedra Verify proves the money-safety properties of your Solidity contracts, or breaks them with an exploit test you can run." },
  { title: "Every agent action, checked before it runs.", body: "Qedra Guard puts your rules in front of AI agents that move money. Anything it cannot establish as safe is held for a person." },
  { title: "A record nobody can quietly rewrite.", body: "Every decision and approval lands in a hash-chained audit log that you can verify, export and anchor elsewhere." },
];

/** Rotating headline with pager dots, like a carousel. Pauses on hover and focus; no motion if the person asks for none. */
export default function Story() {
  const [i, setI] = useState(0);
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const t = setTimeout(() => setI((n) => (n + 1) % SLIDES.length), 7000);
    return () => clearTimeout(t);
  }, [i, paused]);
  const s = SLIDES[i];
  return (
    <section aria-roledescription="carousel" aria-label="About QEDRA" onMouseEnter={() => setPaused(true)} onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)} onBlur={() => setPaused(false)}>
      <div aria-live={paused ? "polite" : "off"} key={i} className="animate-[rise_.5s_ease-out]">
        <h2 className="max-w-xl text-[44px] font-semibold leading-[1.08] tracking-[-0.03em] text-paper">{s.title}</h2>
        <p className="mt-5 max-w-lg text-[16px] leading-relaxed text-paper/75">{s.body}</p>
      </div>
      <div className="mt-8 flex gap-2" role="tablist" aria-label="Choose a message">
        {SLIDES.map((x, n) => (
          <button key={n} role="tab" aria-selected={n === i} aria-label={x.title} onClick={() => setI(n)}
            className={`h-1 transition-all ${n === i ? "w-7 bg-paper" : "w-2.5 bg-paper/30 hover:bg-paper/60"}`} />
        ))}
      </div>
    </section>
  );
}
