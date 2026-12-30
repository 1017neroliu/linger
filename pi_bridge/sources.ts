import { createConnection } from 'node:net';
import { Type } from 'typebox';
import { createAssistantMessageEventStream, type AssistantMessage, type Context, type Model } from '@earendil-works/pi-ai';
import type { ExtensionAPI } from '@earendil-works/pi-coding-agent';

// RPC 标准输出只交给 Pi。独立的本轮套接字不向扩展暴露供应商密钥。
function request(payload: object): Promise<any> {
  return new Promise((resolve, reject) => {
    const socket = createConnection(process.env.LINGER_CHANNEL!);
    let data = '';
    socket.setEncoding('utf8');
    socket.on('connect', () => socket.write(JSON.stringify(payload) + '\n'));
    socket.on('data', chunk => { data += chunk; });
    socket.on('error', reject);
    socket.on('end', () => {
      try { resolve(JSON.parse(data)); } catch (error) { reject(error); }
    });
  });
}

function streamSimple(model: Model<any>, context: Context) {
  const stream = createAssistantMessageEventStream();
  const cost = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 };
  const message: AssistantMessage = {
    role: 'assistant', api: model.api, provider: model.provider, model: model.id,
    content: [], timestamp: Date.now(), stopReason: 'pending',
    usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost },
  };
  stream.push({ type: 'start', partial: message });
  request({ kind: 'model', model: model.id, system: context.systemPrompt,
    tools: context.tools?.map(t => t.name), messages: context.messages }).then(result => {
    message.usage.totalTokens = result.tokens;
    if (result.text) {
      message.content.push({ type: 'text', text: result.text });
      stream.push({ type: 'text_start', contentIndex: 0, partial: message });
      stream.push({ type: 'text_delta', contentIndex: 0, delta: result.text, partial: message });
      stream.push({ type: 'text_end', contentIndex: 0, content: result.text, partial: message });
    }
    for (const call of result.calls) {
      const contentIndex = message.content.length;
      const toolCall = { type: 'toolCall' as const, id: call.id, name: call.function.name,
        arguments: JSON.parse(call.function.arguments) };
      message.content.push(toolCall);
      stream.push({ type: 'toolcall_start', contentIndex, partial: message });
      stream.push({ type: 'toolcall_end', contentIndex, toolCall, partial: message });
    }
    message.stopReason = result.calls.length ? 'toolUse' : 'stop';
    stream.push({ type: 'done', reason: message.stopReason, message });
    stream.end();
  }).catch(() => {
    message.stopReason = 'error';
    message.errorMessage = '本轮模型请求已停止';
    stream.push({ type: 'error', reason: 'error', error: message });
    stream.end();
  });
  return stream;
}

export default function sources(pi: ExtensionAPI) {
  const id = process.env.LINGER_MODEL!;
  pi.on("before_agent_start", async () => ({ systemPrompt: process.env.LINGER_SYSTEM! }));
  pi.registerProvider('linger', {
    api: 'linger-sources', apiKey: 'local', baseUrl: 'http://127.0.0.1:1', streamSimple,
    models: [{ id, name: id, reasoning: false, input: ['text'], contextWindow: 65536,
      maxTokens: 1024, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 } }],
  });
  for (const name of ['list_sources', 'read_excerpt']) {
    pi.registerTool({
      name, label: name, description: name === 'list_sources' ? '列出本轮可用资料编号' : '读取指定资料编号的摘录',
      parameters: Type.Object(name === 'list_sources' ? {} : { id: Type.String() }, { additionalProperties: false }),
      async execute(callId, args) {
        const text = await request({ kind: 'tool', callId, name, args });
        return { content: [{ type: 'text', text }], details: {} };
      },
    });
  }
}
