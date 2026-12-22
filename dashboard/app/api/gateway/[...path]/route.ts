export const maxDuration = 120;

type Context = { params: Promise<{ path: string[] }> };

async function proxy(request: Request, context: Context) {
  const { path } = await context.params;
  const base = process.env.API_URL || process.env.NEXT_PUBLIC_API_URL ||
    (process.env.VERCEL ? "" : "http://127.0.0.1:8000");
  if (!base) return Response.json({ detail: "Gateway URL is not configured." }, { status: 503 });

  const upstream = new URL(base);
  const route = path.map(encodeURIComponent).join("/");
  // Next strips trailing slashes; FastAPI requires one for this endpoint.
  upstream.pathname = `${upstream.pathname.replace(/\/$/, "")}/${route}${route === "users/me" ? "/" : ""}`;
  upstream.search = new URL(request.url).search;

  const headers = new Headers();
  for (const name of ["authorization", "content-type", "accept", "x-demo-visitor"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  const init: RequestInit & { duplex: "half" } = {
    method: request.method, headers, body: request.body, duplex: "half",
    redirect: "error", cache: "no-store", signal: request.signal,
  };
  try {
    const response = await fetch(upstream, init);
    const outgoing = new Headers({ "Cache-Control": "private, no-store, no-transform" });
    response.headers.forEach((value, name) => {
      if (["content-type", "content-disposition", "retry-after", "www-authenticate"].includes(name)
        || name.startsWith("x-gateway-")) outgoing.set(name, value);
    });
    // Pass SSE chunks through immediately, without buffering or parsing them.
    return new Response(response.body, { status: response.status, headers: outgoing });
  } catch {
    return Response.json({ detail: "The gateway could not be reached. Please retry." }, { status: 502 });
  }
}

export { proxy as GET, proxy as POST, proxy as PUT, proxy as PATCH, proxy as DELETE };
