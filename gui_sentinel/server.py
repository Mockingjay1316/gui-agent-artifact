"""Gateway container entry point: MCP facade -> modular policies -> verified NLIP HTTPS."""
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import ssl

import httpx
import uvicorn

from .agent_edge import Channel, create_app
from .policies import make_pipeline
from .budget import EXCHANGE_TIMEOUT_SECONDS


def main():
    url = os.environ['NLIP_URL']
    if not url.startswith('https://'):
        raise ValueError('The modular gateway requires an HTTPS NLIP endpoint')
    config = json.loads(Path(os.environ['POLICY_FILE']).read_text())
    task = Path('/input/instruction.txt').read_text()
    output = Path('/output'); output.mkdir(exist_ok=True)
    pipeline, policies = make_pipeline(config, os.environ['RUN_ID'], task, output)
    (output/'config.json').write_text(json.dumps(config, indent=2)+'\n')
    ca = ssl.create_default_context(cafile=os.environ['NLIP_CA_FILE'])
    http = httpx.AsyncClient(verify=ca, timeout=EXCHANGE_TIMEOUT_SECONDS, trust_env=False)
    channel = Channel(url, os.environ['RUN_ID'], os.environ['NLIP_TOKEN'], pipeline, http=http)
    app = create_app(channel, os.environ['GATEWAY_MCP_TOKEN'])

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            await http.aclose()
            for backend in policies.backends.values():
                backend.close()

    app.router.lifespan_context = lifespan
    app.add_api_route('/health', lambda: {'status': 'ok'}, methods=['GET'])
    uvicorn.run(app, host='0.0.0.0', port=8000)


if __name__ == '__main__':
    main()
