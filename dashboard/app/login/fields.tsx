"use client";
import { useState } from "react";

const field = "block w-full border border-line bg-panel px-4 py-3.5 text-[15px] outline-none placeholder:text-faint focus:border-ink";

/** Password input with a show/hide toggle. */
export function Password() {
  const [show, setShow] = useState(false);
  return (
    <div className="relative mt-2">
      <input name="password" type={show ? "text" : "password"} autoComplete="current-password" required placeholder="Your password" className={`${field} pr-12`} />
      <button type="button" onClick={() => setShow(!show)} aria-label={show ? "Hide password" : "Show password"} aria-pressed={show}
        className="absolute inset-y-0 right-0 grid w-12 place-items-center text-muted hover:text-ink">
        <svg viewBox="0 0 24 24" className="size-5" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
          <path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" />
          {show && <path d="M4 4l16 16" />}
        </svg>
      </button>
    </div>
  );
}

/** "Forgot password?" there is no self-service reset: say who can reset it, instead of a dead link. */
export function Forgot() {
  const [open, setOpen] = useState(false);
  return (
    <div className="text-right">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="text-sm text-muted hover:text-ink">Forgot password?</button>
      {open && <p role="status" className="mt-2 text-left text-sm text-muted">Passwords are set by your QEDRA administrator in the dashboard&apos;s users file. Ask them to reset yours.</p>}
    </div>
  );
}

