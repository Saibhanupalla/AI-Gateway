export const dynamic = "force-dynamic";

/** Lets one built dashboard image point at any backend via API_URL at runtime. */
export function GET() {
  return Response.json({
    apiUrl: process.env.API_URL || process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000",
  });
}
