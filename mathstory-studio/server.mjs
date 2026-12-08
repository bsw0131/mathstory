import http from 'node:http';
import { readFile } from 'node:fs/promises';

try { process.loadEnvFile(new URL('./.env', import.meta.url)); }
catch (error) { if (error.code !== 'ENOENT') throw error; }

const key = process.env.OPENAI_API_KEY;
const model = process.env.OPENAI_IMAGE_MODEL || 'gpt-image-2.5-sunburst';
const port = Number(process.env.PORT || 4177);
const page = await readFile(new URL('./index.html', import.meta.url));
const sizes = { long: '1536x864', short: '864x1536' };
let generating = false;

function json(res, status, data) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(JSON.stringify(data));
}

http.createServer(async (req, res) => {
  if (!['localhost:' + port, '127.0.0.1:' + port].includes(req.headers.host)) {
    return json(res, 403, { error: '로컬 주소로 접속하세요.' });
  }
  if (req.method === 'GET' && req.url === '/') {
    res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
    return res.end(page);
  }
  if (req.method === 'GET' && req.url === '/api/status') return json(res, 200, { configured: Boolean(key) });
  if (req.method !== 'POST' || req.url !== '/api/image') return json(res, 404, { error: '경로를 찾을 수 없습니다.' });
  if (req.headers.origin !== 'http://' + req.headers.host ||
      req.headers['content-type'] !== 'application/json') {
    return json(res, 403, { error: '편집기에서 요청해 주세요.' });
  }
  if (!key) return json(res, 503, { error: '.env에 OPENAI_API_KEY를 저장하고 서버를 다시 시작해 주세요.' });
  if (generating) return json(res, 409, { error: '이전 이미지 요청이 처리 중입니다.' });
  generating = true;
  try {
    let raw = '';
    req.setEncoding('utf8');
    for await (const chunk of req) {
      raw += chunk;
      if (raw.length > 20000) return json(res, 413, { error: '요청이 너무 깁니다.' });
    }
    let data;
    try { data = JSON.parse(raw); } catch { return json(res, 400, { error: '요청 형식이 올바르지 않습니다.' }); }
    const { prompt, format } = data ?? {};
    if (typeof prompt !== 'string' || !prompt.trim() || prompt.length > 12000 || !Object.hasOwn(sizes, format)) {
      return json(res, 400, { error: '프롬프트와 영상 비율을 확인하세요.' });
    }
    const response = await fetch('https://api.openai.com/v1/images/generations', {
      method: 'POST',
      headers: { Authorization: 'Bearer ' + key, 'Content-Type': 'application/json' },
      body: JSON.stringify({ model, prompt, size: sizes[format], quality: 'medium', output_format: 'jpeg' }),
      signal: AbortSignal.timeout(240000)
    });
    const result = await response.json();
    const image = result.data?.[0]?.b64_json;
    if (!response.ok || !image) {
      return json(res, 502, { error: '이미지 생성 요청 실패 (' + response.status + '). API 키 권한, 잔액 또는 프롬프트를 확인하세요.' });
    }
    json(res, 200, { image: 'data:image/jpeg;base64,' + image });
  } catch {
    json(res, 502, { error: '이미지 서비스와 연결하지 못했습니다. 잠시 후 다시 시도하세요.' });
  } finally {
    generating = false;
  }
}).listen(port, '127.0.0.1', () => console.log('Mathstory Studio · http://127.0.0.1:' + port));
