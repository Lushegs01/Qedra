"use client";
import { useState } from "react";

const field = "block w-full border border-line bg-panel px-4 py-3.5 text-[15px] outline-none placeholder:text-faint focus:border-ink";

/** Password input with a show/hide toggle. `fresh` is for choosing a new password (sign-up, reset). */
export function Password({ name = "password", fresh = false, placeholder }: { name?: string; fresh?: boolean; placeholder?: string }) {
  const [show, setShow] = useState(false);
  return (
    <div className="relative mt-2">
      <input name={name} type={show ? "text" : "password"} autoComplete={fresh ? "new-password" : "current-password"} required
        minLength={fresh ? 12 : undefined} maxLength={fresh ? 256 : undefined} placeholder={placeholder ?? (fresh ? "At least 12 characters" : "Your password")} className={`${field} pr-12`} />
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

/** "Forgot password?": resets are done by an administrator, so say how instead of offering a dead link. */
export function Forgot({ selfService = false }: { selfService?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="text-right">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open} className="text-sm text-muted hover:text-ink">Forgot password?</button>
      {open && (
        <p role="status" className="mt-2 text-left text-sm text-muted">
          {selfService
            ? "Ask your QEDRA administrator for a password reset link. It works once and expires after 30 minutes. If your account was set up by an administrator rather than through sign-up, they change the password in the users file instead."
            : "Passwords are set by your QEDRA administrator in the dashboard's users file. Ask them to reset yours."}
        </p>
      )}
    </div>
  );
}
