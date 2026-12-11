/** A scripted stand-in for the gateway's HTTP answers, to test the client's handling of each one. */
export type Answer = { status: number; body: unknown } | "unreachable" | "not-json";

export function fakeFetch(answers: (path: string, body: any) => Answer): { fetch: typeof fetch; calls: string[] } {
  const calls: string[] = [];
  const f = async (url: string | URL | Request, init?: RequestInit): Promise<Response> => {
    const path = new URL(String(url)).pathname;
    const body = init?.body ? JSON.parse(String(init.body)) : null;
    calls.push(path);
    const a = answers(path, body);
    if (a === "unreachable") throw new TypeError("fetch failed");
    if (a === "not-json") return new Response("<html>oops</html>", { status: 200 });
    return new Response(JSON.stringify(a.body), { status: a.status, headers: { "content-type": "application/json" } });
  };
  return { fetch: f as typeof fetch, calls };
}

export const allow = (id = "a1") => ({ status: 200, body: { action_id: id, verdict: "allow", reason: null, required_roles: [], duplicate_of: null } });
export const deny = (reason: string) => ({ status: 403, body: { action_id: "d1", verdict: "deny", reason, required_roles: [], duplicate_of: null } });
export const hold = (id = "h1") => ({ status: 202, body: { action_id: id, verdict: "hold", reason: null, required_roles: ["finance_lead"], duplicate_of: null } });
