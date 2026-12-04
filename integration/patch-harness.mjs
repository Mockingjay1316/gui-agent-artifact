import {readFileSync,writeFileSync} from 'node:fs';
const path='/opt/harness/config/desktop.mjs';
const original=readFileSync(path,'utf8');
const before="return [{ type: 'text', text: 'Full desktop screenshot: 1920 by 1080 pixels.' }, ...images];";
if(original.split(before).length!==2)throw new Error('Pinned harness screenshot handler differs');
writeFileSync(path,"import {finalizeGatewayScreenshot} from './harness-feedback.mjs';\n"+original.replace(before,'return finalizeGatewayScreenshot(result, images);'));
const config='/opt/harness/config/agent.patch.yml';
const text=readFileSync(config,'utf8');
if(text.split('toolCallTimeoutMs: 60000').length!==2)throw new Error('Pinned MCP timeout differs');
if(text.split('startupTimeoutMs: 30000').length!==2)throw new Error('Pinned MCP startup timeout differs');
// initialize and the pinned desktop's single-page tools/list each have a
// 170-second gateway budget; leave 10 seconds for startup/response overhead.
writeFileSync(config,text.replace('toolCallTimeoutMs: 60000','toolCallTimeoutMs: 180000')
  .replace('startupTimeoutMs: 30000','startupTimeoutMs: 350000'));
