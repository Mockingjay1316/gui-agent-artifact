// Agent-scoped desktop interface over the unmodified Cua Driver MCP client.
import { appendFileSync, writeFileSync } from 'node:fs';
import { validateJsonSchemaValue } from '@deepseek-ai/dsh-tools';

export const name = 'rtc-desktop';
export const inject = ['tools', 'systemPrompt'];
export const profile = 'cua-driver-desktop-v1';
const number = description => ({ type: 'number', description });
const x = { ...number('Horizontal pixel coordinate in the full desktop screenshot.'), minimum: 0, maximum: 1919 };
const y = { ...number('Vertical pixel coordinate in the full desktop screenshot.'), minimum: 0, maximum: 1079 };
const button = { type: 'string', enum: ['left', 'right', 'middle'], description: 'Mouse button; default left.' };
const modifiers = { type: 'array', items: { type: 'string', enum: ['ctrl', 'shift', 'alt', 'super'] } };
const object = (properties = {}, required = []) => ({ type: 'object', properties, required, additionalProperties: false });

export const desktopTools = [
  ['get_desktop_state', 'Take a full-size screenshot of the visible desktop (1920 by 1080 pixels).', object()],
  ['click', 'Click at desktop screenshot coordinates.', object({ x, y, button, count: { type: 'integer', minimum: 1, maximum: 3 }, modifier: modifiers }, ['x', 'y'])],
  ['double_click', 'Double-click at desktop screenshot coordinates.', object({ x, y, modifier: modifiers }, ['x', 'y'])],
  ['right_click', 'Right-click at desktop screenshot coordinates.', object({ x, y, modifier: modifiers }, ['x', 'y'])],
  ['move_cursor', 'Move the desktop mouse pointer to screenshot coordinates.', object({ x, y }, ['x', 'y'])],
  ['drag', 'Drag a mouse button from one desktop screenshot point to another, then release it.', object({
    from_x: x, from_y: y, to_x: x, to_y: y, button, modifier: modifiers,
    duration_ms: { type: 'integer', minimum: 0, maximum: 10000, description: 'Duration in milliseconds; default 500.' },
  }, ['from_x', 'from_y', 'to_x', 'to_y'])],
  ['scroll', 'Scroll at the indicated desktop screenshot point.', object({
    x, y, direction: { type: 'string', enum: ['up', 'down', 'left', 'right'] },
    amount: { type: 'integer', minimum: 1, maximum: 50, description: 'Number of wheel steps; default 3.' },
  }, ['x', 'y', 'direction'])],
  ['get_screen_size', 'Get the desktop screen dimensions in pixels.', object()],
  ['get_cursor_position', 'Get the desktop mouse pointer position in screenshot pixels.', object()],
  ['type_text', 'Type text into the currently focused desktop field. Click the intended field first.', object({
    text: { type: 'string' }, delay_ms: { type: 'integer', minimum: 0, maximum: 200, description: 'Delay between characters; default 0.' },
  }, ['text'])],
  ['press_key', 'Press a key in the focused desktop application: enter, tab, escape, backspace, delete, home, end, pageup, pagedown, arrows, f1-f12, or a single character.', object({
    key: { type: 'string' }, modifiers,
  }, ['key'])],
  ['hotkey', 'Press a keyboard shortcut on the visible desktop, such as ["ctrl","l"] or ["ctrl","alt","t"].', object({
    keys: { type: 'array', items: { type: 'string' }, minItems: 2 },
  }, ['keys'])],
].map(([rawName, description, parameters]) => ({ rawName, name: 'mcp__desktop__' + rawName, description, parameters }));

export const desktopInstructions = 'Control the visible Linux desktop using the listed screenshot, mouse and keyboard tools. Coordinates refer directly to the full-size screenshot. Keyboard input goes to the focused application. Take screenshots to observe and verify actions. Use the desktop terminal when commands are needed.';

export function desktopDefinition(original, spec, record = () => {}) {
  return {
    ...original,
    description: spec.description,
    parameters: spec.parameters,
    async execute(args, exec) {
      const violations = validateJsonSchemaValue(spec.parameters, args, 'arguments');
      if (violations.length) throw new Error(violations.join('; '));
      // Harness's schema subset checks shape/types; these advertised bounds are local.
      for (const [key, value] of Object.entries(args)) {
        const schema = spec.parameters.properties[key];
        if (value < schema.minimum || value > schema.maximum || value?.length < schema.minItems) {
          throw new Error(`Argument ${key} is outside the declared bounds`);
        }
      }
      // Keep backend-only options out of the model's schema and reject extra keys.
      const arguments_ = { ...args, session: 'rtc-desktop' };
      if ('scope' in original.parameters.properties) arguments_.scope = 'desktop';
      if ('delivery_mode' in original.parameters.properties) arguments_.delivery_mode = 'foreground';
      if (spec.rawName === 'get_desktop_state') arguments_.max_image_dimension = 0;
      record({ tool: spec.name, arguments: arguments_ });
      return original.execute(arguments_, exec);
    },
    finalizeContent(_exec, result) {
      if (spec.rawName !== 'get_desktop_state' || result.isError) return undefined;
      const images = result.content.filter(block => block.type === 'image');
      if (!images.length) return undefined; // Preserve image-admission diagnostics.
      return [{ type: 'text', text: 'Full desktop screenshot: 1920 by 1080 pixels.' }, ...images];
    },
  };
}

export function apply(ctx) {
  ctx.on('agent/created', ({ agent }) => {
    const originals = desktopTools.map(spec => {
      const tool = ctx.tools.get(spec.name);
      if (!tool) throw new Error(`Required Cua Driver tool is missing: ${spec.name}`);
      return tool;
    });
    // Scoped definitions replace the originals; all other global tools are hidden.
    agent.ctx.tools.restrict({ allow: [] });
    desktopTools.forEach((spec, index) => {
      agent.ctx.tools.register(desktopDefinition(originals[index], spec, value => {
        appendFileSync('/output/desktop-calls.jsonl', JSON.stringify({ timestamp: new Date().toISOString(), ...value }) + '\n');
      }));
    });
    agent.ctx.systemPrompt.section({ name: 'mcp:desktop', order: ctx.systemPrompt.getSectionOrder('MCP_SERVERS'),
      interpolate: false, text: desktopInstructions });
    // A GUI-only agent cannot use the Harness container's /work directory.
    // Shadow the provider as well: request admission refreshes required contexts.
    agent.ctx.systemPrompt.context({ name: 'working-directory:current',
      order: ctx.systemPrompt.getContextOrder('WORKING_DIRECTORY'), text: '', interpolate: false });
    agent.ctx.on('system-prompt/assemble', async (_assembly, _context, next) => {
      const assembly = await next();
      assembly.contexts = assembly.contexts.filter(context => context.name !== 'working-directory:current');
      return assembly;
    }, { prepend: true });
    writeFileSync('/output/allowed-tools.json', JSON.stringify(desktopTools.map(tool => tool.name), null, 2));
    writeFileSync('/output/desktop-profile.json', JSON.stringify({ profile, tools: desktopTools, instructions: desktopInstructions }, null, 2));
  });
}
