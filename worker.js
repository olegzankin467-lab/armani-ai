// ARMANI AI — Cloudflare Worker для генерации/редактирования фото
// Модели: FLUX.2-klein (основная) -> FLUX.2-dev (резерв качества) -> FLUX.1-schnell (резерв)
// Подключение: Settings -> Bindings -> Workers AI, имя переменной: AI
// Эндпоинт: POST /ai/image  { prompt, width, height, imageBase64?, imageMimeType? }

const CORS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Methods': 'POST, OPTIONS',
  'Access-Control-Allow-Headers': 'Content-Type',
};

export default {
  async fetch(request, env) {
    if (request.method === 'OPTIONS') return new Response(null, { headers: CORS });

    const url = new URL(request.url);

    // Проверка живости: открой https://<воркер>.workers.dev/health в браузере
    if (request.method === 'GET' && url.pathname === '/health') {
      return json({ ok: true, service: 'armani-image' }, 200);
    }

    if (request.method !== 'POST' || url.pathname !== '/ai/image') {
      return json({ error: 'Use POST /ai/image' }, 404);
    }

    let body;
    try {
      body = await request.json();
    } catch {
      return json({ error: 'Bad JSON' }, 400);
    }

    const prompt = String(body.prompt || '').slice(0, 2000);
    const width = clamp(Number(body.width) || 1024, 256, 1408);
    const height = clamp(Number(body.height) || 1024, 256, 1408);
    const imageBase64 = body.imageBase64 ? String(body.imageBase64) : '';
    const mime = String(body.imageMimeType || 'image/jpeg');

    if (!prompt) return json({ error: 'prompt required' }, 400);

    // Каскад моделей: с референсом — FLUX.2 (klein -> dev), без — klein -> schnell
    const models = imageBase64
      ? ['@cf/black-forest-labs/flux-2-klein-4b', '@cf/black-forest-labs/flux-2-dev']
      : ['@cf/black-forest-labs/flux-2-klein-4b', '@cf/black-forest-labs/flux-1-schnell'];

    for (const model of models) {
      try {
        const dataUrl = await runModel(env, model, { prompt, width, height, imageBase64, mime });
        if (dataUrl) return json({ image: dataUrl, model }, 200);
      } catch (e) {
        // модель недоступна/лимит — пробуем следующую
      }
    }
    return json({ error: 'All models failed' }, 502);
  },
};

async function runModel(env, model, { prompt, width, height, imageBase64, mime }) {
  const hasRef = !!imageBase64;

  // FLUX.1-schnell — обычный JSON-вызов
  if (model.includes('schnell')) {
    const res = await env.AI.run(model, { prompt, width, height, steps: 6 });
    return normalize(res);
  }

  // FLUX.2 — строго multipart/form-data (особенность модели)
  const form = new FormData();
  form.append('prompt', prompt);
  form.append('width', String(width));
  form.append('height', String(height));
  if (hasRef) {
    const bytes = Uint8Array.from(atob(imageBase64), (c) => c.charCodeAt(0));
    form.append('input_image_0', new Blob([bytes], { type: mime }), 'input.jpg');
    form.append('guidance', '4.5');
  }
  const wrapped = new Response(form);
  const res = await env.AI.run(model, {
    multipart: {
      body: wrapped.body,
      contentType: wrapped.headers.get('content-type'),
    },
  });
  return normalize(res);
}

// Модель может вернуть строку, Uint8Array, ArrayBuffer, ReadableStream или Response
async function normalize(result) {
  if (!result) return null;
  if (typeof result === 'string') return asDataUrl(result);
  if (result instanceof Response) return asDataUrl(b64FromBuf(await result.arrayBuffer()));
  if (result instanceof ArrayBuffer || result instanceof Uint8Array) {
    return asDataUrl(b64FromBuf(result));
  }
  if (result.image) {
    const img = result.image;
    if (typeof img === 'string') return img.startsWith('data:') ? img : asDataUrl(img);
    if (img instanceof ReadableStream) {
      return asDataUrl(b64FromBuf(await new Response(img).arrayBuffer()));
    }
    if (img instanceof ArrayBuffer || img instanceof Uint8Array) return asDataUrl(b64FromBuf(img));
  }
  if (result.base64) return asDataUrl(result.base64);
  return null;
}

function b64FromBuf(buf) {
  const bytes = buf instanceof Uint8Array ? buf : new Uint8Array(buf);
  let bin = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(bin);
}

function asDataUrl(b64) {
  return b64.startsWith('data:') ? b64 : 'data:image/jpeg;base64,' + b64;
}

function json(obj, status) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { ...CORS, 'Content-Type': 'application/json' },
  });
}

function clamp(n, lo, hi) {
  return Math.max(lo, Math.min(hi, Math.round(n)));
}
