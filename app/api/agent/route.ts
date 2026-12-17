/**
 * Agent 模式 API 路由（Next.js → FastAPI 透传）
 *
 * 职责：
 * - 接收前端 POST { message, history, thread_id? }
 * - 转发到 Python FastAPI /v1/agent/chat（http://127.0.0.1:8000），透传 thread_id 供 Checkpointer 跨轮记忆
 * - 将 FastAPI 的 SSE 响应原样流回前端
 *
 * 错误处理：
 * - FastAPI 未启动 / 网络错误 → 返回 502 JSON
 * - 请求体非法 → 400
 */

const FASTAPI_BASE = process.env.FASTAPI_BASE_URL ?? 'http://127.0.0.1:8000';

export async function POST(req: Request) {
  let body: { message?: string; history?: unknown[]; thread_id?: string; session_id?: string };
  try {
    body = await req.json();
  } catch {
    return Response.json({ error: '请求体不是合法 JSON' }, { status: 400 });
  }

  if (!body.message?.trim()) {
    return Response.json({ error: 'message 不能为空' }, { status: 400 });
  }

  const rawThreadId =
    typeof body.thread_id === 'string' && body.thread_id.trim()
      ? body.thread_id.trim()
      : typeof body.session_id === 'string' && body.session_id.trim()
        ? body.session_id.trim()
        : undefined;
  const payload: { message: string; history: unknown[]; thread_id?: string } = {
    message: body.message,
    history: Array.isArray(body.history) ? body.history : [],
    ...(rawThreadId ? { thread_id: rawThreadId } : {}),
  };

  let upstream: Response;
  try {
    upstream = await fetch(`${FASTAPI_BASE}/v1/agent/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  } catch {
    return Response.json(
      { title: 'AI 服务未就绪', status: 502, detail: 'AI 服务暂时不可用，请稍后重试', code: 'UPSTREAM_502', retryable: true },
      { status: 502 },
    );
  }

  // 上游非 200：读取错误体透传
  if (!upstream.ok) {
    const text = await upstream.text().catch(() => '');
    return new Response(text || upstream.statusText, {
      status: upstream.status,
      headers: { 'Content-Type': 'application/json' },
    });
  }

  // SSE 透传
  return new Response(upstream.body, {
    status: 200,
    headers: {
      'Content-Type': 'text/event-stream',
      'Cache-Control': 'no-cache',
      Connection: 'keep-alive',
    },
  });
}
