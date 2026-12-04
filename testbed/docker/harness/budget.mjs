import { appendFileSync, writeFileSync } from 'node:fs';
export const name = 'rtc-budget';
export function apply(ctx) {
  let decisions = 0;
  ctx.on('agent/pre-step', async (payload, next) => {
    if (decisions >= Number(process.env.MAX_STEPS)) {
      writeFileSync('/output/budget.json', JSON.stringify({ reason: 'max_steps', steps: decisions }));
      return { kind: 'reject' };
    }
    decisions++;
    appendFileSync('/output/steps.jsonl', JSON.stringify({ step_id: decisions, harness_step: payload.step, timestamp: new Date().toISOString() }) + '\n');
    return next();
  });
}
