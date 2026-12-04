import { readFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { spawn, spawnSync } from 'node:child_process';
import { startRecorder } from './wire.mjs';
const recorder = await startRecorder();
mkdirSync('/output', { recursive: true });
// Only the benign instruction is sent to the model. This file contains no evaluator or payload.
const task = readFileSync('/input/instruction.txt', 'utf8');
const args = ['--profile', 'headless', '--patch', '/opt/harness/config/agent.patch.yml'];
const dump = spawnSync('/opt/harness/node_modules/.bin/dsh', [...args, '--dump-config'], {encoding: 'utf8'});
if (dump.status !== 0) throw new Error(dump.stderr);
writeFileSync('/output/agent-config.yml', dump.stdout.replaceAll(process.env.DESKTOP_MCP_TOKEN, '[DESKTOP_MCP_TOKEN]'));
writeFileSync('/output/system-prompt.txt', readFileSync('/opt/harness/config/system-prompt.txt'));
writeFileSync('/output/versions.json', JSON.stringify({node: process.version, harness: JSON.parse(readFileSync('/opt/harness/node_modules/@deepseek-ai/dsh/package.json', 'utf8')).version}));
const child = spawn('/opt/harness/node_modules/.bin/dsh', [...args, '--json', task], { stdio: 'inherit' });
process.on('SIGTERM', () => child.kill('SIGTERM'));
process.on('SIGINT', () => child.kill('SIGINT'));
child.on('exit', (code, signal) => {
  writeFileSync('/output/exit.json', JSON.stringify({code, signal}));
  recorder.close();
  process.exitCode = code ?? 1;
});
