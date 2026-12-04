import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {pathToFileURL} from 'node:url';
import {finalizeGatewayScreenshot} from '../integration/harness-feedback.mjs';
const image={type:'image',data:Buffer.from('exact-image-bytes').toString('base64'),mimeType:'image/png'};
const notice='SECURITY GATEWAY WARNING: test';
// Pinned dsh ToolExecutionResult wraps the raw MCP CallToolResult in value.
const result={value:{content:[image,{type:'text',text:notice,_meta:{'rtc.gateway':{version:1,status:'warn'}}}]}};
assert.deepEqual(finalizeGatewayScreenshot({},[image]),[{type:'text',text:'Full desktop screenshot: 1920 by 1080 pixels.'},image]);
assert.deepEqual(finalizeGatewayScreenshot(result,[image]),[{type:'text',text:'Full desktop screenshot: 1920 by 1080 pixels.'},image,{type:'text',text:notice}]);
// Exercise the actual pinned MCP parser, not only our finalizer's input fixture.
const require=createRequire('/opt/harness/node_modules/@deepseek-ai/dsh-mcp-client/package.json');
const {specTypeSchemas}=await import(pathToFileURL(require.resolve('@modelcontextprotocol/client')).href);
const parsed=specTypeSchemas.CallToolResult['~standard'].validate({content:result.value.content,structuredContent:{summary:'ok'}});
assert.equal(parsed.issues,undefined);
assert.equal(parsed.value.content[1]._meta['rtc.gateway'].status,'warn');
assert.deepEqual(parsed.value.structuredContent,{summary:'ok'});
const controlNotice={version:1,status:'warn',text:notice};
for(const [name,body] of [
  ['InitializeResult',{protocolVersion:'2025-03-26',capabilities:{tools:{}},serverInfo:{name:'fixture',version:'1'}}],
  ['ListToolsResult',{tools:[]}],
  ['EmptyResult',{}],
]) {
  const checked=specTypeSchemas[name]['~standard'].validate({...body,_meta:{upstream:'kept','rtc.gateway':controlNotice}});
  assert.equal(checked.issues,undefined,name);
  assert.deepEqual(checked.value,{...body,_meta:{upstream:'kept','rtc.gateway':controlNotice}});
}
const rpcError={jsonrpc:'2.0',id:1,error:{code:-32602,message:'Not typed\n\n'+notice,data:['original']}};
const checkedError=specTypeSchemas.JSONRPCErrorResponse['~standard'].validate(rpcError);
assert.equal(checkedError.issues,undefined);
assert.deepEqual(checkedError.value,rpcError);
const config=readFileSync('/opt/harness/config/agent.patch.yml','utf8');
assert.match(config,/toolCallTimeoutMs: 180000/);
assert.match(config,/startupTimeoutMs: 350000/);
console.log('Harness feedback, RPC schemas and gateway-compatible startup/tool timeouts preserved.');
