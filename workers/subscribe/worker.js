// Cloudflare Worker: subscribe/unsubscribe endpoint for viikkoja.fi
// Deploy: wrangler deploy
// Secret: wrangler secret put RESEND_API_KEY

const ALLOWED_ORIGINS = [
  "https://viikkoja.fi",
  "https://www.viikkoja.fi",
  "http://localhost:8000",
];

function corsHeaders(origin) {
  const allowed = ALLOWED_ORIGINS.includes(origin)
    ? origin
    : ALLOWED_ORIGINS[0];
  return {
    "Access-Control-Allow-Origin": allowed,
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
  };
}

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    // ── Unsubscribe (GET link from email)
    if (url.pathname === "/unsubscribe") {
      const email = (url.searchParams.get("email") || "").trim().toLowerCase();
      if (!email || !EMAIL_RE.test(email)) {
        return new Response("Invalid email", { status: 400 });
      }

      const resp = await fetch(
        `https://api.resend.com/contacts/${encodeURIComponent(email)}`,
        {
          method: "PATCH",
          headers: {
            Authorization: `Bearer ${env.RESEND_API_KEY}`,
            "Content-Type": "application/json",
          },
          body: JSON.stringify({ unsubscribed: true }),
        },
      );

      if (!resp.ok) {
        const err = await resp.text();
        console.error("Resend unsubscribe error:", err);
        return htmlResponse("退订失败，请稍后重试。");
      }

      return htmlResponse("退订成功！您将不再收到芬兰日报邮件。");
    }

    // ── Subscribe (POST from site form)
    const origin = request.headers.get("Origin") || "";
    const headers = corsHeaders(origin);

    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers });
    }

    if (request.method !== "POST") {
      return Response.json(
        { error: "Method not allowed" },
        { status: 405, headers },
      );
    }

    let body;
    try {
      body = await request.json();
    } catch {
      return Response.json({ error: "Invalid JSON" }, { status: 400, headers });
    }

    const email = (body.email || "").trim().toLowerCase();
    if (!email || !EMAIL_RE.test(email)) {
      return Response.json(
        { error: "Invalid email" },
        { status: 400, headers },
      );
    }

    const resp = await fetch("https://api.resend.com/contacts", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.RESEND_API_KEY}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ email, unsubscribed: false }),
    });

    const data = await resp.json();
    if (!resp.ok) {
      console.error("Resend error:", JSON.stringify(data));
      return Response.json(
        { error: "Subscribe failed", detail: data.message || "" },
        { status: 502, headers },
      );
    }

    // Send confirmation email (fire-and-forget)
    sendConfirmation(email, env, url.origin).catch((e) =>
      console.error("Confirmation email failed:", e),
    );

    return Response.json({ ok: true }, { status: 200, headers });
  },
};

async function sendConfirmation(email, env, origin) {
  const unsub = `${origin}/unsubscribe?email=${encodeURIComponent(email)}`;
  await fetch("https://api.resend.com/emails", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${env.RESEND_API_KEY}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      from: "芬兰日报 <daily@viikkoja.fi>",
      to: [email],
      subject: "欢迎订阅芬兰日报！",
      html: [
        "<p>您已成功订阅 <strong>芬兰日报</strong>。</p>",
        "<p>有新一期发布时，您会收到新闻摘要邮件。</p>",
        `<p>如需退订，请点击 <a href="${unsub}">这里</a>。</p>`,
        '<p><a href="https://viikkoja.fi">viikkoja.fi</a></p>',
      ].join(""),
    }),
  });
}

function htmlResponse(message) {
  const html = `<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>芬兰日报</title>
<style>body{font-family:-apple-system,"PingFang SC",sans-serif;display:flex;justify-content:center;align-items:center;min-height:100vh;margin:0;background:#fafafa;color:#1a1a1a}
.card{text-align:center;padding:2rem;border-radius:8px;background:#fff;border:1px solid #e0e0e0}
a{color:#2563eb;text-decoration:none}</style></head>
<body><div class="card"><p>${message}</p><p><a href="https://viikkoja.fi">返回芬兰日报</a></p></div></body></html>`;
  return new Response(html, {
    headers: { "Content-Type": "text/html;charset=UTF-8" },
  });
}
