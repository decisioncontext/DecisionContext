import { NextRequest, NextResponse } from "next/server";
import { fetchBackend } from "@/lib/fetchBackend";
import { readBody } from "@/lib/readBody";

export const dynamic = "force-dynamic";

const FORWARD_REQ_HEADERS = [
  "authorization",
  "content-type",
  "accept",
  "origin",
  "x-actor-id",
  "x-bridge-secret",
  "x-requested-with",
  "x-forwarded-for",
  "mcp-protocol-version",
  "mcp-session-id",
  "cookie",
];

const FORWARD_RES_HEADERS = [
  "content-type",
  "content-disposition",
  "cache-control",
  "x-request-id",
  "retry-after",
  "allow",
  "mcp-session-id",
];

async function proxy(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
): Promise<NextResponse> {
  const { path } = await context.params;
  const backendBase = (
    process.env.BACKEND_INTERNAL_URL || "http://127.0.0.1:8001"
  ).replace(/\/+$/, "");
  const targetUrl = `${backendBase}/api/${path.join("/")}${req.nextUrl.search}`;

  const headers = new Headers();
  for (const key of FORWARD_REQ_HEADERS) {
    const val = req.headers.get(key);
    if (val) headers.set(key, val);
  }
  const fwdHost = req.headers.get("x-forwarded-host") || req.headers.get("host") || req.nextUrl.host;
  const fwdProto =
    req.headers.get("x-forwarded-proto") || req.nextUrl.protocol.replace(/:$/, "");
  if (fwdHost) headers.set("x-forwarded-host", fwdHost);
  if (fwdProto) headers.set("x-forwarded-proto", fwdProto);

  const body = req.method !== "GET" && req.method !== "HEAD" ? await readBody(req) : undefined;
  if (body === "too large") {
    return NextResponse.json({ detail: "This request is too large" }, { status: 413 });
  }

  const upstream = await fetchBackend(targetUrl, {
    method: req.method,
    headers,
    body,
    cache: "no-store",
    redirect: "manual",
  });
  if (!upstream) {
    return NextResponse.json(
      { detail: "The server is not responding. Try again in a moment." },
      { status: 503 }
    );
  }

  const resHeaders = new Headers();
  for (const key of FORWARD_RES_HEADERS) {
    const val = upstream.headers.get(key);
    if (val) resHeaders.set(key, val);
  }
  const upstreamWithCookies = upstream.headers as Headers & {
    getSetCookie?: () => string[];
  };
  const setCookies =
    typeof upstreamWithCookies.getSetCookie === "function"
      ? upstreamWithCookies.getSetCookie()
      : [];
  if (setCookies.length > 0) {
    for (const cookie of setCookies) {
      resHeaders.append("set-cookie", cookie);
    }
  } else {
    const singleCookie = upstream.headers.get("set-cookie");
    if (singleCookie) {
      resHeaders.append("set-cookie", singleCookie);
    }
  }

  const isEmptyStatus = upstream.status === 204 || upstream.status === 304;
  return new NextResponse(isEmptyStatus ? null : upstream.body, {
    status: upstream.status,
    headers: resHeaders,
  });
}

export async function GET(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
) {
  return proxy(req, context);
}

export async function POST(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
) {
  return proxy(req, context);
}

export async function PUT(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
) {
  return proxy(req, context);
}

export async function PATCH(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
) {
  return proxy(req, context);
}

export async function DELETE(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
) {
  return proxy(req, context);
}

export async function OPTIONS(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
) {
  return proxy(req, context);
}

export async function HEAD(
  req: NextRequest,
  context: { params: Promise<{ path: string[] }> }
) {
  return proxy(req, context);
}
