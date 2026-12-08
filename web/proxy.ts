import { NextResponse, type NextRequest } from "next/server";

import { isAuthorized } from "./lib/auth";

// Every page and server action is behind a password (HTTP Basic auth).
export function proxy(request: NextRequest) {
  if (isAuthorized(request.headers.get("authorization"), process.env.DASHBOARD_PASSWORD)) {
    return NextResponse.next();
  }
  return new NextResponse("Password required", {
    status: 401,
    headers: { "WWW-Authenticate": 'Basic realm="Job alerts", charset="UTF-8"' },
  });
}

export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
};
