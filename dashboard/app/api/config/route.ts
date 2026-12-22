export const dynamic = "force-dynamic";

/** Older dashboard bundles still request this path before connecting. */
export function GET() {
  return Response.json({ apiUrl: "/api/gateway" });
}
