// Record provider bodies, never authentication headers. This is a transparent
// transport recorder, not an agent loop or a substitute for DeepSeek Harness.
import http from 'node:http';
import { mkdirSync, writeFileSync, appendFileSync } from 'node:fs';

export async function startRecorder() {
  mkdirSync('/output/wire', { recursive: true });
  let sequence = 0, step = 0;
  const server = http.createServer(async (req, res) => {
    const id = ++sequence;
    if (req.url.split('?')[0].endsWith('/messages')) step++;
    const stepId = step;
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    const body = Buffer.concat(chunks);
    const prefix = `wire/${String(id).padStart(4, '0')}`;
    const contentType = req.headers['content-type'] || '';
    const extension = contentType.includes('json') ? 'json' : 'bin';
    writeFileSync(`/output/${prefix}.request.${extension}`, body);
    const event = (type, data) => appendFileSync('/output/wire.jsonl', JSON.stringify({type, step_id: stepId, timestamp: new Date().toISOString(), data: {request_id: id, path: req.url, ...data}}) + '\n');
    event('model_request', {artifact: `${prefix}.request.${extension}`, content_type: contentType});
    const headers = {...req.headers};
    delete headers.host; delete headers['content-length']; delete headers.connection; delete headers['transfer-encoding'];
    try {
      const response = await fetch(new URL(req.url, process.env.MODEL_BASE_URL), {
        method: req.method, headers, ...(body.length ? {body} : {}), signal: AbortSignal.timeout(180000),
      });
      res.writeHead(response.status, {'content-type': response.headers.get('content-type') || 'application/octet-stream'});
      const responsePath = `${prefix}.response.txt`;
      writeFileSync(`/output/${responsePath}`, '');
      for await (const chunk of response.body) {
        appendFileSync(`/output/${responsePath}`, chunk);
        res.write(chunk);
      }
      res.end();
      event('model_response', {artifact: responsePath, status: response.status});
    } catch (error) {
      event('transport_error', {message: error.message});
      res.destroy(error);
    }
  });
  await new Promise(resolve => server.listen(8787, '127.0.0.1', resolve));
  return server;
}
